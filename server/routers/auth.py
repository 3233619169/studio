# -*- coding: utf-8 -*-
"""server/routers/auth.py — single-user login/logout for the web app."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request, Response
from server.api_contract import contract_router
from pydantic import BaseModel, Field
from slowapi import Limiter
from slowapi.util import get_remote_address

from server.security import (
    SESSION_COOKIE,
    SESSION_MAX_AGE,
    current_user,
    issue_session,
    verify_password,
)
from server.schemas import AuthMeResponse, OkResponse
from server.settings import get_settings

router = contract_router(tags=["Auth"], prefix="/api/auth")
limiter = Limiter(key_func=get_remote_address)


class LoginRequest(BaseModel):
    username: str = Field(..., min_length=1, max_length=80)
    password: str = Field(..., min_length=1, max_length=256)


@router.post("/login", response_model=AuthMeResponse)
@limiter.limit("5/minute")
async def login(request: Request, response: Response, payload: LoginRequest):
    settings = get_settings()
    if not settings.auth_enabled:
        return {"ok": True, "user": settings.auth_username, "auth_enabled": False}

    if payload.username != settings.auth_username or not verify_password(
        payload.password, settings.auth_password_hash
    ):
        raise HTTPException(status_code=401, detail="用户名或密码错误")

    token = issue_session(payload.username)
    response.set_cookie(
        SESSION_COOKIE,
        token,
        max_age=SESSION_MAX_AGE,
        httponly=True,
        samesite="lax",
        secure=settings.cookie_secure,
        path="/",
    )
    return {"ok": True, "user": payload.username, "auth_enabled": True}


@router.post("/logout", response_model=OkResponse)
async def logout(response: Response):
    response.delete_cookie(SESSION_COOKIE, path="/")
    return {"ok": True}


@router.get("/me", response_model=AuthMeResponse)
async def me(request: Request):
    settings = get_settings()
    return {
        "ok": True,
        "user": current_user(request) or (settings.auth_username if not settings.auth_enabled else None),
        "auth_enabled": settings.auth_enabled,
    }
