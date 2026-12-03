"""Run inside the API image with an isolated MongoDB database, local Ollama and a PyPI OSV cache."""

from uuid import uuid4

from app.analysis_report import download
from app.harness import Request, workflow
from app.store import database, record


def main():
    db = database()
    if not db.name.startswith("repolens_test_"):
        raise ValueError("Use an isolated repolens_test_* database.")
    vid = str(uuid4())
    version = {"_id": vid, "repository_id": str(uuid4()), "commit_sha": "a" * 40, "status": "completed"}
    files = [
        ("README.md", "Markdown", "Hello World!"),
        ("src/client.py", "Python", "import requests\nrequests.get('https://example.org', verify=False)"),
        ("requirements.txt", "Text", "requests==2.19.0"),
        ("demo.txt", "Text", "example_token = ghp_" + "a7Q4x9Za1bC2dE3fG4hI5jK6lM7nO8pR9sT0"),
    ]
    rows = [dict(version_id=vid, path=p, language=lang, content=text) for p, lang, text in files]
    db.repository_versions.insert_one(version.copy())
    try:
        db.repository_files.insert_many(rows)
        result = workflow(
            db,
            record(version),
            "https://github.com/example/fixture",
            Request(version_id=vid, task="full", question="What greeting is printed in the README?"),
            rows,
        )
        assert result["status"] == "completed", result["errors"]
        findings = result["findings"]
        assert {"repository", "architecture", "explanation", "semgrep", "gitleaks", "osv-scanner"} <= {
            f["tool"] for f in findings
        }
        assert any(f["tool"] == "explanation" and f["title"] == "Hello World!" for f in findings)
        assert all(f["evidence"] == "[redacted]" for f in findings if f["tool"] == "gitleaks")
        assert rows[-1]["content"].split()[-1] not in str(result)
        for fmt in ("md", "pdf"):
            report = download({**result, "_id": vid, "commit_sha": version["commit_sha"]}, fmt)
            assert report.body
        assert result["usage"]["eval_count"] > 0
        print(result["trace"], result["usage"], len(findings), "verified findings")
    finally:
        for coll in [db.repository_files, db.rag_vectors]:
            coll.delete_many({"version_id": vid})
        db.repository_versions.delete_one({"_id": vid})


if __name__ == "__main__":
    main()
