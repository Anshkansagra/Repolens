import time
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field
from pymongo import ReturnDocument
from pymongo.database import Database

from . import worker
from .auth import authenticated, current_user, github_token, limit
from .github import GitHub, identity
from .ingestion import MAX_REPO_KB, verify_repository
from .store import atomic, audit, now, record, session, uid

router = APIRouter(prefix="/api/v1")


class Submit(BaseModel):
    url: str = Field(max_length=300)


class Selection(BaseModel):
    branch: str | None = Field(default=None, min_length=1, max_length=255)
    commit_sha: str | None = Field(default=None, pattern="^[0-9a-f]{40}$")


class RepoOut(BaseModel):
    description: str | None = None
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    owner: str
    name: str
    github_url: str
    visibility: str
    default_branch: str
    created_at: int


class JobOut(BaseModel):
    id: UUID
    repository_id: UUID
    version_id: UUID
    branch: str
    commit_sha: str
    status: str
    stage: str
    processed: int
    total: int
    error: str | None
    retry_at: int | None = None
    created_at: int
    updated_at: int


def describe(db, job):
    return JobOut(id=job["_id"], **job)


def owned(db, repo_id, user):
    repo = record(db.repositories.find_one({"_id": str(repo_id), "user_id": user.id}))
    if not repo:
        raise HTTPException(404, "Repository not found.")
    return repo


def job_for(db, job_id, user):
    job = db.analysis_jobs.find_one({"_id": str(job_id), "user_id": user.id})
    if not job:
        raise HTTPException(404, "Job not found.")
    return job


def provider(user):
    limit("github:" + user.id, 240, 300)
    return GitHub(github_token(user))


@router.get("/search/history", response_model=list[str])
def search_history(user=Depends(current_user)):
    return [entry["query"] for entry in getattr(user, "recent_searches", [])]


@router.get("/search/repositories")
def search_projects(q: str = Query(min_length=1, max_length=160), db: Database = Depends(session), user=Depends(current_user)):
    query = " ".join(q.split())
    results = provider(user).search_projects(query, MAX_REPO_KB)
    entry = {"query": query, "key": query.casefold()}
    # Update atomically so concurrent searches from different tabs both appear.
    older = {"$filter": {
        "input": {"$ifNull": ["$recent_searches", []]}, "as": "previous",
        "cond": {"$ne": ["$$previous.key", {"$literal": entry["key"]}]},
    }}
    recent = {"$slice": [{"$concatArrays": [{"$literal": [entry]}, older]}, 10]}
    saved = db.users.find_one_and_update(
        {"_id": user.id}, [{"$set": {"recent_searches": recent}}],
        projection={"recent_searches": 1}, return_document=ReturnDocument.AFTER,
    )
    return {**results, "recent_searches": [item["query"] for item in saved["recent_searches"]]}


@router.post("/repositories", response_model=RepoOut, status_code=201)
def submit(data: Submit, response: Response, db: Database = Depends(session), user=Depends(current_user)):
    owner, name = identity(data.url)
    limit("submit:" + user.id, 30, 3600)
    meta = provider(user).metadata(owner, name)
    if meta.get("size", 0) > MAX_REPO_KB:
        raise HTTPException(413, "Repository exceeds the size limit.")
    owner, name = identity(meta["html_url"])
    identity_key = {"user_id": user.id, "github_id": meta["id"]}
    attributes = {
        "description": meta.get("description"),
        "owner": owner,
        "name": name,
        "github_url": f"https://github.com/{owner}/{name}",
        "default_branch": meta["default_branch"],
        "visibility": meta.get("visibility") or ("private" if meta["private"] else "public"),
    }
    new_id = uid()
    repo = db.repositories.find_one_and_update(
        identity_key,
        {"$set": attributes, "$setOnInsert": {"_id": new_id, "created_at": now()}},
        upsert=True,
        return_document=ReturnDocument.AFTER,
    )
    if repo["_id"] != new_id:
        response.status_code = 200
    audit(db, user.id, "repository_submitted", repo["_id"])
    return record(repo)


@router.get("/repositories", response_model=list[RepoOut])
def repositories(
    offset: int = Query(0, ge=0),
    count: int = Query(50, ge=1, le=100),
    db: Database = Depends(session),
    user=Depends(current_user),
):
    cursor = (
        db.repositories.find({"user_id": user.id})
        .sort([("created_at", -1), ("_id", 1)])
        .skip(offset)
        .limit(count)
    )
    return [record(row) for row in cursor]


