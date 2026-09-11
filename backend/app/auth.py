"""Local accounts and revocable cookie sessions. No external auth service required."""

import hashlib
import hmac
import re
import secrets
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path
from threading import BoundedSemaphore

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field, field_validator
import psycopg

from .database import PostgresConnection, connect_postgres

SESSION_SECONDS = 7 * 24 * 60 * 60
RATE_WINDOW = 15 * 60
# OWASP scrypt CPU/memory tradeoff: 32 MiB, r=8, p=3. Bound concurrent hashing.
HASH_SLOTS = BoundedSemaphore(2)


def hash_password(password: str, salt: bytes | None = None) -> str:
    salt = salt if salt is not None else secrets.token_bytes(16)
    with HASH_SLOTS:
        digest = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=32768, r=8, p=3,
                                maxmem=64 * 1024 * 1024, dklen=32)
    return f"scrypt$32768$8$3${salt.hex()}${digest.hex()}"


def verify_password(password: str, encoded: str) -> bool:
    try:
        scheme, n, r, p, salt, digest = encoded.split("$")
        if (scheme, n, r, p) != ("scrypt", "32768", "8", "3"):
            return False
        actual = hash_password(password, bytes.fromhex(salt)).rsplit("$", 1)[1]
        return hmac.compare_digest(actual, digest)
    except (ValueError, TypeError):
        return False


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


class Credentials(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)
    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=1, max_length=128, repr=False)

    @field_validator("email")
    @classmethod
    def normalize_email(cls, value):
        value = value.strip().lower()
        # Support ordinary email addresses; sending/verification needs a mail service.
        if not re.fullmatch(r"[a-z0-9.!#$%&'*+/=?^_`{|}~-]+@[a-z0-9](?:[a-z0-9-]*[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]*[a-z0-9])?)+", value):
            raise ValueError("Enter a valid email address.")
        local = value.split("@", 1)[0]
        if len(local) > 64 or local.startswith(".") or local.endswith(".") or ".." in local:
            raise ValueError("Enter a valid email address.")
        return value


class SignUp(Credentials):
    name: str = Field(min_length=1, max_length=60)
    password: str = Field(min_length=12, max_length=128, repr=False)

    @field_validator("name", "password")
    @classmethod
    def non_blank(cls, value, info):
        if not value.strip():
            raise ValueError(f"Enter a {info.field_name}.")
        return value.strip() if info.field_name == "name" else value


