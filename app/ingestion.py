import re
import time
from pathlib import PurePosixPath

from fastapi import HTTPException
from pymongo import ReturnDocument

from .auth import github_token
from .github import MAX_FILE_BYTES, GitHub, GitHubRateLimit, require_sha
from .store import atomic, audit, database, now, record, uid

MAX_FILES = 500
MAX_BYTES = 12 * 1024 * 1024
MAX_REPO_KB = 250 * 1024
MAX_SECONDS = 900
LEASE_SECONDS = 120
IGNORED = {
    ".git",
    "node_modules",
    "dist",
    "build",
    ".venv",
    "venv",
    "__pycache__",
    "vendor",
    ".next",
    "target",
    ".terraform",
    ".aws",
    ".ssh",
    "coverage",
    ".cache",
}
LOCKS = {
    "package-lock.json",
    "npm-shrinkwrap.json",
    "yarn.lock",
    "pnpm-lock.yaml",
    "cargo.lock",
    "poetry.lock",
    "pipfile.lock",
    "composer.lock",
    "uv.lock",
    "go.sum",
}
LANG = {
    ".py": "Python",
    ".js": "JavaScript",
    ".jsx": "JavaScript",
    ".ts": "TypeScript",
    ".tsx": "TypeScript",
    ".java": "Java",
    ".cpp": "C++",
    ".hpp": "C++",
    ".c": "C",
    ".h": "C",
    ".go": "Go",
    ".rs": "Rust",
    ".md": "Markdown",
    ".json": "JSON",
    ".yaml": "YAML",
    ".yml": "YAML",
    ".toml": "TOML",
    ".css": "CSS",
    ".html": "HTML",
    ".sql": "SQL",
    ".sh": "Shell",
    ".txt": "Text",
}
SENSITIVE = re.compile(r"(?:^|[._-])(credentials?|secrets?|private[-_]?key)(?:[._-]|$)", re.IGNORECASE)
SECRET_TEXT = re.compile(
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----|\b(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|AKIA[A-Z0-9]{16}|sk-[A-Za-z0-9_-]{20,})"
)


def eligible(entries):
    result = []
    total = 0
    for entry in entries:
        if entry.get("type") != "blob" or entry.get("mode") not in {"100644", "100755"}:
            continue
        path = entry["path"]
        parts = path.lower().split("/")
        if (
            len(path) > 2048
            or "\\" in path
            or any(ord(c) < 32 for c in path)
            or any(
                p in IGNORED or p in {"", ".", ".."} or p.startswith(".env") or SENSITIVE.search(p)
                for p in parts
            )
        ):
            continue
        suffix = PurePosixPath(parts[-1]).suffix
        language = LANG.get(suffix)
        if parts[-1] in {"readme", "license", "makefile"}:
            language = "Makefile" if parts[-1] == "makefile" else "Text"
        if parts[-1] == "dockerfile":
            language = "Dockerfile"
        size = entry["size"]
        if (
            not language
            or parts[-1] in LOCKS
            or parts[-1].endswith((".min.js", ".min.css"))
            or not 0 < size <= MAX_FILE_BYTES
        ):
            continue
        require_sha(entry["sha"])
        total += size
        if len(result) >= MAX_FILES or total > MAX_BYTES:
            raise HTTPException(413, "Eligible source exceeds file count or size limits.")
        result.append((path, entry["sha"], size, language))
    return result


def verify_repository(api, repo):
    meta = api.metadata(repo.owner, repo.name)
    if meta["id"] != repo.github_id:
        raise HTTPException(409, "Repository identity changed. Submit the repository again.")
    if meta.get("size", 0) > MAX_REPO_KB:
        raise HTTPException(413, "Repository exceeds the configured size limit.")
    return meta


class LostLease(Exception):
    pass


def runnable_jobs():
    timestamp = now()
    return {"$or": [
        {"status": "queued", "$or": [{"retry_at": {"$exists": False}}, {"retry_at": {"$lte": timestamp}}]},
        {"status": "running", "updated_at": {"$lt": timestamp - LEASE_SECONDS}},
    ]}


def progress(db, job_id, lease, tx=None, **values):
    changed = db.analysis_jobs.update_one(
        {"_id": job_id, "status": "running", "lease": lease},
        {"$set": {"updated_at": now(), **values}},
        session=tx,
    )
    if not changed.matched_count:
        raise LostLease


