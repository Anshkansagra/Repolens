"""Phase 1 persistence. Times are Unix seconds in UTC."""

import time

from sqlalchemy import BigInteger, Column, ForeignKey, Integer, String, Text, UniqueConstraint, Uuid

from .db import Base, uid


def pk():
    return Column(Uuid(as_uuid=False), primary_key=True, default=uid)


def ref(target):
    return Column(
        Uuid(as_uuid=False), ForeignKey(target + ".id", ondelete="CASCADE"), nullable=False, index=True
    )


def now():
    return int(time.time())


class User(Base):
    __tablename__ = "users"
    id = pk()
    email = Column(String(320), nullable=False, unique=True)
    password_hash = Column(Text, nullable=False)
    github_token = Column(Text)
    created_at = Column(BigInteger, nullable=False, default=now)


class LoginSession(Base):
    __tablename__ = "login_sessions"
    id = pk()
    user_id = ref("users")
    refresh_hash = Column(String(64), nullable=False, unique=True)
    expires = Column(BigInteger, nullable=False)


class Challenge(Base):
    __tablename__ = "auth_challenges"
    id = pk()
    user_id = ref("users")
    kind = Column(String(15), nullable=False)
    digest = Column(String(64), nullable=False, unique=True)
    binding = Column(String(64))
    expires = Column(BigInteger, nullable=False)


class Repository(Base):
    __tablename__ = "repositories"
    __table_args__ = (UniqueConstraint("user_id", "github_id"),)
    id = pk()
    user_id = ref("users")
    github_id = Column(BigInteger, nullable=False)
    owner = Column(String(100), nullable=False)
    name = Column(String(100), nullable=False)
    github_url = Column(Text, nullable=False)
    visibility = Column(String(16), nullable=False)
    default_branch = Column(Text, nullable=False)
    created_at = Column(BigInteger, nullable=False, default=now)


class Version(Base):
    __tablename__ = "repository_versions"
    __table_args__ = (UniqueConstraint("repository_id", "commit_sha"),)
    id = pk()
    repository_id = ref("repositories")
    commit_sha = Column(String(40), nullable=False)
    branch = Column(Text, nullable=False)
    tree_sha = Column(String(40), nullable=False)
    status = Column(String(20), nullable=False, default="queued")
    analyzed_at = Column(BigInteger)


class File(Base):
    __tablename__ = "repository_files"
    __table_args__ = (UniqueConstraint("version_id", "path"),)
    id = pk()
    version_id = ref("repository_versions")
    path = Column(Text, nullable=False)
    blob_sha = Column(String(40), nullable=False)
    language = Column(String(50), nullable=False)
    size = Column(Integer, nullable=False)
    content = Column(Text, nullable=False)


class Job(Base):
    __tablename__ = "analysis_jobs"
    id = pk()
    version_id = ref("repository_versions")
    status = Column(String(20), nullable=False, default="queued", index=True)
    stage = Column(String(50), nullable=False, default="queued")
    processed = Column(Integer, nullable=False, default=0)
    total = Column(Integer, nullable=False, default=0)
    error = Column(Text)
    lease = Column(String(36))
    attempts = Column(Integer, nullable=False, default=0)
    updated_at = Column(BigInteger, nullable=False, default=now)
    created_at = Column(BigInteger, nullable=False, default=now)


class Audit(Base):
    __tablename__ = "audit_logs"
    id = pk()
    user_id = ref("users")
    action = Column(String(60), nullable=False)
    object_id = Column(String(64))
    created_at = Column(BigInteger, nullable=False, default=now)
