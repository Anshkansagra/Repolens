from functools import lru_cache
from uuid import uuid4

from sqlalchemy import create_engine, event
from sqlalchemy.orm import DeclarativeBase, Session

from .config import setting


class Base(DeclarativeBase):
    pass


def uid():
    return str(uuid4())


@lru_cache
def engine():
    url = setting("DATABASE_URL")
    db = create_engine(url, pool_pre_ping=True)
    if db.dialect.name == "sqlite":

        @event.listens_for(db, "connect")
        def enable_foreign_keys(connection, _):
            connection.execute("PRAGMA foreign_keys=ON")

    return db


def session():
    with Session(engine(), expire_on_commit=False) as db:
        yield db
