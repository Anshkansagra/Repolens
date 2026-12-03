import base64
import hashlib
import io
import zipfile
from contextlib import contextmanager
from unittest.mock import Mock
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from app import auth, github, ingestion, repositories, worker
from app.main import app
from app.store import database, record

HEAD = "1" * 40
OLDER = "2" * 40
TREE = "3" * 40
BLOB = "4" * 40
SOURCE = b"def hello():\n    return 'hello'\n"
PASSWORD = "a sufficiently long test password"


def test_project_search_best_matches(monkeypatch):
    client = TestClient(app)
    url = "/api/v1/search/repositories"
    db = Mock()
    db.users.find_one_and_update.return_value = {"recent_searches": [{"query": "House Price Prediction System"}]}
    monkeypatch.setitem(app.dependency_overrides, auth.session, lambda: db)
    assert client.get(url, params={"q": "housing"}).status_code == 401
    assert client.get("/api/v1/search/history").status_code == 401
    monkeypatch.setitem(app.dependency_overrides, auth.current_user, lambda: record({"_id": "reader"}))
    provider = github.GitHub()
    monkeypatch.setattr(repositories, "provider", lambda user: provider)
    calls = []

    def search(path, *, params):
        calls.append((path, params))

        def repo(name, stars, **extra):
            return {"html_url": "https://github.com/example/"+name, "private": False,
                    "stargazers_count": stars, **extra}

        return {"items": [repo("housing", 5), repo("other", 42), repo("old", 10, archived=True),
                          repo("internal", 1, private=True)], "incomplete_results": True}

    monkeypatch.setattr(provider, "get", search)
    for invalid in [" ", "?!", "x"*161]:
        assert client.get(url, params={"q": invalid}).status_code == 422
    response = client.get(url, params={"q": "House Price Prediction System"})
    assert response.status_code == 200
    data = response.json()
    assert [item["name"] for item in data["items"]] == ["example/housing", "example/other"]
    assert data["incomplete"] is True
    assert data["recent_searches"] == ["House Price Prediction System"]
    assert calls == [("/search/repositories", {
        "q": f"House Price Prediction System is:public archived:false size:1..{ingestion.MAX_REPO_KB}",
        "per_page": 15,
    })]


@pytest.fixture
def service(mongo_db, monkeypatch):
    monkeypatch.setenv("APP_ORIGIN", "http://localhost:8000")
    monkeypatch.setenv("JWT_SECRET", "test-" * 10)
    monkeypatch.setenv("GITHUB_TOKEN_KEY", Fernet.generate_key().decode())
    monkeypatch.setenv("GITHUB_CLIENT_ID", "example")
    monkeypatch.setenv("GITHUB_CLIENT_SECRET", "example-secret")
    monkeypatch.setattr(auth, "limit", lambda *args: None)
    monkeypatch.setattr(repositories, "limit", lambda *args: None)
    monkeypatch.setattr(worker, "dispatch", lambda job_id: None)
    state = {"private": False, "fail": False, "truncated": False}

    @contextmanager
    def get(method, url, headers, **kwargs):
        path = urlsplit(url).path
        status = 200
        if state["private"] and headers.get("Authorization") != "Bearer sample-private-token":
            status, payload = 404, {}
        elif path == "/repos/example/project":
            payload = {
                "id": 123,
                "html_url": "https://github.com/example/project",
                "private": state["private"],
                "default_branch": "main",
                "size": 4,
            }
        elif path.endswith("/branches"):
            payload = [{"name": "main"}]
        elif path.endswith("/commits"):
            payload = [{"sha": HEAD}, {"sha": OLDER}]
        elif "/git/ref/heads/" in path:
            payload = {"object": {"sha": HEAD}}
        elif "/compare/" in path:
            payload = {"status": "ahead"}
        elif "/git/commits/" in path:
            payload = {"sha": path.split("/")[-1], "tree": {"sha": TREE}}
        elif "/git/trees/" in path:
            paths = [
                "hello.py",
                ".env",
                "vendor/pkg.py",
                "package-lock.json",
                "credentials.json",
                "binary.png",
            ]
            payload = {
                "truncated": state["truncated"],
                "tree": [
                    {"path": p, "sha": BLOB, "type": "blob", "mode": "100644", "size": len(SOURCE)}
                    for p in paths
                ],
            }
        elif "/git/blobs/" in path:
            if state["fail"]:
                status = 503
            payload = {"sha": BLOB, "encoding": "base64", "content": base64.b64encode(SOURCE).decode()}
        else:
            raise AssertionError(path)
        yield httpx.Response(status, json=payload)

    monkeypatch.setattr(github.httpx, "stream", get)
    with TestClient(app, base_url="http://localhost:8000") as client:
        yield client, state


