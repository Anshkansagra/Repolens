import hashlib
import logging
import os
import secrets
import smtplib
import ssl
from email.message import EmailMessage
from functools import lru_cache
from uuid import UUID

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import VerificationError
from cryptography.fernet import Fernet, InvalidToken
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, Response
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, EmailStr, Field, SecretStr
from pymongo import ReturnDocument
from pymongo.database import Database
from pymongo.errors import DuplicateKeyError
from redis import Redis, RedisError

from .config import jwt_secret, origin, secure_cookies, setting
from .store import atomic, audit, now, record, session, uid

router = APIRouter(prefix="/api/v1/auth")
bearer = HTTPBearer(auto_error=False)
passwords = PasswordHasher()
DUMMY_PASSWORD = passwords.hash(secrets.token_urlsafe())
COOKIE = "repolens_refresh"
COOKIE_PATH = "/api/v1/auth"
ACCESS_SECONDS = 900
REFRESH_SECONDS = 30 * 86400


class Credentials(BaseModel):
    email: EmailStr
    password: SecretStr = Field(min_length=1, max_length=256)


class Registration(Credentials):
    password: SecretStr = Field(min_length=12, max_length=256)


class EmailRequest(BaseModel):
    email: EmailStr


class ResetRequest(BaseModel):
    token: str = Field(min_length=32, max_length=128)
    password: SecretStr = Field(min_length=12, max_length=256)


class Profile(BaseModel):
    id: UUID
    email: EmailStr
    github_connected: bool


class Tokens(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in: int = ACCESS_SECONDS


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


@lru_cache
def limiter():
    return Redis.from_url(setting("REDIS_URL"), socket_connect_timeout=3, socket_timeout=3)


def limit(key: str, maximum: int, seconds: int):
    try:
        count = limiter().eval(
            "local n=redis.call('INCR',KEYS[1]); if n==1 then redis.call('EXPIRE',KEYS[1],ARGV[1]) end; return n",
            1,
            "repolens:limit:" + digest(key),
            seconds,
        )
    except RedisError:
        raise HTTPException(503, "Rate limit service is unavailable.")
    if count > maximum:
        raise HTTPException(
            429, "Request limit reached. Try again later.", headers={"Retry-After": str(seconds)}
        )


def auth_limit(request: Request):
    limit("auth:" + (request.client.host if request.client else "unknown"), 40, 300)


def cipher():
    try:
        return Fernet(setting("GITHUB_TOKEN_KEY"))
    except ValueError:
        raise HTTPException(503, "GITHUB_TOKEN_KEY must be a Fernet key.")


def github_token(user):
    if not user.github_token:
        return None
    try:
        return cipher().decrypt(user.github_token.encode()).decode()
    except InvalidToken:
        raise HTTPException(503, "Stored GitHub connection cannot be decrypted.")


def authenticated(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer), db: Database = Depends(session)
):
    if credentials:
        try:
            data = jwt.decode(
                credentials.credentials,
                jwt_secret(),
                algorithms=["HS256"],
                issuer="repolens",
                audience="repolens-api",
                options={"require": ["exp", "sub", "sid", "iat"]},
            )
            login = record(db.login_sessions.find_one({"_id": str(UUID(data["sid"]))}))
            if login and login.expires > now() and login.user_id == data["sub"]:
                return login
        except (jwt.InvalidTokenError, ValueError, TypeError):
            pass
    raise HTTPException(401, "Sign in required.", headers={"WWW-Authenticate": "Bearer"})


def current_user(login=Depends(authenticated), db: Database = Depends(session)):
    return record(db.users.find_one({"_id": login.user_id}))


def issue(response, login, refresh):
    token = jwt.encode(
        {
            "sub": login.user_id,
            "sid": login.id,
            "iat": now(),
            "exp": now() + ACCESS_SECONDS,
            "iss": "repolens",
            "aud": "repolens-api",
        },
        jwt_secret(),
        algorithm="HS256",
    )
    response.set_cookie(
        COOKIE,
        refresh,
        httponly=True,
        secure=secure_cookies(),
        samesite="lax",
        path=COOKIE_PATH,
        max_age=REFRESH_SECONDS,
    )
    response.headers["Cache-Control"] = "no-store"
    return Tokens(access_token=token)


def new_login(db, user, response, register_account=False):
    jwt_secret()
    refresh = secrets.token_urlsafe(48)
    login = {
        "_id": uid(),
        "user_id": user.id,
        "refresh_hash": digest(refresh),
        "expires": now() + REFRESH_SECONDS,
    }

    def save(tx):
        if register_account:
            db.users.insert_one(
                {
                    "_id": user.id,
                    "email": user.email,
                    "password_hash": user.password_hash,
                    "github_token": None,
                    "created_at": now(),
                },
                session=tx,
            )
            audit(db, user.id, "register", tx=tx)
        elif not db.users.update_one(
            {"_id": user.id, "password_hash": user.password_hash}, {"$inc": {"login_count": 1}}, session=tx
        ).matched_count:
            raise HTTPException(401, "Sign in again.")
        db.login_sessions.insert_one(login.copy(), session=tx)
        audit(db, user.id, "login", tx=tx)

    atomic(db, save)
    return issue(response, record(login), refresh)


