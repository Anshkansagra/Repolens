"""Verify the cited chat flow in an authenticated browser on a completed Hello-World snapshot."""

import os
from playwright.sync_api import expect


def check(page, job_url, commit_sha):
    page.goto(job_url)
    question = page.get_by_label("Question about this commit")
    ask = page.get_by_role("button", name="Ask Ollama")
    prompts = ("What greeting is printed in the README?", "Quote that same greeting again.")
    for prompt in prompts:
        question.fill(prompt)
        previous = page.locator("article").count()
        with page.expect_response(lambda r: r.url.endswith("/chat/stream")) as response:
            ask.click()
        assert response.value.ok and "ndjson" in response.value.headers["content-type"]
        expect(page.locator("article")).to_have_count(previous + 1, timeout=150000)
        latest = page.locator("article").last
        expect(latest.get_by_role("heading")).to_have_text(prompt)
        expect(latest.locator("pre")).to_have_text("Hello World!")
        assert latest.locator("a").get_attribute("href").endswith(f"/blob/{commit_sha}/README#L1-L1")
    page.reload()
    expect(page.locator("article").last.get_by_role("heading")).to_have_text(prompts[-1], timeout=60000)
    expect(page.locator("article").last.locator("pre")).to_have_text("Hello World!")
    print("Verified default-model streaming, follow-up, pinned citation and history after reload.")


if __name__ == "__main__":
    from playwright.sync_api import sync_playwright
    from urllib.parse import urlsplit

    url = os.environ["PHASE2_TEST_JOB_URL"]
    if urlsplit(url).hostname not in {"localhost", "127.0.0.1"}:
        raise ValueError("Use a disposable loopback deployment.")
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=os.getenv("CHROME_PATH"))
        page = browser.new_page(storage_state=os.environ["PHASE2_TEST_STORAGE_STATE"])
        check(page, url, os.environ["PHASE2_TEST_COMMIT"])
        browser.close()
