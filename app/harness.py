"""Read-only, commit-scoped analysis workflow for managed repository snapshots."""

import ast
import re
import time
from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
from pathlib import PurePosixPath
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from langgraph.graph import END, START, StateGraph
from pydantic import BaseModel, Field
from typing_extensions import TypedDict
from uuid import UUID
from urllib.parse import quote

from .auth import current_user, limit
from .ollama import analysis_usage
from .evidence import retrieve, secret_like
from .rag import select_evidence, verified_citations
from .repositories import snapshot
from .security_tools import REDACTED_TOOLS, SECURITY_TOOLS, scan
from .store import atomic, now, session, uid

router = APIRouter(prefix="/api/v1/repositories/{repo_id}")
Task = Literal["repository", "architecture", "security", "explanation", "full"]


class Request(BaseModel):
    version_id: UUID
    task: Task | None = None
    question: str = Field(default="What does this project do?", min_length=1, max_length=1200)


class Finding(BaseModel):
    tool: str
    title: str
    file_path: str
    start_line: int = Field(ge=1)
    end_line: int = Field(ge=1)
    severity: Literal["info", "low", "medium", "high", "critical", "unknown"] = "info"
    target_file: str | None = None


class State(TypedDict, total=False):
    task: str
    task_plan: list[str]
    retries: int
    plan: list[str]
    trace: list[str]
    findings: list[dict]
    errors: list[str]
    report: str


