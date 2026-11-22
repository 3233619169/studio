# -*- coding: utf-8 -*-
"""server/app.py — FastAPI application entrypoint and static asset mounting."""

from __future__ import annotations

import os

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from slowapi import _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded

from server.routers import (
    assets,
    auth,
    dramas,
    export,
    novel,
    prompts,
    script,
    storyboard,
    system,
    tasks,
    video,
)
from server.security import SESSION_COOKIE, current_user, resolve_under
from server.schemas import HealthResponse
from server.settings import get_settings
from server.state import get_active_project_dir, get_workspace_root


def _is_public(path: str) -> bool:
    if path in {
        "/",
        "/favicon.ico",
        "/api/auth/login",
        "/api/auth/logout",
        "/api/auth/me",
        "/api/system/health",
    }:
        return True
    if path.startswith("/assets/") and not path.startswith("/assets/ref/"):
        return True
    return False


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(
        title="Novel Short Drama Studio",
        description="单用户单场景短剧工坊 Web 应用",
        version="2.1.0",
        swagger_ui_oauth2_redirect_url=None,
    )

    origins = settings.cors_origin_list or [
        "http://127.0.0.1:5173",
        "http://localhost:5173",
        "http://127.0.0.1:8088",
        "http://localhost:8088",
    ]
    app.add_middleware(
        CORSMiddleware,
        allow_origins=origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Content-Type", "Authorization", "X-Requested-With"],
    )
    app.state.limiter = auth.limiter
    app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)

    @app.middleware("http")
    async def enforce_upload_limit(request: Request, call_next):
        if request.method in {"POST", "PUT", "PATCH"} and request.url.path.startswith("/api/"):
            declared = request.headers.get("content-length")
            if declared and declared.isdigit():
                if int(declared) > settings.max_upload_mb * 1024 * 1024:
                    return JSONResponse(
                        {"detail": f"请求体超过 {settings.max_upload_mb} MB 上限"},
                        status_code=413,
                    )
        return await call_next(request)

    if settings.auth_enabled:
        @app.middleware("http")
        async def require_session(request: Request, call_next):
            if _is_public(request.url.path):
                return await call_next(request)
            if request.url.path.startswith(("/api/", "/deliver/", "/assets/ref/")):
                if not current_user(request):
                    return JSONResponse({"detail": "未登录"}, status_code=401)
            return await call_next(request)

    app.include_router(auth.router)
    app.include_router(dramas.router)
    app.include_router(novel.router)
    app.include_router(script.router)
    app.include_router(assets.router)
    app.include_router(storyboard.router)
    app.include_router(video.router)
    app.include_router(export.router)
    app.include_router(system.router)
    app.include_router(tasks.router)
    app.include_router(prompts.router)

    @app.get("/api/system/health", response_model=HealthResponse)
    async def health():
        return {"ok": True, "auth_enabled": settings.auth_enabled}

    @app.get("/assets/ref/{filename}", response_class=FileResponse)
    async def serve_ref_asset(filename: str):
        project_dir = get_active_project_dir()
        file_path = resolve_under(project_dir, "assets", "ref", filename)
        if not file_path.is_file():
            raise HTTPException(status_code=404, detail="参考图不存在")
        return FileResponse(str(file_path))

    @app.get("/deliver/{file_path:path}", response_class=FileResponse)
    async def serve_deliver_asset(file_path: str):
        project_dir = get_active_project_dir()
        real_path = resolve_under(project_dir, "deliver", file_path)
        if not real_path.is_file():
            raise HTTPException(status_code=404, detail="交付文件不存在")
        return FileResponse(str(real_path))

    ws = get_workspace_root()
    dist_dir = os.path.join(ws, "frontend", "dist")
    if os.path.isdir(dist_dir) and os.path.isfile(os.path.join(dist_dir, "index.html")):
        app.mount("/", StaticFiles(directory=dist_dir, html=True), name="frontend")

    return app


app = create_app()
