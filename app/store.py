"""Managed MongoDB storage. Multi-document state transitions require a replica set."""

import os
import time
from functools import lru_cache
from types import SimpleNamespace
from uuid import uuid4

from pymongo import ASCENDING, MongoClient
from pymongo.database import Database

from .config import setting


def uid():
    return str(uuid4())


def now():
    return int(time.time())


@lru_cache
def _client(pid, uri):
    return MongoClient(uri, serverSelectionTimeoutMS=5000, connectTimeoutMS=5000, tz_aware=True)


def database() -> Database:
    client = _client(os.getpid(), setting("MONGODB_URI"))
    return client[os.environ.get("MONGODB_DATABASE") or "repolens"]


def session():
    return database()


def record(doc):
    if doc is None:
        return None
    return SimpleNamespace(id=doc["_id"], **{k: v for k, v in doc.items() if k != "_id"})


def atomic(db, operation):
    with db.client.start_session() as tx:
        return tx.with_transaction(operation)


def audit(db, user_id, action, object_id=None, tx=None):
    db.audit_logs.insert_one(
        {"_id": uid(), "user_id": user_id, "action": action, "object_id": object_id, "created_at": now()},
        session=tx,
    )


def initialize(db):
    unique = {
        "users": [("email",)],
        "login_sessions": [("refresh_hash",)],
        "auth_challenges": [("digest",), ("user_id", "kind")],
        "repositories": [("user_id", "github_id")],
        "repository_versions": [("repository_id", "commit_sha")],
        "repository_files": [("version_id", "path")],
        "rag_vectors": [("version_id", "model", "passage_key")],
    }
    for collection, indexes in unique.items():
        for fields in indexes:
            db[collection].create_index([(key, ASCENDING) for key in fields], unique=True)
    db.analysis_jobs.create_index([("status", 1), ("updated_at", 1)])
    db.analysis_jobs.create_index([("repository_id", 1), ("created_at", -1)])
    db.login_sessions.create_index("user_id")
    db.audit_logs.create_index("user_id")
    db.chat_turns.create_index([("user_id", 1), ("_id", -1)])
    db.chat_turns.create_index([("user_id", 1), ("version_id", 1), ("_id", -1)])


if __name__ == "__main__":
    initialize(database())
