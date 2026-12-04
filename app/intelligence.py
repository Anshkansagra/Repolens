"""Code intelligence over the signed-in user's immutable source snapshot."""

import ast
import json
import posixpath
import re
from collections import Counter
from pathlib import PurePosixPath
from uuid import UUID

from fastapi import APIRouter, Depends

from .auth import current_user
from .dependency_parser import _load_parsers, _extract_python_imports, _extract_js_imports, _iter_nodes
from .evidence import SYMBOLS
from .repositories import snapshot
from .security_tools import SECURITY_TOOLS
from .store import session

router = APIRouter(prefix="/api/v1/repositories/{repo_id}")


def resolve(path, ref, paths):
    parent = posixpath.dirname(path)
    if path.endswith(".py"):
        dots = len(ref) - len(ref.lstrip("."))
        folder = posixpath.join(parent, *([".."] * (dots - 1))) if dots else ""
        stem = posixpath.normpath(posixpath.join(folder, ref[dots:].replace(".", "/")))
        candidates = [stem + ".py", posixpath.join(stem, "__init__.py")]
        if not dots:
            # Flat scripts and src/ layouts import siblings without a package prefix.
            module = ref.replace(".", "/")
            for folder in (parent, "src"):
                if folder:
                    local = posixpath.join(folder, module)
                    candidates += [local + ".py", posixpath.join(local, "__init__.py")]
    elif ref.startswith("."):
        stem = posixpath.normpath(posixpath.join(parent, ref))
        candidates = [stem] + [
            p + ext for p in [stem, stem + "/index"] for ext in (".ts", ".tsx", ".js", ".jsx")
        ]
    else:
        return None
    return next((p for p in candidates if p in paths), None)