@router.post("/register", response_model=Tokens, status_code=201, dependencies=[Depends(auth_limit)])
def register(data: Registration, response: Response, db: Database = Depends(session)):
    user = record(
        {
            "_id": uid(),
            "email": str(data.email).casefold(),
            "password_hash": passwords.hash(data.password.get_secret_value()),
        }
    )
    try:
        return new_login(db, user, response, register_account=True)
    except DuplicateKeyError:
        raise HTTPException(409, "Account could not be registered.")


@router.post("/login", response_model=Tokens, dependencies=[Depends(auth_limit)])
def login(data: Credentials, response: Response, db: Database = Depends(session)):
    user = record(db.users.find_one({"email": str(data.email).casefold()}))
    try:
        passwords.verify(user.password_hash if user else DUMMY_PASSWORD, data.password.get_secret_value())
    except VerificationError:
        raise HTTPException(401, "Invalid email or password.")
    if not user:
        raise HTTPException(401, "Invalid email or password.")
    return new_login(db, user, response)


@router.post("/refresh", response_model=Tokens, dependencies=[Depends(auth_limit)])
def refresh(request: Request, response: Response, db: Database = Depends(session)):
    old = digest(request.cookies.get(COOKIE, ""))
    replacement = secrets.token_urlsafe(48)
    jwt_secret()
    login = record(
        db.login_sessions.find_one_and_update(
            {"refresh_hash": old, "expires": {"$gt": now()}},
            {"$set": {"refresh_hash": digest(replacement), "expires": now() + REFRESH_SECONDS}},
            return_document=ReturnDocument.AFTER,
        )
    )
    if not login:
        raise HTTPException(401, "Session expired.")
    return issue(response, login, replacement)


@router.post("/logout", status_code=204)
def logout(
    request: Request, response: Response, credentials=Depends(bearer), db: Database = Depends(session)
):
    if credentials:
        login = authenticated(credentials, db)
        db.login_sessions.delete_one({"_id": login.id})
        audit(db, login.user_id, "logout")
    db.login_sessions.delete_one({"refresh_hash": digest(request.cookies.get(COOKIE, ""))})
    response.delete_cookie(COOKIE, path=COOKIE_PATH, secure=secure_cookies(), httponly=True, samesite="lax")


@router.get("/me", response_model=Profile)
def profile(user=Depends(current_user)):
    return Profile(id=user.id, email=user.email, github_connected=bool(user.github_token))


def challenge(db, user_id, kind, binding=None):
    secret = secrets.token_urlsafe(40)
    db.auth_challenges.update_one(
        {"user_id": user_id, "kind": kind},
        {
            "$set": {"digest": digest(secret), "binding": binding, "expires": now() + 900},
            "$setOnInsert": {"_id": uid()},
        },
        upsert=True,
    )
    return secret


def take_challenge(db, kind, secret, binding=None, tx=None):
    row = db.auth_challenges.find_one_and_delete(
        {"kind": kind, "digest": digest(secret), "expires": {"$gt": now()}, "binding": binding}, session=tx
    )
    if not row:
        raise HTTPException(400, "Invalid or expired request.")
    return row["user_id"]


def send_reset(email, token):
    message = EmailMessage()
    message["From"] = setting("SMTP_FROM")
    message["To"] = email
    message["Subject"] = "Reset your RepoLens password"
    message.set_content(f"Reset your password within 15 minutes: {origin()}/forgot-password#token={token}")
    try:
        with smtplib.SMTP_SSL(
            setting("SMTP_HOST"),
            int(os.getenv("SMTP_PORT", "465")),
            timeout=10,
            context=ssl.create_default_context(),
        ) as smtp:
            if os.getenv("SMTP_USER"):
                smtp.login(setting("SMTP_USER"), setting("SMTP_PASSWORD"))
            smtp.send_message(message)
    except (OSError, smtplib.SMTPException):
        logging.getLogger(__name__).error("Reset email delivery failed.")


@router.post("/forgot-password", status_code=202, dependencies=[Depends(auth_limit)])
def forgot(data: EmailRequest, tasks: BackgroundTasks, db: Database = Depends(session)):
    setting("SMTP_HOST")
    setting("SMTP_FROM")
    user = record(db.users.find_one({"email": str(data.email).casefold()}))
    if user:
        tasks.add_task(send_reset, user.email, challenge(db, user.id, "reset"))
    return {"message": "If the account exists, a reset link will be sent."}


@router.post("/reset-password", status_code=204, dependencies=[Depends(auth_limit)])
def reset(data: ResetRequest, db: Database = Depends(session)):
    hashed = passwords.hash(data.password.get_secret_value())

    def save(tx):
        user_id = take_challenge(db, "reset", data.token, tx=tx)
        db.users.update_one({"_id": user_id}, {"$set": {"password_hash": hashed}}, session=tx)
        db.login_sessions.delete_many({"user_id": user_id}, session=tx)
        audit(db, user_id, "password_reset", tx=tx)

    atomic(db, save)
