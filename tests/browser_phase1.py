"""Live browser acceptance check for a disposable RepoLens deployment.

Install Playwright and Chromium, then run this file with the deployment origin.
Creates a new test account and ingests the public octocat/Hello-World fixture.
"""

import argparse
import os
import secrets
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright


def check(origin):
    if urlsplit(origin).hostname not in {"localhost", "127.0.0.1"}:
        raise ValueError("Run this check against a disposable loopback deployment.")
    email = f"phase1-{secrets.token_hex(6)}@example.com"
    password = secrets.token_urlsafe(24)
    with sync_playwright() as browser_tools:
        browser = browser_tools.chromium.launch(executable_path=os.getenv("CHROME_PATH") or None)
        page = browser.new_page()
        errors = []
        page.on("pageerror", lambda ex: errors.append(str(ex)))
        page.goto(origin + "/register")
        page.get_by_label("Email address").fill(email)
        page.locator("input[name=password]").fill(password)
        page.get_by_role("button", name="Create account").click()
        expect(page.get_by_role("heading", name="RepoLens", exact=True)).to_be_visible()
        page.locator("#view").get_by_role("link", name="Analyze", exact=True).click()
        page.get_by_role("button", name="Choose a branch or commit").click()
        page.get_by_label("GitHub repository URL").fill("https://github.com/octocat/Hello-World")
        page.get_by_role("button", name="Load repository").click()
        expect(page.get_by_label("Branch", exact=True)).to_have_value("master", timeout=90000)
        page.get_by_role("button", name="Start ingestion").click()
        expect(page.get_by_role("link", name="Open workspace")).to_be_visible(timeout=180000)
        job_url = page.url
        expect(page.get_by_text("master", exact=False).first).to_be_visible()
        page.get_by_role("button", name="Sign out").click()
        expect(page.get_by_role("heading", name="Sign in")).to_be_visible()
        page.goto(job_url)
        expect(page.get_by_role("heading", name="Sign in")).to_be_visible()
        page.get_by_label("Email address").fill(email)
        page.locator("input[name=password]").fill(password)
        page.get_by_role("button", name="Sign in").click()
        expect(page).to_have_url(origin + "/dashboard")
        page.locator("#view").get_by_role("link", name="Analyze", exact=True).click()
        expect(page.get_by_role("link", name="octocat/Hello-World")).to_be_visible()
        page.get_by_role("link", name="octocat/Hello-World").click()
        expect(page.get_by_role("button", name="Ask", exact=True)).to_be_visible(timeout=60000)
        assert not errors, errors
        print("Browser verified registration, ingestion, persisted history, logout and sign-in.")
        browser.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("origin")
    check(parser.parse_args().origin.rstrip("/"))
