"""Offline, restartable import of the previous managed SQL schema into MongoDB."""

import uuid

from sqlalchemy import MetaData, Table, create_engine, select

from .config import setting
from .store import database, initialize

COLLECTIONS = (
    "users",
    "login_sessions",
    "auth_challenges",
    "repositories",
    "repository_versions",
    "repository_files",
    "analysis_jobs",
    "audit_logs",
)


def copy_snapshot(connection, target):
    initialize(target)
    marker = {"_id": "phase1_sql"}
    if not target.import_state.find_one(marker):
        if any(target[name].find_one({}, {"_id": 1}) is not None for name in COLLECTIONS):
            raise ValueError("Choose an empty MongoDB target. Existing application data was found.")
        target.import_state.insert_one({**marker, "status": "loading"})
    counts = {}
    for name in COLLECTIONS:
        table = Table(name, MetaData(), autoload_with=connection)
        count = 0
        for row in connection.execute(select(table).execution_options(yield_per=100)).mappings():
            doc = {key: str(value) if isinstance(value, uuid.UUID) else value for key, value in row.items()}
            doc["_id"] = doc.pop("id")
            if name == "analysis_jobs":
                ver = target.repository_versions.find_one({"_id": doc["version_id"]})
                repo = target.repositories.find_one({"_id": ver["repository_id"]})
                doc.update(
                    repository_id=repo["_id"],
                    user_id=repo["user_id"],
                    branch=ver["branch"],
                    commit_sha=ver["commit_sha"],
                )
            target[name].update_one({"_id": doc["_id"]}, {"$setOnInsert": doc}, upsert=True)
            if target[name].find_one({"_id": doc["_id"]}) != doc:
                raise ValueError(f"Conflicting {name} record. The target must be offline during import.")
            count += 1
        if target[name].count_documents({}) != count:
            raise ValueError(f"Count mismatch for {name}; verify the source and target.")
        counts[name] = count
    target.import_state.update_one(marker, {"$set": {"status": "complete", "counts": counts}})
    return counts


if __name__ == "__main__":
    source = create_engine(setting("SOURCE_DATABASE_URL"), isolation_level="REPEATABLE READ")
    with source.begin() as connection:
        connection.exec_driver_sql("SET TRANSACTION READ ONLY")
        for name, n in copy_snapshot(connection, database()).items():
            print(name, n)