@router.get("/investigations")
def investigations(db: Database = Depends(session), user=Depends(current_user)):
    rows = []
    verified = {}
    for turn in db.chat_turns.find({"user_id": user.id}).sort("_id", -1).limit(12):
        repo_id = turn["repository_id"]
        if repo_id not in verified:
            try:
                repo = owned(db, repo_id, user)
                verify_repository(provider(user), repo)
                verified[repo_id] = repo.owner + "/" + repo.name
            except HTTPException as exc:
                if exc.status_code not in (403, 404, 409):
                    raise
                verified[repo_id] = None
        if not verified[repo_id] or not db.repository_versions.find_one(
            {"_id": turn["version_id"], "repository_id": repo_id, "status": "completed"}, {"_id": 1}
        ):
            continue
        cite = next(iter(turn["citations"]), None)
        rows.append(dict(repository=verified[repo_id], repository_id=repo_id, version_id=turn["version_id"],
                         turn_id=str(turn["_id"]), question=turn["question"], commit_sha=turn["commit_sha"],
                         file=cite["file_path"] if cite else None, start_line=cite.get("start_line") if cite else None,
                         excerpt=cite["text"][:360] if cite else None))
    return rows


@router.get("/repositories/{repo_id}", response_model=RepoOut)
def repository(repo_id: UUID, db: Database = Depends(session), user=Depends(current_user)):
    return owned(db, repo_id, user)


@router.delete("/repositories/{repo_id}", status_code=204)
def remove(repo_id: UUID, db: Database = Depends(session), user=Depends(current_user)):
    repo = owned(db, repo_id, user)

    def erase(tx):
        db.repositories.delete_one({"_id": repo.id, "user_id": user.id}, session=tx)
        versions = db.repository_versions.distinct("_id", {"repository_id": repo.id}, session=tx)
        scope = {"version_id": {"$in": versions}}
        db.repository_files.delete_many(scope, session=tx)
        db.rag_vectors.delete_many(scope, session=tx)
        db.chat_turns.delete_many(scope, session=tx)
        db.agent_runs.delete_many(scope, session=tx)
        db.analysis_jobs.delete_many({"repository_id": repo.id}, session=tx)
        db.ingestion_checkpoints.delete_many({"repository_id": repo.id}, session=tx)
        db.repository_versions.delete_many({"repository_id": repo.id}, session=tx)
        audit(db, user.id, "repository_deleted", repo.id, tx)

    atomic(db, erase)


@router.get("/repositories/{repo_id}/branches", response_model=list[str])
def branches(
    repo_id: UUID,
    page: int = Query(1, ge=1, le=1000),
    db: Database = Depends(session),
    user=Depends(current_user),
):
    repo = owned(db, repo_id, user)
    return provider(user).branches(repo, page)


@router.get("/repositories/{repo_id}/commits", response_model=list[str])
def commits(
    repo_id: UUID,
    branch: str,
    page: int = Query(1, ge=1, le=1000),
    db: Database = Depends(session),
    user=Depends(current_user),
):
    return provider(user).commits(owned(db, repo_id, user), branch, page)


@router.post("/repositories/{repo_id}/analyze", response_model=JobOut, status_code=202)
def analyze(
    repo_id: UUID,
    data: Selection,
    response: Response,
    db: Database = Depends(session),
    user=Depends(current_user),
):
    limit("analyze:" + user.id, 30, 3600)
    repo = owned(db, repo_id, user)
    api = provider(user)
    verify_repository(api, repo)
    branch = data.branch or repo.default_branch
    sha, tree = api.resolve(repo, branch, data.commit_sha)
    return queue_snapshot(db, user, repo, branch, sha, tree, response)


@router.post("/analysis-jobs/{job_id}/retry", response_model=JobOut, status_code=202)
def retry_job(job_id: UUID, response: Response, db: Database = Depends(session), user=Depends(current_user)):
    previous = job_for(db, job_id, user)
    if previous["status"] not in {"failed", "cancelled"}:
        raise HTTPException(409, "Only a stopped job can be retried.")
    limit("analyze:" + user.id, 30, 3600)
    repo = owned(db, previous["repository_id"], user)
    version = db.repository_versions.find_one({"_id": previous["version_id"], "repository_id": repo.id})
    if not version:
        raise HTTPException(404, "Repository version not found.")
    # Retry the previously resolved commit. The worker rechecks upstream access before reading files.
    return queue_snapshot(db, user, repo, previous["branch"], version["commit_sha"], version["tree_sha"], response)


