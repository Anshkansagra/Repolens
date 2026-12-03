import os
from urllib.parse import urlsplit

from dotenv import load_dotenv
from fastapi import HTTPException

load_dotenv()


def setting(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        raise HTTPException(503, f"{name} is not configured.")
    return value


def origin() -> str:
    value = os.getenv("APP_ORIGIN", "http://localhost:8000").rstrip("/")
    parsed = urlsplit(value)
    if parsed.scheme != "https" and not (
        parsed.scheme == "http" and parsed.hostname in {"localhost", "127.0.0.1", "::1"}
    ):
        raise RuntimeError("APP_ORIGIN requires HTTPS outside localhost.")
    if not parsed.hostname or parsed.path or parsed.query or parsed.fragment or parsed.username:
        raise RuntimeError("APP_ORIGIN must be a single origin.")
    return value


def jwt_secret() -> str:
    value = setting("JWT_SECRET")
    if len(value.encode()) < 32:
        raise HTTPException(503, "JWT_SECRET must contain at least 32 bytes.")
    return value


def secure_cookies() -> bool:
    return origin().startswith("https://")