def signup(client, email="reader@example.com"):
    res = client.post("/api/v1/auth/register", json={"email": email, "password": PASSWORD})
    assert res.status_code == 201, res.text
    return {"Authorization": "Bearer " + res.json()["access_token"]}


def test_recent_searches_are_bounded_and_account_owned(service, monkeypatch):
    client, _ = service
    first = signup(client)
    second = signup(client, "second@example.com")
    history = "/api/v1/search/history"
    assert client.get(history, headers=first).json() == []
    monkeypatch.setattr(github.GitHub, "get", lambda *args, **kwargs: {"items": []})
    for query in [f"Topic {i}" for i in range(11)] + ["  TOPIC   1  ", "???"]:
        response = client.get("/api/v1/search/repositories", headers=first, params={"q": query})
        assert response.status_code == (422 if query == "???" else 200)
    assert client.get(history, headers=first).json() == ["TOPIC 1"] + [f"Topic {i}" for i in range(10, 1, -1)]
    assert client.get(history, headers=second).json() == []


def submit(client, headers):
    result = client.post(
        "/api/v1/repositories", headers=headers, json={"url": "https://github.com/example/project"}
    )
    assert result.status_code in (200, 201), result.text
    return "/api/v1/repositories/" + result.json()["id"]


def analyze(client, headers, repo, sha=HEAD):
    result = client.post(repo + "/analyze", headers=headers, json={"branch": "main", "commit_sha": sha})
    assert result.status_code in (200, 202), result.text
    return result.json()


def test_auth_rotation_logout_and_reset(service, monkeypatch):
    client, _ = service
    headers = signup(client)
    old_cookie = client.cookies.get(auth.COOKIE)
    assert client.get("/api/v1/auth/me", headers=headers).json()["email"] == "reader@example.com"
    db = database()
    assert db.users.find_one()["password_hash"].startswith("$argon2id$")
    assert (
        client.post(
            "/api/v1/auth/login", json={"email": "reader@example.com", "password": "incorrect"}
        ).status_code
        == 401
    )
    assert (
        client.post("/api/v1/auth/refresh", headers={"Origin": "https://unrelated.example"}).status_code
        == 403
    )
    assert client.post("/api/v1/auth/refresh").status_code == 200
    assert (
        client.post("/api/v1/auth/refresh", headers={"Cookie": auth.COOKIE + "=" + old_cookie}).status_code
        == 401
    )
    assert client.post("/api/v1/auth/logout").status_code == 204
    assert client.get("/api/v1/auth/me", headers=headers).status_code == 401
    monkeypatch.setenv("SMTP_HOST", "localhost")
    monkeypatch.setenv("SMTP_FROM", "support@example.com")
    mail = []
    monkeypatch.setattr(auth, "send_reset", lambda recipient, token: mail.append(token))
    for email in ["reader@example.com", "unknown@example.com"]:
        assert client.post("/api/v1/auth/forgot-password", json={"email": email}).status_code == 202
    assert len(mail) == 1
    reset = {"token": mail[0], "password": "changed password 2026"}
    assert client.post("/api/v1/auth/reset-password", json=reset).status_code == 204
    assert client.post("/api/v1/auth/reset-password", json=reset).status_code == 400
    assert (
        client.post(
            "/api/v1/auth/login", json={"email": "reader@example.com", "password": reset["password"]}
        ).status_code
        == 200
    )