def workflow(db, version, repo_url, request, files):
    deadline = time.monotonic() + 150
    sources = {f["path"]: f["content"].splitlines() for f in files}

    def repository():
        for f in files:
            if PurePosixPath(f["path"]).name.lower().startswith("readme"):
                for i, line in enumerate(sources[f["path"]], 1):
                    if line.strip() and not secret_like(line):
                        yield Finding(
                            tool="repository",
                            title=line.strip()[:240],
                            file_path=f["path"],
                            start_line=i,
                            end_line=i,
                        )
                        break
            if f["path"].endswith(".py"):
                for i, line in enumerate(sources[f["path"]], 1):
                    match = re.match(r"^\s*(?:from|import)\s+(fastapi|flask|django|pandas|numpy)\b", line)
                    if match or re.match(r"""^if __name__\s*==\s*['"]__main__['"]""", line):
                        yield Finding(
                            tool="repository",
                            title=("Uses " + match[1]) if match else "Python script entry point",
                            file_path=f["path"],
                            start_line=i,
                            end_line=i,
                        )

    def architecture():
        for f in files:
            if f["path"].endswith(".py"):
                try:
                    tree = ast.parse(f["content"])
                except (SyntaxError, ValueError, RecursionError):
                    continue
                for node in ast.walk(tree):
                    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        for decorator in node.decorator_list:
                            if (
                                isinstance(decorator, ast.Call)
                                and isinstance(decorator.func, ast.Attribute)
                                and decorator.func.attr in {"get", "post", "put", "patch", "delete"}
                                and decorator.args
                            ):
                                route = decorator.args[0]
                                if (
                                    isinstance(route, ast.Constant)
                                    and isinstance(route.value, str)
                                    and route.value.startswith("/")
                                ):
                                    yield Finding(
                                        tool="architecture",
                                        title=f"{decorator.func.attr.upper()} {route.value} → {node.name}",
                                        file_path=f["path"],
                                        start_line=decorator.lineno,
                                        end_line=node.lineno,
                                    )
                    if isinstance(node, (ast.Import, ast.ImportFrom)):
                        names = (
                            [n.name for n in node.names]
                            if isinstance(node, ast.Import)
                            else [node.module or "."]
                        )
                        for name in names:
                            module = name.replace(".", "/")
                            target = next(
                                (p for p in (module + ".py", module + "/__init__.py") if p in sources), None
                            )
                            yield Finding(
                                tool="architecture",
                                title="Imports " + name,
                                target_file=target,
                                file_path=f["path"],
                                start_line=node.lineno,
                                end_line=node.end_lineno,
                            )

    def explanation():
        hits = retrieve(db, version, repo_url, request.question, hybrid=True)
        for hit in verified_citations(request.question, hits, repo_url, select_evidence):
            yield Finding(
                tool="explanation",
                title=hit.text,
                file_path=hit.file_path,
                start_line=hit.start_line,
                end_line=hit.end_line,
            )

    # Only these fixed read-only tools can be selected by the supervisor.
    registry = {"repository": repository, "architecture": architecture, "explanation": explanation}
    graph = StateGraph(State)
    task = request.task
    if task is None:
        task = next(
            (
                name
                for name, pattern in [
                    ("full", r"\bfull analysis\b"),
                    ("security", r"\b(security|vulnerabilit\w*|secrets?)\b"),
                    ("architecture", r"\b(architecture|dependencies|imports?)\b"),
                    ("repository", r"\b(overview|layout|entry point)\b"),
                ]
                if re.search(pattern, request.question, re.I)
            ),
            "explanation",
        )
    plan = list(registry) + ["security"] if task == "full" else list(dict.fromkeys(["repository", task]))
    graph.add_node(
        "supervisor",
        lambda s: {
            "task": task,
            "task_plan": plan,
            "plan": plan,
            "trace": ["supervisor"],
            "findings": [],
            "errors": [],
            "retries": 0,
        },
    )

    def execute(state):
        name, *remaining = state["plan"]
        errors = list(state["errors"])
        findings = list(state["findings"])
        try:
            if time.monotonic() >= deadline:
                raise TimeoutError()
            if name == "security":
                raw, issues = scan(files, deadline)
                errors.extend(issues)
                items = (Finding.model_validate(x) for x in raw)
            else:
                if name == "explanation":
                    try:
                        items = list(explanation())
                    except HTTPException as exc:
                        if exc.status_code == 503 and time.monotonic() < deadline:
                            state["retries"] += 1
                            items = list(explanation())
                        else:
                            raise
                else:
                    items = registry[name]()
            for i, item in enumerate(items):
                if i >= 150:
                    errors.append(name + ": result limit reached")
                    break
                findings.append(item.model_dump())
        except (HTTPException, TimeoutError) as exc:
            errors.append(name + ": " + str(getattr(exc, "detail", "time limit reached")))
        return {
            "plan": remaining,
            "trace": [*state["trace"], name],
            "findings": findings,
            "errors": errors,
            "retries": state["retries"],
        }

    def verify(state):
        valid = []
        for item in state["findings"]:
            lines = sources.get(item["file_path"], [])
            if 1 <= item["start_line"] <= item["end_line"] <= len(lines):
                url = f"{repo_url}/blob/{version.commit_sha}/{quote(item['file_path'], safe='/')}#L{item['start_line']}-L{item['end_line']}"
                excerpt = "\n".join(lines[item["start_line"] - 1 : item["end_line"]])
                evidence = (
                    "[redacted]" if item["tool"] in REDACTED_TOOLS or secret_like(excerpt) else excerpt[:1200]
                )
                valid.append({**item, "url": url, "evidence": evidence})
        errors = list(state["errors"])
        if len(valid) != len(state["findings"]):
            errors.append("Verification rejected an invalid source range.")
        return {"findings": valid, "errors": errors, "trace": [*state["trace"], "verification"]}

    def parallel(state):
        def isolated(name):
            return execute({**state, "plan": [name], "trace": [], "errors": [], "findings": [], "retries": 0})

        with ThreadPoolExecutor(max_workers=2) as workers:
            jobs = [workers.submit(copy_context().run, isolated, name) for name in state["plan"]]
            results = [job.result() for job in jobs]
        return {
            "plan": [],
            "trace": state["trace"] + [n for r in results for n in r["trace"]],
            "findings": state["findings"] + [f for r in results for f in r["findings"]],
            "errors": state["errors"] + [e for r in results for e in r["errors"]],
            "retries": state["retries"] + sum(r["retries"] for r in results),
        }

    def report(state):
        text = "\n".join(
            f"{f['title']} ({f['file_path']} lines {f['start_line']}–{f['end_line']})"
            for f in state["findings"]
        )
        return {"report": text or "No verified evidence returned.", "trace": [*state["trace"], "report"]}

    graph.add_node("execute", execute)
    graph.add_node("parallel", parallel)
    graph.add_node("verify", verify)
    graph.add_node("write_report", report)
    graph.add_edge(START, "supervisor")
    graph.add_edge("supervisor", "execute")
    graph.add_conditional_edges(
        "execute", lambda s: "parallel" if len(s["plan"]) > 1 else ("execute" if s["plan"] else "verify")
    )
    graph.add_edge("parallel", "verify")
    graph.add_edge("verify", "write_report")
    graph.add_edge("write_report", END)
    meter = {"deadline": deadline, "calls": 0, "input_bytes": 0, "prompt_eval_count": 0, "eval_count": 0}
    token = analysis_usage.set(meter)
    try:
        result = graph.compile().invoke({"plan": []}, {"recursion_limit": 10})
    finally:
        analysis_usage.reset(token)
    del meter["deadline"]
    return {**result, "usage": meter, "status": "partial" if result["errors"] else "completed"}


