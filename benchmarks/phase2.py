"""Run with python -m benchmarks.phase2 in a disposable MongoDB/Ollama environment."""

import argparse
import json
import time
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import httpx

from app import ollama
from fastapi import HTTPException
from app.evidence import retrieve
from app.rag import select_evidence, verified_citations
from app.store import database

HERE = Path(__file__).resolve().parent


def source_files(case, cache):
    repo, sha = case["repository"], case["commit"]
    paths = [case["path"], case["readme"]]
    cached = cache / (repo.replace("/", "--") + ".json") if cache else None
    if cached and cached.exists():
        snapshot = json.loads(cached.read_text(encoding="utf-8"))
        if snapshot["case"]["commit"] == sha:
            return {path: snapshot["files"][path] for path in paths}
    files = {}
    for path in paths:
        response = httpx.get(f"https://raw.githubusercontent.com/{repo}/{sha}/{path}", timeout=60)
        response.raise_for_status()
        files[path] = "\n".join(response.text.splitlines()[:144]) + "\n"
    return files


def evaluate(db, case, cache):
    sha, path, line = case["commit"], case["path"], case["line"]
    url = "https://github.com/" + case["repository"]
    files = source_files(case, cache)
    assert files[path].splitlines()[line - 1] == case["quote"], "Gold line differs from pinned source"
    vid = str(uuid4())
    version = SimpleNamespace(id=vid, repository_id=case["repository"], commit_sha=sha)
    db.repository_versions.insert_one(
        {"_id": vid, "repository_id": version.repository_id, "commit_sha": sha, "status": "completed"}
    )
    try:
        db.repository_files.insert_many(
            [
                {
                    "version_id": vid,
                    "path": name,
                    "content": text,
                    "language": case["language"] if name == path else "Markdown",
                }
                for name, text in files.items()
            ]
        )
        hits = retrieve(db, version, url, case["question"], hybrid=True)
        error = None
        try:
            citations = list(verified_citations(case["question"], hits, url, select_evidence))
        except HTTPException as exc:
            error = exc.detail
            citations = []

        def relevant(hit):
            return hit.file_path == path and hit.commit_sha == sha and hit.start_line <= line <= hit.end_line

        correct = [c for c in citations if relevant(c)]
        return dict(
            repository=case["repository"],
            retrieved=len(hits),
            relevant=sum(map(relevant, hits)),
            citations=len(citations),
            relevant_citations=len(correct),
            exact_answer=len(citations) == 1 and len(correct) == 1 and correct[0].text == case["quote"],
            provider_error=error,
            returned_citations=[c.url for c in citations],
        )
    finally:
        for collection in [db.rag_vectors, db.repository_files]:
            collection.delete_many({"version_id": vid})
        db.repository_versions.delete_one({"_id": vid})


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--cases", type=Path, default=HERE / "phase2-cases.json")
    parser.add_argument("--cache", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    cases = json.loads(args.cases.read_text(encoding="utf-8"))
    db = database()
    if not db.name.startswith("repolens_benchmark_"):
        parser.error("Set MONGODB_DATABASE to an isolated repolens_benchmark_* database.")
    details = []
    start = time.monotonic()
    for case in cases:
        try:
            row = evaluate(db, case, args.cache)
        except HTTPException as exc:
            row = {
                "repository": case["repository"],
                "retrieved": 0,
                "relevant": 0,
                "citations": 0,
                "relevant_citations": 0,
                "exact_answer": False,
                "provider_error": exc.detail,
                "returned_citations": [],
            }
        details.append(row)
        print(json.dumps(row), flush=True)
    n = len(details)
    citations = sum(r["citations"] for r in details)
    result = dict(
        chat_model=ollama.chat_model(),
        embedding_model=ollama.embed_model(),
        cases=n,
        elapsed_seconds=round(time.monotonic() - start, 1),
        recall_at_5=sum(bool(r["relevant"]) for r in details) / n,
        precision_at_5=sum(r["relevant"] for r in details) / (5 * n),
        exact_answer_accuracy=sum(r["exact_answer"] for r in details) / n,
        citation_accuracy=sum(r["relevant_citations"] for r in details) / citations if citations else None,
        details=details,
    )
    args.output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in result.items() if k != "details"}))


if __name__ == "__main__":
    main()