def test_private_oauth_and_disconnect(service, monkeypatch):
    client, state = service
    state["private"] = True
    headers = signup(client)
    data = {"url": "https://github.com/example/project"}
    assert client.post("/api/v1/repositories", headers=headers, json=data).status_code == 404
    start = client.post("/api/v1/auth/github/start", headers=headers)
    query = parse_qs(urlsplit(start.json()["url"]).query)
    assert query["code_challenge_method"] == ["S256"]
    callback = "/api/v1/auth/github/callback"

    def exchange(url, **kwargs):
        assert kwargs["data"]["code_verifier"] == github.verifier(query["state"][0])
        return httpx.Response(
            200,
            request=httpx.Request("POST", url),
            json={"access_token": "sample-private-token", "scope": "repo"},
        )

    monkeypatch.setattr(github.httpx, "post", exchange)
    assert client.get(callback, params={"state": "wrong", "code": "abc"}).status_code == 400
    params = {"state": query["state"][0], "code": "abc"}
    with TestClient(app) as other:
        signup(other, "other@example.com")
        assert other.get(callback, params=params).status_code == 400
    connected = client.get(callback, params=params, follow_redirects=False)
    assert connected.status_code == 303
    assert connected.headers["location"] == "/dashboard"
    assert client.get(callback, params=params).status_code == 400
    db = database()
    user = record(db.users.find_one({"email": "reader@example.com"}))
    assert "sample-private-token" not in user.github_token
    assert auth.github_token(user) == "sample-private-token"
    repo = submit(client, headers)
    job = analyze(client, headers, repo)
    ingestion.run_job(job["id"])
    url = repo + "/files?version_id=" + job["version_id"]
    assert client.get(url, headers=headers).status_code == 200
    assert client.delete("/api/v1/auth/github", headers=headers).status_code == 204
    assert client.get(url, headers=headers).status_code == 404


def test_versions_progress_and_ownership(service):
    client, _ = service
    h = signup(client)
    repo = submit(client, h)
    assert submit(client, h) == repo
    assert client.get(repo + "/branches", headers=h).json() == ["main"]
    assert client.get(repo + "/commits?branch=main", headers=h).json() == [HEAD, OLDER]
    job = analyze(client, h, repo)
    endpoint = "/api/v1/analysis-jobs/" + job["id"]
    assert job["stage"] == "queued"
    assert analyze(client, h, repo)["id"] == job["id"]
    ingestion.run_job(job["id"])
    ingestion.run_job(job["id"])
    result = client.get(endpoint, headers=h).json()
    assert (result["status"], result["processed"], result["total"]) == ("completed", 1, 1)
    assert '"stage":"completed"' in client.get(endpoint + "/events", headers=h).text
    assert analyze(client, h, repo)["id"] == job["id"]
    next_job = analyze(client, h, repo, OLDER)
    assert next_job["version_id"] != job["version_id"]
    ingestion.run_job(next_job["id"])
    query = "?version_id=" + job["version_id"]
    assert [f["path"] for f in client.get(repo + "/files" + query, headers=h).json()] == ["hello.py"]
    assert (
        client.get(repo + "/files/content" + query + "&path=hello.py", headers=h).json()["content"]
        == SOURCE.decode()
    )
    assert len(client.get(repo + "/analysis", headers=h).json()) == 2
    other = signup(client, "other@example.com")
    assert client.get("/api/v1/repositories", headers=other).json() == []
    for target in [
        repo,
        repo + "/analysis",
        repo + "/branches",
        repo + "/files" + query,
        endpoint,
        endpoint + "/events",
    ]:
        assert client.get(target, headers=other).status_code == 404
    assert client.post(endpoint + "/cancel", headers=other).status_code == 404
    assert client.delete(repo, headers=other).status_code == 404
    assert client.delete(repo, headers=h).status_code == 204
    db = database()
    assert db.repository_files.count_documents({}) == 0
    assert db.analysis_jobs.count_documents({}) == 0


