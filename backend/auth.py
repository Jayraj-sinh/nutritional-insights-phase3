"""
User authentication helpers.

- Passwords are hashed with bcrypt (salted, cost factor 12). The plain password
  is never stored or logged; only the hash goes to the database.
- After a successful login the API issues a signed JWT (HS256). The signing key
  comes from the JWT_SECRET app setting, never from the code.
- GitHub OAuth uses the authorization-code flow with a signed, time-limited
  `state` value to block cross-site request forgery.
"""
import base64
import hashlib
import hmac
import os
import re
import secrets
import time

import bcrypt
import jwt

TOKEN_HOURS = 8
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


class AuthError(Exception):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


def _secret() -> str:
    secret = os.environ.get("JWT_SECRET", "")
    if len(secret) < 32:
        raise RuntimeError("JWT_SECRET app setting is missing or too short")
    return secret


# ---------- passwords ----------
def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt(rounds=12)).decode("utf-8")


def verify_password(password: str, password_hash: str) -> bool:
    try:
        return bcrypt.checkpw(password.encode("utf-8"), password_hash.encode("utf-8"))
    except ValueError:
        return False


# ---------- validation ----------
def normalise_email(email: str) -> str:
    email = (email or "").strip().lower()
    if not EMAIL_RE.match(email) or len(email) > 254:
        raise AuthError("Please enter a valid email address.")
    return email


def validate_registration(name: str, email: str, password: str) -> tuple[str, str]:
    name = (name or "").strip()
    if not 1 <= len(name) <= 60:
        raise AuthError("Please enter your name (up to 60 characters).")
    email = normalise_email(email)
    if len(password or "") < 8 or not re.search(r"[A-Za-z]", password) or not re.search(r"\d", password):
        raise AuthError("Password must be at least 8 characters and include a letter and a number.")
    if len(password) > 72:  # bcrypt only uses the first 72 bytes
        raise AuthError("Password must be 72 characters or fewer.")
    return name, email


# ---------- tokens ----------
def issue_token(user: dict) -> str:
    now = int(time.time())
    claims = {
        "sub": user["id"],
        "name": user.get("name") or user.get("login") or "User",
        "email": user.get("email"),
        "provider": user.get("provider"),
        "iat": now,
        "exp": now + TOKEN_HOURS * 3600,
    }
    return jwt.encode(claims, _secret(), algorithm="HS256")


def read_token(auth_header: str | None) -> dict:
    if not auth_header or not auth_header.lower().startswith("bearer "):
        raise AuthError("Please log in.", 401)
    try:
        return jwt.decode(auth_header.split(" ", 1)[1], _secret(), algorithms=["HS256"])
    except jwt.ExpiredSignatureError:
        raise AuthError("Your session has expired. Please log in again.", 401)
    except jwt.InvalidTokenError:
        raise AuthError("Please log in.", 401)


# ---------- OAuth state (CSRF protection) ----------
def make_state() -> str:
    payload = f"{int(time.time())}.{secrets.token_urlsafe(16)}"
    sig = hmac.new(_secret().encode(), payload.encode(), hashlib.sha256).digest()
    return base64.urlsafe_b64encode(payload.encode()).decode().rstrip("=") + "." + \
        base64.urlsafe_b64encode(sig).decode().rstrip("=")


def check_state(state: str, max_age: int = 600) -> bool:
    try:
        p64, s64 = state.split(".")
        payload = base64.urlsafe_b64decode(p64 + "=" * (-len(p64) % 4)).decode()
        sig = base64.urlsafe_b64decode(s64 + "=" * (-len(s64) % 4))
        expected = hmac.new(_secret().encode(), payload.encode(), hashlib.sha256).digest()
        issued = int(payload.split(".")[0])
        return hmac.compare_digest(sig, expected) and 0 <= time.time() - issued <= max_age
    except (ValueError, TypeError):
        return False


def public_user(user: dict) -> dict:
    """The fields that are safe to send to the browser (never the hash)."""
    return {k: user.get(k) for k in ("id", "name", "email", "provider", "login", "avatar_url", "created_at")}
