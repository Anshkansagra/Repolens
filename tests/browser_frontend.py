"""Run after the frontend build. Exercises the browser using a deterministic API fixture."""
import json
import os
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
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
    signed_in = False
    recent_searches = []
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
            nonlocal polls, signed_in
            path = urlsplit(route.request.url).path
            if not path.startswith("/api/v1/"):
                response = client.get(path)
                route.fulfill(status=response.status_code, headers=dict(response.headers), body=response.content)
                return
            path = path.removeprefix("/api/v1")
            if path == "/auth/refresh" and not signed_in:
                route.fulfill(status=401, json={"detail": "Session expired."})
            elif path == "/auth/login":
                signed_in = True
                route.fulfill(json={"access_token": "fixture"})
            elif path == "/search/repositories":
                query = parse_qs(urlsplit(route.request.url).query)["q"][0]
                if query == "limited":
                    route.fulfill(status=429, json={"detail": "GitHub API rate limit reached. Retry later."})
                    return
                if query in recent_searches:
                    recent_searches.remove(query)
                recent_searches.insert(0, query)
                items = []
                if query == "House Price Prediction System":
                    items = [
                        dict(name="example/housing", url="https://github.com/example/housing",
                             description="A housing model", language="Python", stars=25, pushed_at=None),
                        dict(name="example/hello", url=repo["github_url"],
                             description="Housing price forecasts", language="R", stars=10, pushed_at=None),
                    ]
                route.fulfill(json={"items": items, "incomplete": False, "recent_searches": recent_searches})
            elif path == "/analysis-jobs/" + job_id:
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
                data = {"/search/history": recent_searches,
                        "/auth/refresh": {"access_token": "fixture"}, "/repositories": repo if route.request.method == "POST" else ([repo] if polls else []),
                        base: repo, base+"/analyze": job, base+"/branches": ["main"], base+"/commits": [sha],
                        base+"/analysis": [job], base+"/intelligence": intel,
                        base+"/chat/history": saved, base+"/files/content": {"content": "Title\nHello\nWorld"}}
                route.fulfill(json=data[path])

        page.route("http://testserver/**", serve)
        page.goto("http://testserver/analyze")
        expect(page).to_have_url("http://testserver/login")
        if width == 390:
            page.goto("http://testserver/login?next=%2Fanalyze")
        page.get_by_label("Email address").fill("reader@example.com")
        page.get_by_label("Password", exact=True).fill("fixture-password")
        page.get_by_role("button", name="Sign in", exact=True).click()
        expect(page).to_have_url("http://testserver/dashboard")
        if width < 540:
            menu = page.get_by_role("button", name="Menu", exact=True)
            menu.click()
            expect(page.get_by_role("link", name="Profile")).to_be_visible()
            menu.press("Escape")
            expect(page.get_by_role("link", name="Profile")).to_be_hidden()
        workspace = page.locator("#view")
        expect(page.get_by_role("heading", level=1)).to_have_text("RepoLens")
        expect(workspace.locator(".workspace-card")).to_have_count(2)
        expect(workspace.locator("form")).to_have_count(0)
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        workspace.get_by_role("link", name="Analyze", exact=True).click()
        expect(page.get_by_role("heading", level=1)).to_have_text("Analyze")
        expect(page.get_by_text("Analyzed repositories will appear here.")).to_be_visible()
        page.get_by_label("GitHub repository URL").fill(repo["github_url"])
        if width > 900:
            page.get_by_role("button", name="Choose a branch or commit").click()
            page.get_by_role("button", name="Load repository").click()
            expect(page.get_by_label("Branch", exact=True)).to_have_value("main")
            page.get_by_label("Commit SHA", exact=False).fill(sha)
            with page.expect_request(lambda r: r.url.endswith(base+"/analyze")) as analyze_request:
                page.get_by_role("button", name="Start ingestion").click()
            assert analyze_request.value.post_data_json == {"branch": "main", "commit_sha": sha}
        else:
            page.get_by_role("button", name="Analyze repository").click()
        expect(page.get_by_text("Indexing · 1 / 2 files checked")).to_be_visible()
        assert page.url.endswith("/analyze")
        page.get_by_role("link", name="Open workspace").click()
        page.get_by_role("button", name="Ask", exact=True).click()
        page.get_by_label("Question about this commit").fill("Greeting?")
        page.get_by_role("button", name="Ask Ollama").click()
        expect(page.locator("article").last).to_contain_text("Greeting?")
        page.goto("http://testserver/dashboard#import")
        expect(page.get_by_role("heading", level=1)).to_have_text("Analyze")
        repository_filter = page.get_by_role("searchbox", name="Filter repositories")
        repository_filter.fill("missing")
        expect(page.get_by_text("No matching repositories.")).to_be_visible()
        repository_filter.fill("EXAMPLE/HEL")
        expect(page.locator(".library .repo-list").get_by_role("link", name="example/hello")).to_be_visible()
        repository_filter.fill("")
        expect(page.get_by_label("GitHub repository URL")).to_be_visible()
        page.get_by_role("link", name="Analysis history").click()
        expect(page.get_by_role("heading", name="Analysis history")).to_be_visible()
        page.get_by_role("link", name="Open workspace").click()
        page.get_by_role("button", name="Ask", exact=True).click()
        if width > 900:
            expect(page.get_by_role("button", name="Architecture", exact=True)).to_be_visible()
        else:
            expect(page.get_by_label("Analysis views")).to_be_visible()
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
        if width < 540:
            page.get_by_role("button", name="Menu", exact=True).click()
        page.get_by_role("navigation").get_by_role("link", name="Dashboard").click()
        workspace.get_by_role("link", name="Search", exact=True).click()
        expect(page.get_by_role("heading", level=1)).to_have_text("Search")
        expect(page.get_by_text("Your searches will appear here.")).to_be_visible()
        query = page.get_by_role("searchbox", name="Find a public GitHub repository")
        query.fill("limited")
        query.press("Enter")
        expect(page.get_by_text("GitHub API rate limit reached. Retry later.")).to_be_visible()
        query.fill("no matches")
        query.press("Enter")
        expect(page.get_by_text("No matching repositories.", exact=False)).to_be_visible()
        query.fill("House Price Prediction System")
        query.press("Enter")
        rows = page.get_by_role("list", name="Matching repositories").get_by_role("listitem")
        expect(rows).to_have_count(2)
        expect(rows.first).to_contain_text("example/housing")
        expect(rows.last).to_contain_text("10 stars")
        page.goto("http://testserver/search")
        recent = page.get_by_role("region", name="Recent searches")
        expect(recent.get_by_role("link")).to_have_text(["House Price Prediction System", "no matches"])
        recent.get_by_role("link", name="House Price Prediction System").click()
        expect(query).to_have_value("House Price Prediction System")
        expect(rows).to_have_count(2)
        expect(recent.get_by_role("link")).to_have_count(2)
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        with page.expect_request(lambda r: r.method == "POST" and r.url.endswith("/repositories")) as selected, \
             page.expect_request(lambda r: r.url.endswith(base+"/analyze")) as job_request:
            selection = "Start analysis of example/hello" if width > 900 else "Analyze example/hello"
            rows.last.get_by_role("button", name=selection, exact=True).click()
        assert selected.value.post_data_json == {"url": repo["github_url"]}
        assert job_request.value.post_data_json == {"branch": repo["default_branch"]}
        page.wait_for_url("**"+base+"/analyzing?job="+job_id)
        expect(page.get_by_role("link", name="Open workspace")).to_have_attribute("href", base+"?version="+version)
        assert not errors, errors
        browser.close()