def test_failure_retry_and_cancel(service):
    client, state = service
    h = signup(client)
    repo = submit(client, h)
    for mode in ("cancel", "truncated", "fail", "success"):
        job = analyze(client, h, repo)
        endpoint = "/api/v1/analysis-jobs/" + job["id"]
        if mode == "cancel":
            assert client.post(endpoint + "/cancel", headers=h).json()["status"] == "cancelled"
        state["truncated"] = mode == "truncated"
        state["fail"] = mode == "fail"
        ingestion.run_job(job["id"])
        result = client.get(endpoint, headers=h).json()
        assert result["status"] == {"cancel": "cancelled", "success": "completed"}.get(mode, "failed")
        db = database()
        assert db.repository_files.count_documents({}) == int(mode == "success")
    assert len(client.get(repo + "/analysis", headers=h).json()) == 4


@pytest.mark.parametrize(
    "url",
    [
        "C:/private",
        "file:///tmp/example",
        "https://github.com.attacker.invalid/a/b",
        "https://github.com/a/..",
        "https://github.com/a/b?token=x",
    ],
)
def test_url_validation(url):
    from fastapi import HTTPException

    with pytest.raises(HTTPException):
        github.identity(url)


def test_filter_and_limits():
    from fastapi import HTTPException

    def entry(path, **overrides):
        return dict({"path": path, "sha": BLOB, "size": 4, "mode": "100644", "type": "blob"}, **overrides)

    assert (
        ingestion.eligible(
            [
                entry("build/a.py"),
                entry("a.py", mode="120000"),
                entry("a.py", size=10**8),
                entry("x/../a.py"),
                entry("x.dll"),
                entry("vendor/lib.js"),
            ]
        )
        == []
    )
    with pytest.raises(HTTPException):
        ingestion.eligible([entry(f"code{i}.py") for i in range(ingestion.MAX_FILES + 1)])


def test_archive_uses_two_requests_and_verifies_file_identity(monkeypatch):
    repo = record({"_id": "r", "owner": "example", "name": "project"})
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as archive:
        archive.writestr("project-commit/main.py", SOURCE)
        archive.writestr("project-commit/other.py", SOURCE)
        archive.writestr("project-commit/.env", "ignored")
    sha = hashlib.sha1(f"blob {len(SOURCE)}\0".encode() + SOURCE).hexdigest()
    requests = []

    @contextmanager
    def stream(method, url, **kwargs):
        requests.append(url)
        if url.startswith("https://api.github.com/"):
            assert kwargs["headers"]["Authorization"] == "Bearer fixture"
            yield httpx.Response(302, headers={"location": "https://codeload.github.com/example/project/zip/" + HEAD})
        else:
            assert "headers" not in kwargs
            yield httpx.Response(200, content=data.getvalue())

    monkeypatch.setattr(github.httpx, "stream", stream)
    files = [("main.py", sha, len(SOURCE), "Python"), ("other.py", BLOB, len(SOURCE), "Python")]
    assert github.GitHub("fixture").archive_blobs(repo, HEAD, files) == {sha: SOURCE}
    assert len(requests) == 2 and requests[0].endswith("/zipball/" + HEAD)


@pytest.mark.parametrize("headers,body,delay", [
    ({"X-RateLimit-Remaining": "0", "X-RateLimit-Reset": "300"}, "", 201),
    ({"Retry-After": "91"}, "", 91),
    ({}, "secondary rate limit exceeded", 60),
])
def test_github_reset_headers(monkeypatch, headers, body, delay):
    monkeypatch.setattr(github, "now", lambda: 100)
    with pytest.raises(github.GitHubRateLimit) as err:
        github.check_quota(httpx.Response(403, headers=headers, text=body))
    assert err.value.retry_at == 100 + delay
    github.check_quota(httpx.Response(403, text="Resource not accessible"))