@router.post("/agent-runs", status_code=201)
def run(repo_id: UUID, data: Request, db=Depends(session), user=Depends(current_user)):
    limit("agent:" + user.id, 10, 3600)
    version = snapshot(db, repo_id, data.version_id, user)
    if secret_like(data.question):
        raise HTTPException(422, "Remove credential-like text from the question.")
    repo = db.repositories.find_one({"_id": str(repo_id), "user_id": user.id})
    if not repo:
        raise HTTPException(404, "Repository no longer available.")
    files = list(
        db.repository_files.find({"version_id": version.id}, {"path": 1, "content": 1}).sort("path", 1)
    )
    started = time.monotonic()
    state = workflow(db, version, repo["github_url"], data, files)
    row = {
        "_id": uid(),
        "repository_id": str(repo_id),
        "user_id": user.id,
        "version_id": version.id,
        "commit_sha": version.commit_sha,
        "task": data.task,
        "created_at": now(),
        "elapsed_seconds": round(time.monotonic() - started, 3),
        **state,
    }

    def save(tx):
        if not db.repository_versions.update_one(
            {"_id": version.id, "status": "completed"}, {"$inc": {"analysis_revision": 1}}, session=tx
        ).matched_count:
            raise HTTPException(404, "Snapshot no longer available.")
        db.agent_runs.insert_one(row.copy(), session=tx)

    atomic(db, save)
    return row


@router.get("/security/findings")
def findings(repo_id: UUID, version_id: UUID, db=Depends(session), user=Depends(current_user)):
    version = snapshot(db, repo_id, version_id, user)
    run = db.agent_runs.find_one(
        {
            "version_id": version.id,
            "repository_id": str(repo_id),
            "user_id": user.id,
            "task": {"$in": ["security", "full"]},
        },
        sort=[("created_at", -1), ("_id", -1)],
    )
    if not run:
        raise HTTPException(404, "No security analysis has been run for this snapshot.")
    return {
        "run_id": run["_id"],
        "commit_sha": version.commit_sha,
        "status": run.get("status"),
        "created_at": run.get("created_at"),
        "errors": run["errors"],
        "findings": [f for f in run["findings"] if f["tool"] in SECURITY_TOOLS],
    }


@router.get("/agent-runs/{run_id}/report")
def download_report(
    repo_id: UUID,
    run_id: UUID,
    version_id: UUID,
    format: Literal["md", "pdf", "json"] = "md",
    db=Depends(session),
    user=Depends(current_user),
):
    from .analysis_report import download

    version = snapshot(db, repo_id, version_id, user)
    row = db.agent_runs.find_one(
        {"_id": str(run_id), "version_id": version.id, "repository_id": str(repo_id), "user_id": user.id}
    )
    if not row:
        raise HTTPException(404, "Report not found.")
    return download(row, format)