class AuthStore:
    def __init__(self, path: Path, database_url: str = ""):
        self.path = Path(path)
        self.database_url = database_url
        self.dummy_hash = ""

    @contextmanager
    def connect(self):
        if self.database_url:
            with connect_postgres(self.database_url) as connection:
                yield PostgresConnection(connection)
            return
        connection = sqlite3.connect(self.path, timeout=10)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        try:
            with connection:
                yield connection
        finally:
            connection.close()

    def initialize(self):
        if not self.database_url:
            self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            # Set restrictive permissions before SQLite writes account data.
            self.path.touch(mode=0o600, exist_ok=True)
            self.path.chmod(0o600)
        with self.connect() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS users (
                    id TEXT PRIMARY KEY, email TEXT NOT NULL UNIQUE,
                    name TEXT NOT NULL, password_hash TEXT NOT NULL, created_at BIGINT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS sessions (
                    token_hash TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    expires_at BIGINT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS sessions_expiry ON sessions(expires_at);
                CREATE TABLE IF NOT EXISTS auth_attempts (
                    bucket TEXT PRIMARY KEY, attempts INTEGER NOT NULL, expires_at BIGINT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS chat_limits (
                    bucket TEXT PRIMARY KEY, attempts INTEGER NOT NULL, expires_at BIGINT NOT NULL
                );
            """)
        # Unknown users still perform the same expensive password check.
        self.dummy_hash = hash_password(secrets.token_urlsafe(32))

    def lock_limits(self, db):
        if self.database_url:
            # Transaction-scoped lock works across app instances and pooled connections.
            db.execute("SELECT pg_advisory_xact_lock(20260911)")
        else:
            db.execute("BEGIN IMMEDIATE")

    def throttle(self, address: str, email: str):
        now = int(time.time())
        with self.connect() as db:
            self.lock_limits(db)
            db.execute("DELETE FROM auth_attempts WHERE expires_at <= ?", (now,))
            buckets = [("ip:" + token_hash(address), 30), ("email:" + token_hash(email), 10)]
            for bucket, limit in buckets:
                row = db.execute("SELECT attempts, expires_at FROM auth_attempts WHERE bucket = ?", (bucket,)).fetchone()
                if row and row["attempts"] >= limit:
                    raise HTTPException(429, "Too many sign-in attempts. Please try again in 15 minutes.",
                                        headers={"Retry-After": str(max(1, row["expires_at"] - now))})
            for bucket, _ in buckets:
                db.execute("""INSERT INTO auth_attempts VALUES (?, 1, ?)
                    ON CONFLICT(bucket) DO UPDATE SET attempts = auth_attempts.attempts + 1""", (bucket, now + RATE_WINDOW))

    def reserve_chat(self, user_id: str, daily_limit: int, global_limit: int):
        now = int(time.time())
        day_end = (now // 86400 + 1) * 86400
        buckets = [("minute:" + user_id, 5, now + 60),
                   ("day:" + user_id, daily_limit, day_end),
                   ("global-day", global_limit, day_end)]
        with self.connect() as db:
            self.lock_limits(db)
            db.execute("DELETE FROM chat_limits WHERE expires_at <= ?", (now,))
            for bucket, limit, expires_at in buckets:
                row = db.execute("SELECT attempts, expires_at FROM chat_limits WHERE bucket = ?", (bucket,)).fetchone()
                if row and row["attempts"] >= limit:
                    message = ("Please wait a minute before sending more messages." if bucket.startswith("minute:")
                               else "The daily chat limit has been reached. Please try again tomorrow (UTC).")
                    raise HTTPException(429, message, headers={"Retry-After": str(max(1, row["expires_at"] - now))})
            for bucket, _, expires_at in buckets:
                db.execute("""INSERT INTO chat_limits VALUES (?, 1, ?)
                    ON CONFLICT(bucket) DO UPDATE SET attempts = chat_limits.attempts + 1""", (bucket, expires_at))

    def new_session(self, user_id: str, previous_token: str | None = None) -> str:
        token = secrets.token_urlsafe(32)
        now = int(time.time())
        with self.connect() as db:
            db.execute("DELETE FROM sessions WHERE expires_at <= ?", (now,))
            if previous_token:
                db.execute("DELETE FROM sessions WHERE token_hash = ?", (token_hash(previous_token),))
            db.execute("INSERT INTO sessions VALUES (?, ?, ?)", (token_hash(token), user_id, now + SESSION_SECONDS))
        return token

    def user_for_token(self, token: str | None):
        if not token or len(token) > 100:
            return None
        with self.connect() as db:
            row = db.execute("""SELECT users.id, users.email, users.name FROM sessions
                JOIN users ON users.id = sessions.user_id
                WHERE token_hash = ? AND expires_at > ?""", (token_hash(token), int(time.time()))).fetchone()
        return dict(row) if row else None

    def revoke(self, token: str | None):
        if token:
            with self.connect() as db:
                db.execute("DELETE FROM sessions WHERE token_hash = ?", (token_hash(token),))


def same_origin(request: Request):
    """Require a non-simple header; do not enable permissive CORS on these routes."""
    origin = request.headers.get("origin")
    if (request.headers.get("x-andyai-request") != "1"
            or request.headers.get("sec-fetch-site") == "cross-site"
            or (origin is not None and origin != (request.app.state.public_origin or str(request.base_url).rstrip("/")))):
        raise HTTPException(403, "Refresh AndyAI and try again from this site.")


def current_user(request: Request):
    user = request.app.state.auth.user_for_token(request.cookies.get(request.app.state.session_cookie))
    if not user:
        raise HTTPException(401, "Please log in to continue.")
    # A cookie can change in a second tab. Never send the old account's chat as the new account.
    expected = request.headers.get("x-andyai-user")
    if expected is not None and expected != user["id"]:
        raise HTTPException(409, "Your account changed in another tab. Please log in again.")
    return user


router = APIRouter(prefix="/api/auth", tags=["Accounts"])


def signed_in(request: Request, response: Response, user: dict):
    cookie = request.app.state.session_cookie
    token = request.app.state.auth.new_session(user["id"], request.cookies.get(cookie))
    response.set_cookie(cookie, token, max_age=SESSION_SECONDS, httponly=True,
                        secure=request.app.state.secure_cookies, samesite="lax", path="/")
    return {"user": user}


@router.post("/signup", status_code=201, dependencies=[Depends(same_origin)])
def signup(data: SignUp, request: Request, response: Response):
    store = request.app.state.auth
    store.throttle(request.client.host if request.client else "unknown", data.email)
    password_hash = hash_password(data.password)
    user = {"id": secrets.token_hex(16), "email": data.email, "name": data.name}
    try:
        with store.connect() as db:
            db.execute("INSERT INTO users VALUES (?, ?, ?, ?, ?)",
                       (user["id"], user["email"], user["name"], password_hash, int(time.time())))
    except (sqlite3.IntegrityError, psycopg.errors.UniqueViolation):
        raise HTTPException(409, "An account with that email already exists. Please log in.") from None
    return signed_in(request, response, user)


@router.post("/login", dependencies=[Depends(same_origin)])
def login(data: Credentials, request: Request, response: Response):
    store = request.app.state.auth
    store.throttle(request.client.host if request.client else "unknown", data.email)
    with store.connect() as db:
        row = db.execute("SELECT * FROM users WHERE email = ?", (data.email,)).fetchone()
    valid = verify_password(data.password, row["password_hash"] if row else store.dummy_hash)
    if not row or not valid:
        raise HTTPException(401, "Email or password is incorrect.")
    return signed_in(request, response, {key: row[key] for key in ("id", "email", "name")})


@router.get("/me")
def me(user=Depends(current_user)):
    return {"user": user}


@router.post("/logout", status_code=204, dependencies=[Depends(same_origin)])
def logout(request: Request, response: Response):
    cookie = request.app.state.session_cookie
    request.app.state.auth.revoke(request.cookies.get(cookie))
    response.delete_cookie(cookie, path="/", httponly=True,
                           secure=request.app.state.secure_cookies, samesite="lax")
