# -*- coding: utf-8 -*-
"""server/security.py — path containment, password hashing, and signed sessions."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError
from fastapi import HTTPException, Request
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer

from server.settings import get_settings

SESSION_COOKIE = "studio_session"
SESSION_MAX_AGE = 60 * 60 * 24 * 14

_hasher = PasswordHasher()


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password: str, encoded: str) -> bool:
    if not encoded:
        return False
    try:
        return _hasher.verify(encoded, password)
    except VerifyMismatchError:
        return False
    except Exception:
        return False


def _serializer() -> URLSafeTimedSerializer:
    return URLSafeTimedSerializer(get_settings().session_secret, salt="studio-session")


def issue_session(username: str) -> str:
    return _serializer().dumps({"u": username})


def read_session(token: str | None) -> dict[str, Any] | None:
    if not token:
        return None
    try:
        data = _serializer().loads(token, max_age=SESSION_MAX_AGE)
        return data if isinstance(data, dict) else None
    except (BadSignature, SignatureExpired):
        return None


def current_user(request: Request) -> str | None:
    payload = read_session(request.cookies.get(SESSION_COOKIE))
    return str(payload.get("u")) if payload and payload.get("u") else None


def require_user(request: Request) -> str:
    settings = get_settings()
    if not settings.auth_enabled:
        return settings.auth_username
    user = current_user(request)
    if not user:
        raise HTTPException(status_code=401, detail="未登录")
    return user


def resolve_under(root: str | os.PathLike[str], *parts: str) -> Path:
    """Resolve a user-supplied relative path and reject escapes/symlinks.

    Absolute paths are rejected outright: callers must pass a path relative to
    the allowed root. The resolved path must remain inside the resolved root.
    """
    base = Path(root).expanduser().resolve()
    candidate = Path(*parts)
    if candidate.is_absolute():
        raise HTTPException(status_code=403, detail="禁止绝对路径")
    resolved = (base / candidate).resolve()
    try:
        resolved.relative_to(base)
    except ValueError as exc:
        raise HTTPException(status_code=403, detail="路径越界") from exc
    return resolved


def is_under(root: str | os.PathLike[str], path: str | os.PathLike[str]) -> bool:
    base = Path(root).expanduser().resolve()
    try:
        Path(path).expanduser().resolve().relative_to(base)
        return True
    except ValueError:
        return False
