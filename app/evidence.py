"""BM25 retrieval and exact citations for immutable source snapshots."""

import math
import re
from collections import Counter
from dataclasses import dataclass
from pathlib import PurePosixPath
from urllib.parse import quote

from fastapi import HTTPException
from pydantic import BaseModel

from .dependency_parser import _load_parsers
from .ingestion import SECRET_TEXT
from .ollama import semantic_scores
from .store import record

INSUFFICIENT = "I could not verify this from the indexed repository."
MAX_CHARS = 2400
MAX_LINES = 48
MAX_CONTEXT = 9000
MAX_CHUNKS = 12000
IDENTIFIERS = re.compile(r"[^\W_]+", re.UNICODE)
COMMON = frozenset(
    [
        "a",
        "an",
        "and",
        "are",
        "as",
        "at",
        "be",
        "by",
        "can",
        "do",
        "does",
        "for",
        "from",
        "how",
        "i",
        "in",
        "is",
        "it",
        "of",
        "on",
        "or",
        "project",
        "repository",
        "show",
        "tell",
        "that",
        "the",
        "this",
        "to",
        "what",
        "where",
        "which",
        "with",
    ]
)
ASSIGNMENT = re.compile(
    r"""(?ix)(?:api[_-]?key|password|access[_-]?token|client[_-]?secret|authorization)\s*["']?\s*[:=]\s*["'](?:bearer\s+)?[^"'\s]{6,}"""
)
SYMBOLS = {
    "function_definition",
    "class_definition",
    "class_declaration",
    "function_declaration",
    "method_definition",
    "interface_declaration",
    "type_alias_declaration",
}


def secret_like(value):
    return bool(SECRET_TEXT.search(value) or ASSIGNMENT.search(value))


class Evidence(BaseModel):
    file_path: str
    commit_sha: str
    language: str
    symbol: str | None
    start_line: int
    end_line: int
    text: str
    url: str


@dataclass
class Passage:
    path: str
    language: str
    symbol: str | None
    start: int
    lines: list[str]


def tokens(text):
    words = IDENTIFIERS.findall(re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", text).casefold())
    return [word for word in words if word not in COMMON and len(word) <= 100]


def symbol_starts(parser, content):
    if parser is None:
        return {}
    tree = parser.parse(content.encode())
    if tree.root_node.has_error:
        return {}
    starts = {}
    nodes = [tree.root_node]
    while nodes:
        node = nodes.pop()
        if node.type in SYMBOLS:
            name = node.child_by_field_name("name")
            if name is not None:
                starts[node.start_point.row] = (name.text.decode(), node.end_point.row)
        nodes.extend(reversed(node.named_children))
    return starts


def passages(file, parsers):
    lines = file.content.replace("\r\n", "\n").split("\n")
    if lines[-1] == "":
        lines.pop()
    starts = symbol_starts(parsers.get(PurePosixPath(file.path).suffix.lower()), file.content)
    collected = []
    size = start = 0
    symbol, end = None, -1
    for row, line in enumerate(lines):
        oversized = len(line) > MAX_CHARS
        boundary = row in starts or row == end + 1 or oversized
        if collected and (boundary or len(collected) >= MAX_LINES or size + len(line) + 1 > MAX_CHARS):
            if any(part.strip() for part in collected):
                yield Passage(file.path, file.language, symbol, start + 1, collected)
            collected, size = [], 0
        if row > end:
            symbol = None
        if row in starts:
            symbol, end = starts[row]
        if oversized:
            continue
        if not collected:
            start = row
        collected.append(line)
        size += len(line) + 1
    if collected and any(part.strip() for part in collected):
        yield Passage(file.path, file.language, symbol, start + 1, collected)


def reference(passage, sha, repo_url, offset=0, count=None):
    lines = passage.lines[offset:] if count is None else passage.lines[offset : offset + count]
    start = passage.start + offset
    end = start + len(lines) - 1
    return Evidence(
        file_path=passage.path,
        commit_sha=sha,
        language=passage.language,
        symbol=passage.symbol,
        start_line=start,
        end_line=end,
        text="\n".join(lines),
        url=f"{repo_url}/blob/{sha}/{quote(passage.path, safe='/')}#L{start}-L{end}",
    )


def retrieve(db, version, repo_url, question, path=None, language=None, k=5, hybrid=False):
    query = set(tokens(question))
    if not query and not hybrid:
        return []
    scope = {"version_id": version.id}
    if path:
        scope["path"] = path
    if language:
        scope["language"] = language
    parsers = _load_parsers()
    candidates = []
    df = Counter()
    population = total_length = 0
    for row in db.repository_files.find(scope).sort("path", 1).batch_size(8):
        file = record(row)
        for passage in passages(file, parsers):
            content = "\n".join(passage.lines)
            if secret_like(content) or secret_like(passage.path):
                continue
            terms = tokens(" ".join([passage.path, passage.symbol or "", content]))
            if not terms:
                continue
            population += 1
            if population > MAX_CHUNKS:
                raise HTTPException(
                    413, "Search exceeds the passage limit. Narrow the file or language filter."
                )
            total_length += len(terms)
            hits = Counter(term for term in terms if term in query)
            df.update(hits.keys())
            if hits or hybrid:
                candidates.append((passage, len(terms), hits))
    if not candidates:
        return []
    average = total_length / population

    def score(candidate):
        _, length, hits = candidate
        return sum(
            math.log1p((population - df[t] + 0.5) / (df[t] + 0.5))
            * (n * 2.2)
            / (n + 1.2 * (0.25 + 0.75 * length / average))
            for t, n in hits.items()
        )

    ranked = sorted(candidates, key=lambda c: (-score(c), c[0].path, c[0].start))
    if hybrid:
        scores = semantic_scores(db, version, [c[0] for c in candidates], question)
        semantic = sorted(zip(scores, candidates), key=lambda item: -item[0])
        fused = Counter()
        for ordering in (
            [c for c in ranked if c[2]],
            [c for similarity, c in semantic if similarity > 0.20],
        ):
            for rank, (p, _, _) in enumerate(ordering[:50], 1):
                fused[(p.path, p.start)] += 1 / (60 + rank)
        ranked = sorted(
            (c for c in candidates if (c[0].path, c[0].start) in fused),
            key=lambda c: (-fused[(c[0].path, c[0].start)], c[0].path, c[0].start),
        )
    result = []
    budget = MAX_CONTEXT
    for passage, _, _ in ranked:
        evidence = reference(passage, version.commit_sha, repo_url)
        if len(evidence.text) <= budget:
            result.append(evidence)
            budget -= len(evidence.text)
        if len(result) == k:
            break
    return result


def exact_citation(evidence, quotation, repo_url):
    """Accept only complete, contiguous lines with one unambiguous match."""
    if not quotation.strip():
        return None
    lines = evidence.text.split("\n")
    wanted = quotation.split("\n")
    offsets = [i for i in range(len(lines) - len(wanted) + 1) if lines[i : i + len(wanted)] == wanted]
    if len(offsets) != 1:
        return None
    passage = Passage(evidence.file_path, evidence.language, evidence.symbol, evidence.start_line, lines)
    return reference(passage, evidence.commit_sha, repo_url, offsets[0], len(wanted))