def queue_snapshot(db, user, repo, branch, sha, tree, response):

    def queue(tx):
        # Serialize submissions and deletion of this repository across API replicas.
        if not db.repositories.update_one(
            {"_id": repo.id}, {"$inc": {"revision": 1}}, session=tx
        ).matched_count:
            raise HTTPException(404, "Repository not found.")
        version = db.repository_versions.find_one_and_update(
            {"repository_id": repo.id, "commit_sha": sha},
            {
                "$setOnInsert": {
                    "_id": uid(),
                    "branch": branch,
                    "tree_sha": tree,
                    "status": "queued",
                    "analyzed_at": None,
                }
            },
            upsert=True,
            session=tx,
            return_document=ReturnDocument.AFTER,
        )
        previous = db.analysis_jobs.find_one(
            {"version_id": version["_id"], "status": {"$in": ["completed", "queued", "running"]}},
            session=tx,
        )
        if previous:
            return previous, False
        job = {
            "_id": uid(),
            "user_id": user.id,
            "repository_id": repo.id,
            "version_id": version["_id"],
            "commit_sha": sha,
            "branch": branch,
            "status": "queued",
            "stage": "queued",
            "total": 0,
            "processed": 0,
            "lease": None,
            "error": None,
            "attempts": 0,
            "created_at": now(),
            "updated_at": now(),
        }
        db.repository_versions.update_one(
            {"_id": version["_id"]}, {"$set": {"status": "queued"}}, session=tx
        )
        db.analysis_jobs.insert_one(job, session=tx)
        audit(db, user.id, "ingestion_queued", job["_id"], tx)
        return job, True

    job, created = atomic(db, queue)
    if created:
        worker.dispatch(job["_id"])
    else:
        response.status_code = 200
    return describe(db, job)


@router.get("/repositories/{repo_id}/analysis", response_model=list[JobOut])
def history(
    repo_id: UUID,
    offset: int = Query(0, ge=0),
    count: int = Query(50, ge=1, le=100),
    db: Database = Depends(session),
    user=Depends(current_user),
):
    repo = owned(db, repo_id, user)
    jobs = (
        db.analysis_jobs.find({"repository_id": repo.id, "user_id": user.id})
        .sort([("created_at", -1), ("_id", -1)])
        .skip(offset)
        .limit(count)
    )
    return [describe(db, job) for job in jobs]


@router.get("/analysis-jobs/{job_id}", response_model=JobOut)
def status(job_id: UUID, db: Database = Depends(session), user=Depends(current_user)):
    return describe(db, job_for(db, job_id, user))


@router.post("/analysis-jobs/{job_id}/cancel", response_model=JobOut)
def cancel(job_id: UUID, db: Database = Depends(session), user=Depends(current_user)):
    job = job_for(db, job_id, user)

    def stop(tx):
        changed = db.analysis_jobs.update_one(
            {"_id": job["_id"], "status": {"$in": ["running", "queued"]}},
            {"$set": {"status": "cancelled", "stage": "cancelled", "updated_at": now()}},
            session=tx,
        )
        if changed.modified_count:
            db.ingestion_checkpoints.delete_one({"_id": job["_id"]}, session=tx)
            db.repository_versions.update_one(
                {"_id": job["version_id"]}, {"$set": {"status": "cancelled"}}, session=tx
            )
            audit(db, user.id, "ingestion_cancelled", job["_id"], tx)

    atomic(db, stop)
    return describe(db, job_for(db, job_id, user))


@router.get("/analysis-jobs/{job_id}/events")
def events(
    job_id: UUID, login=Depends(authenticated), user=Depends(current_user), db: Database = Depends(session)
):
    job_for(db, job_id, user)
    session_id = login.id

    def stream():
        previous = None
        # Bound each connection. Clients reconnect with a fresh access token.
        for _ in range(55):
            active = db.login_sessions.find_one({"_id": session_id, "expires": {"$gt": now()}})
            job = db.analysis_jobs.find_one({"_id": str(job_id), "user_id": user.id})
            if not active or not job:
                return
            snapshot = describe(db, job)
            data = snapshot.model_dump_json()
            if data != previous:
                yield "data: " + data + "\n\n"
                previous = data
            else:
                yield ": heartbeat\n\n"
            if snapshot.status in {"completed", "failed", "cancelled"}:
                return
            time.sleep(1)

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )


def snapshot(db, repo_id, version_id, user):
    repo = owned(db, repo_id, user)
    version = record(
        db.repository_versions.find_one(
            {"_id": str(version_id), "repository_id": repo.id, "status": "completed"}
        )
    )
    if not version:
        raise HTTPException(404, "Completed repository version not found.")
    verify_repository(provider(user), repo)
    return version


@router.get("/repositories/{repo_id}/files")
def files(
    repo_id: UUID,
    version_id: UUID,
    offset: int = Query(0, ge=0),
    count: int = Query(100, ge=1, le=500),
    db: Database = Depends(session),
    user=Depends(current_user),
):
    version = snapshot(db, repo_id, version_id, user)
    return list(
        db.repository_files.find(
            {"version_id": version.id}, {"_id": 0, "path": 1, "language": 1, "size": 1}
        )
        .sort("path", 1)
        .skip(offset)
        .limit(count)
    )


@router.get("/repositories/{repo_id}/files/content")
def content(
    repo_id: UUID,
    version_id: UUID,
    path: str = Query(min_length=1, max_length=2048),
    db: Database = Depends(session),
    user=Depends(current_user),
):
    version = snapshot(db, repo_id, version_id, user)
    row = db.repository_files.find_one({"version_id": version.id, "path": path})
    if not row:
        raise HTTPException(404, "File not found.")
    return {"path": row["path"], "commit_sha": version.commit_sha, "content": row["content"]}
