"""Reproduce the ValueError raised when wiring Phase 3 evidence into the job."""
import asyncio
import base64
import time

import httpx
from mongomock_motor import AsyncMongoMockClient

from app.db.analysis_store import AnalysisStore
from app.services.analysis.jobs import run_job

REPO_STACK = {
    "id": 2,
    "html_url": "https://github.com/octo/stack",
    "owner": {"login": "octo"},
    "name": "stack",
    "full_name": "octo/stack",
    "description": "House price prediction API with FastAPI and scikit-learn",
    "stargazers_count": 900,
    "topics": ["fastapi", "machine-learning", "house-price-prediction"],
}

STACK_FILES = {
    "requirements.txt": "fastapi==0.110.0\nscikit-learn>=1.4\npytest==8.0\n# comment\nuvicorn[standard]==0.29.0\n",
    "app/main.py": "import os\nfrom fastapi import FastAPI\nfrom sklearn.ensemble import RandomForestRegressor\n\napp = FastAPI()\n",
    "README.md": "# Stack\n\n![badge](x)\n\nHouse price prediction API built with FastAPI and scikit-learn.\n\n## Install\n",
}

STACK_TREE = [
    {"path": p, "type": "blob", "size": 100}
    for p in [
        *STACK_FILES,
        "tests/test_api.py",
        ".github/workflows/ci.yml",
        "Dockerfile",
        "node_modules/x/index.js",
        "assets/logo.png",
    ]
]


class FakeGitHub:
    def __init__(self):
        self.calls = []

    def handler(self, request):
        path = request.url.path
        self.calls.append(path)
        hdr = {
            "x-ratelimit-limit": "60",
            "x-ratelimit-remaining": "59",
            "x-ratelimit-reset": str(int(time.time()) + 3600),
        }
        if path == "/repos/octo/stack":
            return httpx.Response(200, json=REPO_STACK, headers=hdr)
        if path == "/repos/octo/stack/git/trees/main":
            return httpx.Response(200, headers=hdr, json={"sha": "t", "truncated": False, "tree": STACK_TREE})
        if path.startswith("/repos/octo/stack/contents/"):
            import base64

            name = path.removeprefix("/repos/octo/stack/contents/")
            if name in STACK_FILES:
                body = STACK_FILES[name].encode()
                return httpx.Response(
                    200, headers=hdr, json={"encoding": "base64", "size": len(body), "content": base64.b64encode(body).decode()}
                )
        return httpx.Response(404, json={"message": "Not Found"}, headers=hdr)


class FakeProvider:
    def __init__(self):
        self.client = httpx.AsyncClient(transport=httpx.MockTransport(FakeGitHub().handler))
        self.fail_times = 0

    async def get_repository(self, owner, repo):
        r = await self.client.get(f"/repos/{owner}/{repo}")
        if r.status_code == 404:
            raise RuntimeError("not found")
        import json

        return type("R", (), {"model_dump": lambda self, mode=None: r.json()})()

    async def get_tree(self, owner, repo, ref):
        r = await self.client.get(f"/repos/{owner}/{repo}/git/trees/{ref}", params={"recursive": "1"})
        d = r.json()
        return type("T", (), {"sha": d["sha"], "truncated": d["truncated"], "entries": d["tree"]})()

    async def get_file_text(self, owner, repo, path, ref):
        r = await self.client.get(f"/repos/{owner}/{repo}/contents/{path}", params={"ref": ref})
        d = r.json()
        return base64.b64decode(d["content"]).decode("utf-8")


async def main():
    provider = FakeProvider()
    store = AnalysisStore(AsyncMongoMockClient()["t"])
    job = asyncio.create_task(run_job("jid", "octo", "stack", provider, store))
    await job
    print("JOB DONE, exception:", job.exception())


if __name__ == "__main__":
    asyncio.run(main())
