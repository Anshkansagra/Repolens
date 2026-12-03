import os
from uuid import uuid4

import pytest

from app.store import database, initialize


@pytest.fixture
def mongo_db(monkeypatch):
    uri = os.environ.get("TEST_MONGODB_URI")
    if not uri:
        pytest.skip("Set TEST_MONGODB_URI to a test replica set to run database integration tests.")
    name = "repolens_test_" + uuid4().hex
    monkeypatch.setenv("MONGODB_URI", uri)
    monkeypatch.setenv("MONGODB_DATABASE", name)
    db = database()
    initialize(db)
    try:
        yield db
    finally:
        db.client.drop_database(name)