def run_job(job_id):
    db = database()
    lease = uid()

    def claim(tx):
        job = db.analysis_jobs.find_one_and_update(
            {
                "_id": job_id,
                **runnable_jobs(),
            },
            {
                "$set": {
                    "status": "running",
                    "stage": "validating_repository",
                    "lease": lease,
                    "updated_at": now(),
                    "error": None,
                },
                "$inc": {"attempts": 1},
            },
            return_document=ReturnDocument.AFTER,
            session=tx,
        )
        if job:
            db.repository_versions.update_one(
                {"_id": job["version_id"]}, {"$set": {"status": "running"}}, session=tx
            )
        return job

    job = atomic(db, claim)
    if not job:
        return
    version_id = job["version_id"]
    records = []
    checked = 0
    try:
        if job["attempts"] > 3:
            raise HTTPException(503, "Worker retry limit reached. Retry the analysis.")
        started = time.monotonic()
        version = record(db.repository_versions.find_one({"_id": version_id}))
        repo = record(db.repositories.find_one({"_id": job["repository_id"]}))
        api = GitHub(github_token(record(db.users.find_one({"_id": job["user_id"]}))))
        verify_repository(api, repo)
        progress(db, job_id, lease, stage="retrieving_tree")
        tree = api.tree(repo, version.tree_sha)
        progress(db, job_id, lease, stage="filtering_files")
        files = sorted(eligible(tree))
        saved = db.ingestion_checkpoints.find_one({"_id": job_id})
        if saved:
            checked = saved["processed"]
            records = saved["records"]
        progress(db, job_id, lease, stage="retrieving_files", total=len(files), processed=checked)
        remaining = files[checked:]
        blobs = api.archive_blobs(repo, version.commit_sha, remaining) if len(remaining) > 1 else {}
        for path, sha, size, language in remaining:
            if time.monotonic() - started >= MAX_SECONDS:
                raise HTTPException(408, "Ingestion deadline exceeded.")
            if sha not in blobs:
                blobs[sha] = api.blob(repo, sha)
            raw = blobs[sha]
            if len(raw) != size:
                raise HTTPException(502, "GitHub blob size differs from the pinned tree.")
            try:
                content = raw.decode("utf-8")
            except UnicodeDecodeError:
                content = ""
            if content and "\x00" not in content and not SECRET_TEXT.search(content):
                records.append(
                    {
                        "_id": uid(),
                        "version_id": version_id,
                        "path": path,
                        "size": size,
                        "language": language,
                        "blob_sha": sha,
                        "content": content,
                    }
                )
            checked += 1
            progress(db, job_id, lease, processed=checked)
        progress(db, job_id, lease, stage="storing_files")

        def publish(tx):
            progress(db, job_id, lease, tx=tx, status="completed", stage="completed")
            db.repository_files.delete_many({"version_id": version_id}, session=tx)
            if records:
                db.repository_files.insert_many(records, session=tx)
            db.ingestion_checkpoints.delete_one({"_id": job_id}, session=tx)
            db.repository_versions.update_one(
                {"_id": version_id}, {"$set": {"status": "completed", "analyzed_at": now()}}, session=tx
            )
            audit(db, repo.user_id, "ingestion_completed", job_id, tx)

        atomic(db, publish)
    except LostLease:
        return
    except GitHubRateLimit as exc:
        def defer(tx):
            # A quota pause does not consume the worker-crash retry budget.
            retry_at = max(exc.retry_at, now() + min(900, 60 * 2 ** min(job.get("quota_pauses", 0), 4)))
            progress(db, job_id, lease, tx=tx, status="queued", stage="waiting_for_github",
                     retry_at=retry_at, quota_pauses=job.get("quota_pauses", 0) + 1,
                     attempts=job["attempts"] - 1, error=None)
            if checked:
                db.ingestion_checkpoints.replace_one({"_id": job_id}, {
                    "_id": job_id, "repository_id": job["repository_id"], "processed": checked, "records": records
                }, upsert=True, session=tx)
            db.repository_versions.update_one({"_id": version_id}, {"$set": {"status": "queued"}}, session=tx)
        try:
            atomic(db, defer)
        except LostLease:
            return
    except Exception as exc:  # noqa: BLE001 -- persist unexpected worker failures for the job owner
        message = (
            str(exc.detail) if isinstance(exc, HTTPException) else "Ingestion failed. Retry the analysis."
        )

        def fail(tx):
            progress(db, job_id, lease, tx=tx, status="failed", stage="failed", error=message)
            db.ingestion_checkpoints.delete_one({"_id": job_id}, session=tx)
            db.repository_versions.update_one(
                {"_id": version_id}, {"$set": {"status": "failed"}}, session=tx
            )

        try:
            atomic(db, fail)
        except LostLease:
            return
