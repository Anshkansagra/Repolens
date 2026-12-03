"""Run after the frontend build. Exercises the browser using a deterministic API fixture."""
import json
import os
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from playwright.sync_api import expect, sync_playwright

from app.main import app


@pytest.mark.parametrize("width", [1280, 390])
def test_dashboard_to_cited_source(width):
    repo_id, version, job_id = (str(uuid4()) for _ in range(3))
    base = "/repositories/" + repo_id
    sha = "a" * 40
    repo = dict(id=repo_id, owner="example", name="hello", default_branch="main",
                visibility="public", github_url="https://github.com/example/hello")
    job = dict(id=job_id, repository_id=repo_id, version_id=version, commit_sha=sha,
               branch="main", updated_at=1, processed=1, total=2, status="running", stage="indexing")
    cite = dict(file_path="README", start_line=2, end_line=3, commit_sha=sha,
                text="Hello\nWorld", url=repo["github_url"] + "/blob/" + sha + "/README#L2-L3")
    intel = dict(commit_sha=sha, files=[dict(path="README", language="Text", size=18)],
                 symbols=[], directories=[], packages=[], runs=[], warnings=[], frameworks=[],
                 languages={"Text": 1}, edges=[], landmarks=[], security=[])
    saved = []
    polls = 0
    client = TestClient(app)
    with sync_playwright() as pw:
        chrome = Path(os.getenv("CHROME_PATH") or "C:/Program Files/Google/Chrome/Application/chrome.exe")
        browser = pw.chromium.launch(executable_path=str(chrome) if chrome.is_file() else None)
        page = browser.new_page(viewport={"width": width, "height": 850})
        page.set_default_timeout(10000)
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))

        def serve(route):
            nonlocal polls
            path = urlsplit(route.request.url).path
            if not path.startswith("/api/v1/"):
                response = client.get(path)
                route.fulfill(status=response.status_code, headers=dict(response.headers), body=response.content)
                return
            path = path.removeprefix("/api/v1")
            if path == "/analysis-jobs/" + job_id:
                polls += 1
                if polls > 1:
                    job.update(status="completed", stage="completed", processed=2)
                route.fulfill(json=job)
            elif path == base + "/chat/stream":
                turn = dict(question="Greeting?", citations=[cite], answer=cite["text"], turn_id="0"*24)
                saved.append(turn)
                events = [dict(type="citation", citation=cite), dict(type="done", turn=turn)]
                route.fulfill(content_type="application/x-ndjson", body="".join(json.dumps(e)+"\n" for e in events))
            else:
                data = {"/investigations": [dict(repository="example/hello", repository_id=repo_id, version_id=version,
                                commit_sha=sha, file="README", excerpt=cite["text"], question=t["question"], turn_id=t["turn_id"]) for t in saved],
                        "/auth/refresh": {"access_token": "fixture"}, "/repositories": repo if route.request.method == "POST" else [],
                        base: repo, base+"/analyze": job, base+"/analysis": [job], base+"/intelligence": intel,
                        base+"/chat/history": saved, base+"/files/content": {"content": "Title\nHello\nWorld"}}
                route.fulfill(json=data[path])

        page.route("http://testserver/**", serve)
        page.goto("http://testserver/dashboard")
        page.get_by_label("GitHub repository URL").fill(repo["github_url"])
        page.get_by_role("button", name="Analyze repository").click()
        expect(page.get_by_text("Indexing · 1 / 2 files checked")).to_be_visible()
        assert page.url.endswith("/dashboard")
        page.get_by_role("link", name="Open workspace").click()
        page.get_by_role("button", name="Ask", exact=True).click()
        page.get_by_label("Question about this commit").fill("Greeting?")
        page.get_by_role("button", name="Ask Ollama").click()
        expect(page.locator("article").last).to_contain_text("Greeting?")
        page.goto("http://testserver/dashboard")
        expect(page.locator(".investigation-hero")).to_contain_text("Greeting?")
        page.get_by_role("link", name="Continue", exact=True).click()
        assert "turn=" in page.url
        entry = page.locator("article").last
        entry.get_by_role("button", name="View code").click()
        pane = page.get_by_role("dialog")
        expect(pane.locator("code")).to_have_text(["Hello", "World"])
        expect(pane.locator(".cited-lines span")).to_have_text(["2", "3"])
        assert pane.evaluate("d => d.matches(':modal')") == (width <= 700)
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        pane.get_by_role("button", name="Back to answer").click()
        expect(entry.get_by_role("button", name="View code")).to_be_focused()
        entry.get_by_role("button", name="View code").click()
        pane.get_by_role("link", name="Open full file").click()
        expect(page.locator(".source .selected")).to_contain_text("Hello")
        assert not errors, errors
        browser.close()
