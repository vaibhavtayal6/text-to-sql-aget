"""Checkpoint 12 - user accounts: sign-up, login, sessions.

Why build it instead of using a service?  For a portfolio project the whole flow
fits in ~150 lines with the standard library, and every security decision is
visible and testable:

  * Passwords: hashlib.scrypt (memory-hard: GPUs can't brute-force it cheaply), a
    random 16-byte salt per user, compared in constant time (hmac.compare_digest).
    The password itself is never stored or logged.
  * Sessions: a random 32-byte token in an httpOnly cookie (JavaScript can't read it,
    so an XSS bug can't steal it). The DB stores only sha256(token): a leaked
    history.db doesn't let anyone log in. Logout deletes the row = instant revocation
    (a JWT can't be revoked before it expires).
  * Login errors never say WHICH part was wrong ("email or password is incorrect"),
    so the login form can't be used to discover who has an account.
  * Brute force: failed logins per email are throttled in memory.

The user id becomes the `owner` of datasets and chats in history.py, which already
filters every query by owner: users can never see each other's data.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import re
import secrets
import sqlite3
import time
import uuid
from collections import defaultdict, deque
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

from config import settings

_SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id            TEXT PRIMARY KEY,
    email         TEXT NOT NULL UNIQUE,      -- stored lower-case
    name          TEXT NOT NULL,
    password_hash TEXT NOT NULL,             -- scrypt$n$r$p$salt$hash
    created_at    REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS sessions (
    token_hash TEXT PRIMARY KEY,             -- sha256 of the cookie value, never the value itself
    user_id    TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    created_at REAL NOT NULL,
    expires_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_sessions_user ON sessions(user_id);
"""

_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
MIN_PASSWORD = 8
_SCRYPT = {"n": 2 ** 14, "r": 8, "p": 1}
MAX_FAILED_LOGINS = 8          # per email, per window
FAILED_WINDOW_S = 15 * 60


class AuthError(ValueError):
    """User-facing message: bad input, wrong credentials, or throttled."""


@dataclass(frozen=True)
class User:
    id: str
    email: str
    name: str


# --- passwords ---------------------------------------------------------------

def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, dklen=32, **_SCRYPT)
    b64 = lambda b: base64.b64encode(b).decode()  # noqa: E731
    return f"scrypt${_SCRYPT['n']}${_SCRYPT['r']}${_SCRYPT['p']}${b64(salt)}${b64(digest)}"


def verify_password(password: str, stored: str) -> bool:
    try:
        _, n, r, p, salt, digest = stored.split("$")
        expected = base64.b64decode(digest)
        actual = hashlib.scrypt(password.encode(), salt=base64.b64decode(salt), dklen=len(expected),
                                n=int(n), r=int(r), p=int(p))
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(actual, expected)


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


# --- store -------------------------------------------------------------------

class Auth:
    def __init__(self, path: Path = settings.data_dir / "history.db",
                 session_days: float = settings.session_days):
        self.path, self.session_s = Path(path), session_days * 86400
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._failed: dict[str, deque[float]] = defaultdict(deque)
        # The dummy hash makes a login for an UNKNOWN email cost the same time as a real
        # one, so response timing doesn't reveal which emails have accounts.
        self._dummy_hash = hash_password(secrets.token_hex(8))
        with closing(self._conn()) as conn:
            conn.executescript(_SCHEMA)

    def _conn(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path)
        conn.execute("PRAGMA foreign_keys = ON")
        return conn

    def register(self, email: str, password: str, name: str = "") -> User:
        email = email.strip().lower()
        if not _EMAIL.match(email) or len(email) > 254:
            raise AuthError("Enter a valid email address.")
        if len(password) < MIN_PASSWORD:
            raise AuthError(f"Password must be at least {MIN_PASSWORD} characters.")
        if len(password) > 256:
            raise AuthError("Password is too long.")
        name = " ".join(name.split())[:60] or email.split("@")[0]
        user = User(uuid.uuid4().hex, email, name)
        try:
            with closing(self._conn()) as conn, conn:
                conn.execute("INSERT INTO users VALUES (?,?,?,?,?)",
                             (user.id, email, name, hash_password(password), time.time()))
        except sqlite3.IntegrityError:
            raise AuthError("An account with this email already exists. Log in instead.") from None
        return user

    def login(self, email: str, password: str) -> User:
        email = email.strip().lower()
        self._throttle(email)
        with closing(self._conn()) as conn:
            row = conn.execute("SELECT id, email, name, password_hash FROM users WHERE email = ?",
                               (email,)).fetchone()
        if not verify_password(password, row[3] if row else self._dummy_hash) or row is None:
            self._failed[email].append(time.monotonic())
            raise AuthError("Email or password is incorrect.")
        self._failed.pop(email, None)
        return User(row[0], row[1], row[2])

    def _throttle(self, email: str) -> None:
        attempts, now = self._failed[email], time.monotonic()
        while attempts and now - attempts[0] > FAILED_WINDOW_S:
            attempts.popleft()
        if len(attempts) >= MAX_FAILED_LOGINS:
            raise AuthError("Too many failed attempts. Try again in a few minutes.")

    # --- sessions ---------------------------------------------------------------

    def create_session(self, user: User) -> str:
        token = secrets.token_urlsafe(32)
        now = time.time()
        with closing(self._conn()) as conn, conn:
            conn.execute("DELETE FROM sessions WHERE expires_at < ?", (now,))  # housekeeping
            conn.execute("INSERT INTO sessions VALUES (?,?,?,?)", (_token_hash(token), user.id, now, now + self.session_s))
        return token

    def user_for(self, token: str | None) -> User | None:
        if not token:
            return None
        with closing(self._conn()) as conn:
            row = conn.execute("SELECT u.id, u.email, u.name FROM sessions s JOIN users u ON u.id = s.user_id "
                               "WHERE s.token_hash = ? AND s.expires_at > ?", (_token_hash(token), time.time())).fetchone()
        return User(*row) if row else None

    def logout(self, token: str | None) -> None:
        if token:
            with closing(self._conn()) as conn, conn:
                conn.execute("DELETE FROM sessions WHERE token_hash = ?", (_token_hash(token),))
