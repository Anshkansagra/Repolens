import base64
import hashlib
import hmac
import io
import json
import re
import time
import zipfile
from datetime import datetime, timezone
from urllib.parse import quote, urlencode, urlsplit

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse
from pymongo.database import Database

from .auth import COOKIE, authenticated, challenge, cipher, current_user, digest, take_challenge
from .config import jwt_secret, origin, setting
from .store import audit, now, record, session

router = APIRouter(prefix="/api/v1/auth/github")
REPO = re.compile(r"https://github\.com/([A-Za-z0-9-]{1,39})/([A-Za-z0-9_.-]{1,100})/?", re.IGNORECASE)
SHA = re.compile("[0-9a-f]{40}")
MAX_FILE_BYTES = 256 * 1024
MAX_ARCHIVE_BYTES = 32 * 1024 * 1024


class GitHubRateLimit(HTTPException):
    def __init__(self, delay):
        self.retry_at = now() + delay
        resume = datetime.fromtimestamp(self.retry_at, timezone.utc).strftime("%H:%M UTC on %d %b")
        super().__init__(429, f"GitHub API rate limit reached. Retry after {resume}.",
                         headers={"Retry-After": str(delay)})


def check_quota(response):
    if response.status_code not in (403, 429):
        return
    headers = response.headers
    exhausted = headers.get("x-ratelimit-remaining") == "0"
    if response.status_code == 403 and not exhausted and "retry-after" not in headers:
        prefix = next(response.iter_bytes(4096), b"").lower()
        if b"rate limit" not in prefix and b"abuse detection" not in prefix:
            return
    retry = headers.get("retry-after", "")
    reset = headers.get("x-ratelimit-reset", "")
    delay = max(1, int(retry) if retry.isdigit() else 0,
                int(reset) - now() + 1 if exhausted and reset.isdigit() else 0)
    raise GitHubRateLimit(delay if retry.isdigit() or (exhausted and reset.isdigit()) else 60)


def identity(url):
    match = REPO.fullmatch(url)
    if not match:
        raise HTTPException(422, "Enter an HTTPS github.com owner/repository URL.")
    owner, name = match.groups()
    name = name.removesuffix(".git")
    if name in {"", ".", ".."}:
        raise HTTPException(422, "Invalid GitHub repository name.")
    return owner, name


def require_sha(value):
    if not isinstance(value, str) or not SHA.fullmatch(value):
        raise HTTPException(502, "GitHub returned an invalid object identifier.")
    return value


def check_branch(value):
    if (
        not value
        or len(value) > 255
        or any(ord(c) < 33 for c in value)
        or any(c in value for c in ("..", "~", "^", ":", "?", "*", "[", "\\", "@{"))
        or value.startswith("/")
        or value.endswith("/")
    ):
        raise HTTPException(422, "Invalid branch.")
    return value