@pytest.mark.parametrize("cancel", [False, True])
def test_quota_pause_keeps_checked_files_and_waits(service, monkeypatch, cancel):
    client, _ = service
    headers = signup(client)
    base = submit(client, headers)
    job = analyze(client, headers, base)
    second = "5" * 40
    monkeypatch.setattr(github.GitHub, "tree", lambda *args: [
        dict(type="blob", mode="100644", path=p, sha=s, size=len(SOURCE))
        for p, s in [("a.py", BLOB), ("b.py", second)]
    ])
    monkeypatch.setattr(github.GitHub, "archive_blobs", lambda *args: {})
    calls = []

    def read(api, repo, sha):
        calls.append(sha)
        if calls == [BLOB, second]:
            raise github.GitHubRateLimit(90)
        return SOURCE

    monkeypatch.setattr(github.GitHub, "blob", read)
    ingestion.run_job(job["id"])
    db = database()
    endpoint = "/api/v1/analysis-jobs/" + job["id"]
    paused = client.get(endpoint, headers=headers).json()
    assert (paused["status"], paused["stage"], paused["processed"]) == ("queued", "waiting_for_github", 1)
    assert paused["retry_at"] >= ingestion.now() + 85
    assert db.repository_files.count_documents({}) == 0
    ingestion.run_job(job["id"])
    assert calls == [BLOB, second]
    if cancel:
        assert client.post(endpoint + "/cancel", headers=headers).json()["status"] == "cancelled"
        assert db.ingestion_checkpoints.count_documents({}) == 0
        monkeypatch.setattr(github.GitHub, "resolve", lambda *args: pytest.fail("retry must reuse pinned commit"))
        retried = client.post(endpoint + "/retry", headers=headers)
        assert retried.status_code == 202 and retried.json()["commit_sha"] == HEAD
        return
    db.analysis_jobs.update_one({"_id": job["id"]}, {"$set": {"retry_at": 0}})
    ingestion.run_job(job["id"])
    assert calls == [BLOB, second, second]
    assert client.get(endpoint, headers=headers).json()["status"] == "completed"
    assert db.repository_files.count_documents({}) == 2
    assert db.ingestion_checkpoints.count_documents({}) == 0


def test_missing_integrations_and_input_boundaries(service, monkeypatch):
    client, _ = service
    headers = signup(client)
    monkeypatch.delenv("GITHUB_CLIENT_ID", raising=False)
    monkeypatch.delenv("SMTP_HOST", raising=False)
    assert client.post("/api/v1/auth/github/start", headers=headers).status_code == 503
    assert (
        client.post("/api/v1/auth/forgot-password", json={"email": "user@example.com"}).status_code == 503
    )
    assert client.post("/api/v1/auth/login", content=b"x" * 32769).status_code == 413
    for path in ["/api/analyze", "/api/index", "/api/chat", "/api/dependencies"]:
        assert client.post(path, json={}).status_code == 404
    assert client.get("/api/v1/repositories").status_code == 401


def test_cancellation_while_retrieving(service, monkeypatch):
    client, _ = service
    headers = signup(client)
    repo = submit(client, headers)
    job = analyze(client, headers, repo)
    path = "/api/v1/analysis-jobs/" + job["id"]

    def cancel_before_write(*args):
        assert client.post(path + "/cancel", headers=headers).json()["status"] == "cancelled"
        return SOURCE

    monkeypatch.setattr(github.GitHub, "blob", cancel_before_write)
    ingestion.run_job(job["id"])
    assert client.get(path, headers=headers).json()["status"] == "cancelled"
    db = database()
    assert db.repository_files.count_documents({}) == 0


def test_lost_worker_is_recovered(service):
    client, _ = service
    headers = signup(client)
    repo = submit(client, headers)
    job = analyze(client, headers, repo)
    db = database()
    db.analysis_jobs.update_one(
        {"_id": job["id"]}, {"$set": {"status": "running", "updated_at": 0, "attempts": 1}}
    )
    ingestion.run_job(job["id"])
    db = database()
    result = record(db.analysis_jobs.find_one({"_id": job["id"]}))
    assert (result.status, result.attempts) == ("completed", 2)


def test_transient_provider_retry_is_bounded(monkeypatch):
    attempts = []
    statuses = iter((503, 200, 503, 503))

    @contextmanager
    def transient(*args, **kwargs):
        status = next(statuses)
        attempts.append(status)
        yield httpx.Response(status, json={"id": 1})

    monkeypatch.setattr(github.httpx, "stream", transient)
    api = github.GitHub()
    assert api.metadata("example", "project") == {"id": 1}
    from fastapi import HTTPException

    with pytest.raises(HTTPException) as error:
        api.metadata("example", "project")
    assert error.value.status_code == 502
    assert attempts == [503, 200, 503, 503]