def inspect_files(rows):
    paths = {r["path"] for r in rows}
    files, symbols, edges, packages, warnings = [], [], set(), [], []
    landmarks = []
    parsers = _load_parsers()
    for r in rows:
        path, text = r["path"], r["content"]
        name = PurePosixPath(path)
        files.append({"path": path, "language": r["language"], "size": len(text.encode())})
        parser = parsers.get(name.suffix.lower())
        if parser:
            root = parser.parse(text.encode()).root_node
            if root.has_error:
                warnings.append(path)
            else:
                refs = (_extract_python_imports if name.suffix == ".py" else _extract_js_imports)(root)
                for ref in refs:
                    target = resolve(path, ref, paths)
                    if target and target != path:
                        edges.add((path, target))
                for node in _iter_nodes(root):
                    label = node.child_by_field_name("name")
                    if node.type in SYMBOLS and label:
                        symbols.append(
                            dict(
                                path=path,
                                name=label.text.decode(),
                                kind=node.type,
                                start=node.start_point.row + 1,
                                end=node.end_point.row + 1,
                            )
                        )
        if name.suffix == ".py":
            try:
                tree = ast.parse(text)
            except (ValueError, SyntaxError, RecursionError):
                tree = ast.Module(body=[], type_ignores=[])
            for n in ast.walk(tree):
                if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    for dec in n.decorator_list:
                        if (
                            isinstance(dec, ast.Call)
                            and isinstance(dec.func, ast.Attribute)
                            and dec.func.attr in {"get", "post", "put", "delete", "patch"}
                            and dec.args
                        ):
                            value = dec.args[0]
                            if (
                                isinstance(value, ast.Constant)
                                and isinstance(value.value, str)
                                and value.value.startswith("/")
                            ):
                                landmarks.append(
                                    {
                                        "path": path,
                                        "line": dec.lineno,
                                        "label": dec.func.attr.upper() + " " + value.value,
                                        "kind": "API route",
                                    }
                                )
                elif isinstance(n, (ast.Import, ast.ImportFrom)):
                    modules = [x.name for x in n.names] if isinstance(n, ast.Import) else [n.module or ""]
                    for mod in modules:
                        if mod.split(".")[0] in {
                            "pymongo",
                            "sqlite3",
                            "sqlalchemy",
                            "redis",
                            "psycopg",
                            "asyncpg",
                        }:
                            landmarks.append(
                                {"path": path, "line": n.lineno, "label": mod, "kind": "Database import"}
                            )
                elif (
                    isinstance(n, ast.If)
                    and isinstance(n.test, ast.Compare)
                    and isinstance(n.test.left, ast.Name)
                    and n.test.left.id == "__name__"
                    and len(n.test.ops) == 1
                    and isinstance(n.test.ops[0], ast.Eq)
                    and isinstance(n.test.comparators[0], ast.Constant)
                    and n.test.comparators[0].value == "__main__"
                ):
                    landmarks.append(
                        {"path": path, "line": n.lineno, "label": "Script entry point", "kind": "Entry point"}
                    )
        if name.name == "package-lock.json":
            try:
                locked = json.loads(text).get("packages", {})
                if isinstance(locked, dict):
                    root = locked.get("", {}) or {}
                    direct = {
                        k
                        for group in (
                            "dependencies",
                            "devDependencies",
                            "optionalDependencies",
                            "peerDependencies",
                        )
                        for k in (root.get(group) or {})
                    }
                    for loc, meta in locked.items():
                        if (
                            "node_modules/" in loc
                            and isinstance(meta, dict)
                            and isinstance(meta.get("version"), str)
                        ):
                            pkg = loc.rsplit("node_modules/", 1)[1]
                            packages.append(
                                dict(
                                    name=pkg,
                                    version=meta["version"],
                                    ecosystem="npm",
                                    kind="locked direct"
                                    if pkg in direct and loc == "node_modules/" + pkg
                                    else "locked transitive",
                                    path=path,
                                )
                            )
            except (TypeError, ValueError, AttributeError, RecursionError):
                warnings.append(path)
        if name.name == "package.json":
            try:
                manifest = json.loads(text)
                for group in ("dependencies", "devDependencies", "peerDependencies", "optionalDependencies"):
                    deps = manifest.get(group, {})
                    if isinstance(deps, dict):
                        packages.extend(
                            dict(name=k, version=v, ecosystem="npm", kind=group, path=path)
                            for k, v in deps.items()
                            if isinstance(v, str)
                        )
            except (ValueError, AttributeError, RecursionError):
                warnings.append(path)
        if name.name.startswith("requirements") and name.suffix == ".txt":
            for i, line in enumerate(text.splitlines(), 1):
                m = re.fullmatch(
                    r"\s*([\w.-]+)(?:\[[\w,.-]+\])?\s*([<>=!~][\w.,<>=!~*+-]+)?\s*(?:#.*)?", line
                )
                if m:
                    packages.append(
                        dict(
                            name=m[1],
                            version=m[2] or "Unpinned",
                            ecosystem="PyPI",
                            kind="declared",
                            path=path,
                            line=i,
                        )
                    )
    dirs = {str(parent) for p in paths for parent in PurePosixPath(p).parents if str(parent) != "."}
    return dict(
        files=files,
        symbols=symbols,
        edges=sorted(edges),
        landmarks=landmarks,
        packages=packages,
        warnings=warnings,
        languages=dict(Counter(f["language"] for f in files)),
        directories=sorted(dirs),
    )


@router.get("/intelligence")
def intelligence(repo_id: UUID, version_id: UUID, db=Depends(session), user=Depends(current_user)):
    v = snapshot(db, repo_id, version_id, user)
    rows = list(
        db.repository_files.find({"version_id": v.id}, {"path": 1, "content": 1, "language": 1}).sort(
            "path", 1
        )
    )
    data = inspect_files(rows)
    runs = list(
        db.agent_runs.find(
            {"user_id": user.id, "repository_id": str(repo_id), "version_id": v.id},
            {"task": 1, "status": 1, "created_at": 1, "errors": 1},
        )
        .sort("created_at", -1)
        .limit(50)
    )
    scan = db.agent_runs.find_one(
        {
            "user_id": user.id,
            "repository_id": str(repo_id),
            "version_id": v.id,
            "task": {"$in": ["full", "security"]},
        },
        sort=[("created_at", -1), ("_id", -1)],
    )
    findings = (
        [f for f in scan["findings"] if f["tool"] in SECURITY_TOOLS] if scan else []
    )
    framework_names = {
        "react",
        "vue",
        "angular",
        "@angular/core",
        "fastapi",
        "flask",
        "django",
        "express",
        "next",
        "svelte",
    }
    data["frameworks"] = sorted({p["name"] for p in data["packages"] if p["name"].lower() in framework_names})
    return {
        **data,
        "commit_sha": v.commit_sha,
        "runs": runs,
        "scan_status": scan["status"] if scan else None,
        "security": findings,
    }