class GitHub:
    def __init__(self, token=None):
        self.headers = {"Accept": "application/vnd.github+json"}
        if token:
            self.headers["Authorization"] = "Bearer " + token

    def get(self, path, *, params=None, cap=4_000_000):
        for attempt in range(2):
            try:
                return self._read(path, params, cap)
            except HTTPException as exc:
                if attempt or exc.status_code != 502:
                    raise
                time.sleep(0.3)

    def _read(self, path, params, cap):
        try:
            with httpx.stream(
                "GET",
                "https://api.github.com" + path,
                headers=self.headers,
                params=params,
                timeout=15,
                follow_redirects=False,
            ) as response:
                if response.status_code != 200:
                    check_quota(response)
                    if response.status_code in (401, 403):
                        raise HTTPException(
                            403, "GitHub access was denied. Check your GitHub connection and permissions."
                        )
                    if response.status_code == 404:
                        raise HTTPException(
                            404,
                            "Repository or ref unavailable. Private repositories require GitHub access.",
                        )
                    if response.status_code == 409:
                        raise HTTPException(
                            409, "GitHub cannot resolve this ref. The repository may be empty."
                        )
                    if response.status_code == 422 and path == "/search/repositories":
                        raise HTTPException(422, "GitHub could not search those keywords. Try a shorter project description.")
                    if response.status_code == 422:
                        raise HTTPException(422, "GitHub rejected the selected branch or commit.")
                    raise HTTPException(502, "GitHub request failed.")
                buf = bytearray()
                for block in response.iter_bytes(65536):
                    buf.extend(block)
                    if len(buf) > cap:
                        raise HTTPException(413, "GitHub response exceeds the ingestion limit.")
                return json.loads(buf)
        except (httpx.HTTPError, ValueError):
            raise HTTPException(502, "GitHub is unavailable or returned invalid data.")

    def metadata(self, owner, name):
        return self.get(f"/repos/{owner}/{name}")

    def search_projects(self, query, max_size_kb):
        # Treat descriptions as text. Visibility and size qualifiers belong to the application.
        words = re.findall(r"[\w][\w.+#-]*", query)
        if not words:
            raise HTTPException(422, "Enter a project name or a few keywords.")
        keywords = " ".join(words)
        data = self.get("/search/repositories", params={
            "q": f"{keywords} is:public archived:false size:1..{max_size_kb}",
            "per_page": 15,
        })
        projects = []
        for item in data["items"]:
            if item.get("private", True) or item.get("archived"):
                continue
            owner, name = identity(item["html_url"])
            projects.append({
                "name": f"{owner}/{name}", "url": item["html_url"], "description": item.get("description"),
                "language": item.get("language"), "stars": item["stargazers_count"],
                "pushed_at": item.get("pushed_at"),
            })
        return {"items": projects, "incomplete": bool(data.get("incomplete_results"))}

    def branches(self, repo, page):
        return [
            b["name"] for b in self.get(base(repo) + "/branches", params={"per_page": 50, "page": page})
        ]

    def commits(self, repo, branch, page):
        return [
            require_sha(c["sha"])
            for c in self.get(
                base(repo) + "/commits", params={"sha": check_branch(branch), "per_page": 30, "page": page}
            )
        ]

    def resolve(self, repo, branch, sha):
        ref = quote(check_branch(branch), safe="")
        # Resolve branches through the refs endpoint so a tag cannot stand in for a branch.
        head = require_sha(self.get(base(repo) + "/git/ref/heads/" + ref)["object"]["sha"])
        if sha is not None and not SHA.fullmatch(sha):
            raise HTTPException(422, "Select a full lowercase commit SHA.")
        if sha and sha != head:
            comparison = self.get(base(repo) + f"/compare/{sha}...{head}", params={"per_page": 1})
            if comparison["status"] not in ("ahead", "identical"):
                raise HTTPException(422, "Selected commit is outside the selected branch.")
        commit = self.get(base(repo) + "/git/commits/" + (sha or head))
        if require_sha(commit["sha"]) != (sha or head):
            raise HTTPException(502, "GitHub returned a different commit.")
        return commit["sha"], require_sha(commit["tree"]["sha"])

    def tree(self, repo, tree_sha):
        tree = self.get(base(repo) + "/git/trees/" + require_sha(tree_sha), params={"recursive": 1})
        if tree.get("truncated") or len(tree["tree"]) > 20000:
            raise HTTPException(413, "Repository tree exceeds the supported limit.")
        return tree["tree"]

    def blob(self, repo, sha):
        data = self.get(base(repo) + "/git/blobs/" + require_sha(sha), cap=MAX_FILE_BYTES * 2)
        if data.get("encoding") != "base64" or data.get("sha") != sha:
            raise HTTPException(502, "Unexpected GitHub blob response.")
        try:
            raw = base64.b64decode("".join(data["content"].split()), validate=True)
        except (KeyError, ValueError):
            raise HTTPException(502, "Invalid GitHub blob.")
        if len(raw) > MAX_FILE_BYTES:
            raise HTTPException(413, "File exceeds the supported limit.")
        return raw

    def archive_blobs(self, repo, commit, files):
        """Read verified regular-file contents without extracting the archive to disk."""
        endpoint = "https://api.github.com" + base(repo) + "/zipball/" + require_sha(commit)
        try:
            with httpx.stream("GET", endpoint, headers=self.headers, timeout=15) as response:
                check_quota(response)
                if response.status_code != 302:
                    return {}
                location = response.headers.get("location", "")
            dest = urlsplit(location)
            if dest.scheme != "https" or dest.netloc != "codeload.github.com":
                return {}
            # Signed private archive redirects need no Authorization header.
            with httpx.stream("GET", location, timeout=20, follow_redirects=False) as response:
                check_quota(response)
                if response.status_code != 200:
                    return {}
                buf = io.BytesIO()
                started = time.monotonic()
                for chunk in response.iter_bytes(65536):
                    if buf.tell() + len(chunk) > MAX_ARCHIVE_BYTES or time.monotonic() - started > 60:
                        return {}
                    buf.write(chunk)
            wanted = {path: (sha, size) for path, sha, size, _ in files}
            blobs = {}
            with zipfile.ZipFile(buf) as archive:
                for member in archive.infolist():
                    path = member.filename.partition("/")[2]
                    if path not in wanted:
                        continue
                    sha, size = wanted[path]
                    if member.file_size != size or sha in blobs:
                        continue
                    raw = archive.read(member)
                    digest = hashlib.sha1(f"blob {size}\0".encode() + raw).hexdigest()
                    if digest == sha:
                        blobs[sha] = raw
            return blobs
        except (httpx.HTTPError, ValueError, zipfile.BadZipFile):
            return {}


