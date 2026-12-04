"""Browser acceptance test. Run explicitly after npm --prefix frontend run build."""

import os
from pathlib import Path
from uuid import uuid4
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright
import test_phase2

ready = test_phase2.ready


def test_workspace(ready, mongo_db):
    client, base, versions, user = ready
    id = base.rsplit("/", 1)[1]
    mongo_db.repositories.update_one(
        {"_id": id},
        {
            "$set": {
                "owner": "example",
                "name": "source",
                "visibility": "private",
                "default_branch": "main",
                "created_at": 1,
            }
        },
    )
    for i, vid in enumerate(versions):
        mongo_db.analysis_jobs.insert_one(
            dict(
                _id=str(uuid4()),
                repository_id=id,
                user_id=user.id,
                version_id=vid,
                branch="main",
                commit_sha=("ab"[i]) * 40,
                status="completed",
                stage="completed",
                processed=1,
                total=1,
                error=None,
                created_at=2 - i,
                updated_at=2 - i,
            )
        )
    other = str(uuid4())
    other_v = str(uuid4())
    original = mongo_db.repositories.find_one({"_id": id})
    mongo_db.repositories.insert_one({**original, "_id": other, "github_id": 42, "name": "other-source"})
    mongo_db.repository_versions.insert_one(
        {"_id": other_v, "repository_id": other, "status": "completed", "commit_sha": "c" * 40}
    )
    job = mongo_db.analysis_jobs.find_one({"repository_id": id})
    mongo_db.analysis_jobs.insert_one(
        {**job, "_id": str(uuid4()), "repository_id": other, "version_id": other_v, "commit_sha": "c" * 40}
    )
    with sync_playwright() as pw:
        exe = os.getenv("CHROME_PATH") or str(
            Path(os.environ.get("ProgramFiles", "")) / "Google/Chrome/Application/chrome.exe"
        )
        browser = pw.chromium.launch(executable_path=exe if Path(exe).is_file() else None)
        page = browser.new_page()
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))

        def serve(route):
            u = urlsplit(route.request.url)
            if u.path.endswith("/auth/refresh"):
                route.fulfill(json={"access_token": "fixture"})
                return
            response = client.request(
                route.request.method,
                u.path + ("?" + u.query if u.query else ""),
                content=route.request.post_data_buffer,
            )
            route.fulfill(status=response.status_code, headers=dict(response.headers), body=response.content)

        page.route("http://testserver/**", serve)
        page.goto("http://testserver/repositories/" + id)
        expect(page.get_by_role("heading", name="Overview", exact=True)).to_be_visible()
        page.get_by_role("button", name="Architecture", exact=True).click()
        page.locator(".react-flow__node").filter(has_text="src/auth flow.py").click()
        expect(page.locator(".source")).to_contain_text("refresh_token")
        page.get_by_label("Jump to symbol").select_option(label="refresh_token · L4")
        expect(page.locator(".source .selected")).to_contain_text("refresh_token")
        page.get_by_role("button", name="Ask", exact=True).click()
        expect(page.get_by_role("heading", name="Ask RepoLens")).to_be_visible()
        for name in ["Dependencies", "Security", "Documentation", "Reports", "History"]:
            page.get_by_role("button", name=name, exact=True).click()
            expect(page.get_by_role("heading", name=name, exact=True)).to_be_visible()
        page.get_by_label("Compare this commit with").select_option(versions[1])
        expect(page.get_by_text("Two completed security scans", exact=False)).to_be_visible()
        page.goto("http://testserver/compare")
        expect(page.get_by_role("button", name="Compare snapshots")).to_be_disabled()
        boxes = page.locator(".repo-picker input[type=checkbox]")
        expect(boxes).to_have_count(2)
        for box in boxes.all():
            box.check()
        page.get_by_role("button", name="Compare snapshots").click()
        expect(page.get_by_role("link", name="Open workspace")).to_have_count(2)
        assert not errors, errors
        browser.close()
