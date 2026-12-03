"""Ollama inference and a snapshot-scoped embedding cache in MongoDB."""

import hashlib
import json
import math
import os
import time
from contextvars import ContextVar

import httpx
from fastapi import HTTPException
from pymongo import UpdateOne

from .store import atomic

analysis_usage = ContextVar("analysis_usage", default=None)


class EmbeddingContextExceeded(Exception):
    pass


def chat_model():
    return os.getenv("OLLAMA_MODEL") or "qwen2.5:1.5b"


def embed_model():
    return os.getenv("OLLAMA_EMBED_MODEL") or "all-minilm"


def request(endpoint, payload):
    meter = analysis_usage.get()
    timeout = 120
    if meter is not None:
        timeout = min(timeout, meter["deadline"] - time.monotonic())
        units = len(json.dumps(payload, ensure_ascii=False).encode("utf-8"))
        if timeout <= 0 or meter["calls"] >= 32 or meter["input_bytes"] + units > 250_000:
            raise HTTPException(429, "Analysis inference budget reached.")
        meter["calls"] += 1
        meter["input_bytes"] += units
    url = (os.getenv("OLLAMA_BASE_URL") or "http://127.0.0.1:11434").rstrip("/")
    try:
        res = httpx.post(
            url + endpoint,
            json=payload,
            timeout=httpx.Timeout(timeout, connect=min(timeout, 5)),
            follow_redirects=False,
        )
        if res.status_code == 404:
            raise HTTPException(
                503, "Ollama model unavailable. Pull the configured model: " + payload["model"]
            )
        if endpoint == "/api/embed" and res.status_code == 400 and "context length" in res.text.lower():
            raise EmbeddingContextExceeded()
        res.raise_for_status()
        result = res.json()
        if not isinstance(result, dict):
            raise HTTPException(502, "Ollama returned an invalid response.")
        if meter is not None:
            for key in ("prompt_eval_count", "eval_count"):
                meter[key] += int(result.get(key, 0))
        return result
    except (httpx.HTTPError, ValueError):
        raise HTTPException(
            503, "Ollama did not respond successfully. Check the service and its configured models."
        )


def embed(texts, model):
    try:
        vectors = request("/api/embed", {"model": model, "input": texts}).get("embeddings")
    except EmbeddingContextExceeded:
        # Isolate the rejected passage, preserving the usual vectors for its batch mates.
        if len(texts) > 1:
            middle = len(texts) // 2
            return embed(texts[:middle], model) + embed(texts[middle:], model)
        text = texts[0]
        if len(text) < 2:
            raise HTTPException(502, "Ollama could not embed a single character.")
        middle = len(text) // 2
        left = embed([text[:middle]], model)[0]
        right = embed([text[middle:]], model)[0]
        if len(left) != len(right):
            raise HTTPException(502, "Ollama embedding dimensions changed.")
        vectors = [[a * middle + b * (len(text) - middle) for a, b in zip(left, right)]]
    if not isinstance(vectors, list) or len(vectors) != len(texts):
        raise HTTPException(502, "Ollama returned an invalid embedding batch.")
    for vector in vectors:
        if (
            not isinstance(vector, list)
            or not 1 <= len(vector) <= 8192
            or not all(isinstance(x, (int, float)) and math.isfinite(x) for x in vector)
        ):
            raise HTTPException(502, "Ollama returned an invalid embedding.")
        norm = math.sqrt(sum(x * x for x in vector))
        if not norm or not math.isfinite(norm):
            raise HTTPException(502, "Ollama returned an invalid embedding norm.")
        for i in range(len(vector)):
            vector[i] /= norm
    return vectors


def chat_fragments(payload):
    """Read the bounded Ollama NDJSON stream until the provider confirms completion."""
    url = (os.getenv("OLLAMA_BASE_URL") or "http://127.0.0.1:11434").rstrip("/")
    deadline = time.monotonic() + 120
    size = 0
    try:
        with httpx.stream(
            "POST", url + "/api/chat", json={**payload, "stream": True}, timeout=httpx.Timeout(120, connect=5)
        ) as response:
            response.raise_for_status()
            for line in response.iter_lines():
                if not line:
                    continue
                size += len(line)
                if size > 2_000_000 or time.monotonic() > deadline:
                    raise HTTPException(502, "Ollama exceeded the response budget.")
                chunk = json.loads(line)
                if "error" in chunk:
                    raise HTTPException(502, "Ollama interrupted the response.")
                content = chunk["message"]["content"]
                if not isinstance(content, str):
                    raise ValueError("Invalid message")
                yield content
                if chunk.get("done") is True:
                    return
    except (httpx.HTTPError, ValueError, KeyError, TypeError):
        raise HTTPException(503, "Ollama could not complete the response.")
    raise HTTPException(502, "Ollama ended the response early.")


def save_vectors(db, scope, updates):
    def save(tx):
        # Coordinate publication with repository deletion.
        if not db.repository_versions.update_one(
            {"_id": scope["version_id"], "status": "completed"},
            {"$inc": {"embedding_revision": 1}},
            session=tx,
        ).matched_count:
            raise HTTPException(404, "Snapshot no longer available.")
        db.rag_vectors.bulk_write(updates, session=tx)

    atomic(db, save)


def semantic_scores(db, version, passages, question):
    """Cache normalized vectors; scan the authorized, size-limited snapshot locally."""
    model = embed_model()
    query = embed([question], model)[0]
    scores = []
    deadline = time.monotonic() + 120
    for start in range(0, len(passages), 32):
        if time.monotonic() > deadline:
            raise HTTPException(503, "Embedding deadline reached. Saved batches will be reused on retry.")
        batch = passages[start : start + 32]
        texts = [p.path + "\n" + (p.symbol or "") + "\n" + "\n".join(p.lines) for p in batch]
        keys = [hashlib.sha256(t.encode()).hexdigest() for t in texts]
        scope = {"version_id": version.id, "model": model}
        cached = {
            r["passage_key"]: r
            for r in db.rag_vectors.find(
                {**scope, "passage_key": {"$in": keys}}, {"passage_key": 1, "vector": 1, "line_ranges": 1}
            )
        }
        missing = {k: t for k, t in zip(keys, texts) if k not in cached}
        if missing:
            vectors = embed(list(missing.values()), model)
            if any(len(v) != len(query) for v in vectors):
                raise HTTPException(502, "Ollama embedding dimensions changed.")
            cached.update({key: {"vector": v} for key, v in zip(missing, vectors, strict=True)})
        updates = []
        for key, passage in zip(keys, batch, strict=True):
            doc = cached[key]
            vector = doc["vector"]
            if len(vector) != len(query):
                raise HTTPException(
                    503,
                    "Stored vector dimension differs from the current model. Use a distinct embedding model tag.",
                )
            location = {"start_line": passage.start, "end_line": passage.start + len(passage.lines) - 1}
            if location not in doc.get("line_ranges", []):
                metadata = {
                    "repository_id": version.repository_id,
                    "commit_sha": version.commit_sha,
                    "file_path": passage.path,
                    "symbol": passage.symbol,
                    "language": passage.language,
                    "text": "\n".join(passage.lines),
                }
                updates.append(
                    UpdateOne(
                        {**scope, "passage_key": key},
                        {
                            "$set": metadata,
                            "$setOnInsert": {"vector": vector},
                            "$addToSet": {"line_ranges": location},
                        },
                        upsert=True,
                    )
                )
                doc.setdefault("line_ranges", []).append(location)
            scores.append(sum(x * y for x, y in zip(query, vector)))
        if updates:
            save_vectors(db, scope, updates)
    return scores