def base(repo):
    return f"/repos/{repo.owner}/{repo.name}"


def callback_url():
    return origin() + "/api/v1/auth/github/callback"


def verifier(state):
    return hmac.new(jwt_secret().encode(), ("github-pkce:" + state).encode(), hashlib.sha256).hexdigest()


@router.post("/start")
def start(login=Depends(authenticated), db: Database = Depends(session)):
    client = setting("GITHUB_CLIENT_ID")
    setting("GITHUB_CLIENT_SECRET")
    cipher()
    state = challenge(db, login.user_id, "github", login.id)
    proof = base64.urlsafe_b64encode(hashlib.sha256(verifier(state).encode()).digest()).decode().rstrip("=")
    return {
        "url": "https://github.com/login/oauth/authorize?"
        + urlencode(
            {
                "client_id": client,
                "scope": "repo",
                "redirect_uri": callback_url(),
                "state": state,
                "code_challenge": proof,
                "code_challenge_method": "S256",
            }
        )
    }


@router.get("/callback", include_in_schema=False)
def callback(request: Request, state: str, code: str = "", db: Database = Depends(session)):
    login = record(
        db.login_sessions.find_one(
            {"refresh_hash": digest(request.cookies.get(COOKIE, "")), "expires": {"$gt": now()}}
        )
    )
    if not login or len(state) > 128:
        raise HTTPException(400, "GitHub connection requires the original signed-in browser.")
    user_id = take_challenge(db, "github", state, login.id)
    if not code or len(code) > 512:
        raise HTTPException(400, "GitHub connection was declined.")
    try:
        response = httpx.post(
            "https://github.com/login/oauth/access_token",
            headers={"Accept": "application/json"},
            data={
                "client_id": setting("GITHUB_CLIENT_ID"),
                "client_secret": setting("GITHUB_CLIENT_SECRET"),
                "redirect_uri": callback_url(),
                "code": code,
                "code_verifier": verifier(state),
            },
            timeout=15,
        )
        response.raise_for_status()
        data = response.json()
        if not data.get("access_token") or "repo" not in data.get("scope", "").split(","):
            raise HTTPException(403, "GitHub did not grant repository access.")
    except (httpx.HTTPError, ValueError):
        raise HTTPException(502, "GitHub authorization failed.")
    token = cipher().encrypt(data["access_token"].encode()).decode()
    db.users.update_one({"_id": user_id}, {"$set": {"github_token": token}})
    audit(db, user_id, "github_connected")
    return RedirectResponse("/dashboard", status_code=303, headers={"Referrer-Policy": "no-referrer"})


@router.delete("", status_code=204)
def disconnect(user=Depends(current_user), db: Database = Depends(session)):
    db.users.update_one({"_id": user.id}, {"$set": {"github_token": None}})
    audit(db, user.id, "github_disconnected")
