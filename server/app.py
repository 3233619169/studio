# -*- coding: utf-8 -*-
"""server/app.py — FastAPI application entrypoint and static asset mounting."""

from __future__ import annotations

import asyncio
import contextlib
import os
import re
from typing import Optional

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from slowapi import _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded
from starlette.exceptions import HTTPException as StarletteHTTPException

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
from server.runtime import INSTANCE_ID
from server.security import SESSION_COOKIE, current_user, resolve_under
from server.schemas import HealthResponse
from server.settings import get_settings
from server.state import get_active_project_dir, get_workspace_root
from server.version import __version__
from server import worker_supervisor

from server.api_contract import GENERIC_RESPONSE_ALLOWLIST
from server.core.db import workers_online


class SPAStaticFiles(StaticFiles):
    """StaticFiles with history fallback for TanStack Router deep links."""

    @staticmethod
    def _no_cache(response):
        # html 文档每次导航重新验证，避免改版后浏览器仍端着旧页面；
        # 带 hash 的 js/css 等其它静态资源缓存行为不变。
        response.headers["Cache-Control"] = "no-cache"
        return response

    @staticmethod
    def _is_html_document(path: str) -> bool:
        # 空路径与目录路径在 html=True 下解析为 index.html；显式 .html 请求同理。
        if path == "" or path.endswith("/"):
            return True
        return path.rsplit("/", 1)[-1].lower().endswith(".html")

    async def get_response(self, path: str, scope):
        # 未命中的 /api/* 必须 404，不能落到 SPA 的 index.html：
        # 前端会把 HTML 200 当成“接口存在但形状不对”，旧路由是否已删也无从验证。
        # Windows 下 StaticFiles 传进来的 path 用反斜杠（api\episode-plan），先归一再判。
        if path.replace("\\", "/").lstrip("/").startswith("api/"):
            return JSONResponse({"detail": "Not Found"}, status_code=404)
        try:
            response = await super().get_response(path, scope)
        except StarletteHTTPException as exc:
            if exc.status_code == 404 and "." not in path.rsplit("/", 1)[-1]:
                return self._no_cache(await super().get_response("index.html", scope))
            raise
        if response.status_code == 404 and "." not in path.rsplit("/", 1)[-1]:
            return self._no_cache(await super().get_response("index.html", scope))
        if self._is_html_document(path):
            self._no_cache(response)
        return response


def _is_public(path: str) -> bool:
    if path in {
        "/",
        "/favicon.ico",
        "/api/auth/login",
        "/api/auth/logout",
        "/api/auth/me",
        "/api/system/health",
        "/api/health",
    }:
        return True
    if path.startswith("/assets/") and not path.startswith("/assets/objects/"):
        return True
    return False


@contextlib.asynccontextmanager
async def _lifespan(_: FastAPI):
    """API 只负责「保证监督器存在」，不再自己扮演监督器。

    监督器是独立进程（server.supervisor），比 API 活得久；API 被 uvicorn
    ``--reload`` 重启时 worker 依旧被看护，重启也只补位、不重置状态机。
    """
    stop = asyncio.Event()
    worker_supervisor.ensure_supervisor_process()
    guard_task = asyncio.create_task(worker_supervisor.run_lifespan_guard(stop))
    try:
        yield
    finally:
        stop.set()
        with contextlib.suppress(asyncio.TimeoutError, asyncio.CancelledError):
            await asyncio.wait_for(guard_task, timeout=2.0)


def create_app() -> FastAPI:
    settings = get_settings()
    if settings.deployment_mode == "public" and not settings.auth_enabled:
        raise RuntimeError(
            "STUDIO_DEPLOYMENT_MODE=public requires STUDIO_AUTH_ENABLED=true; "
            "refusing to expose file and paid APIs without authentication"
        )
    app = FastAPI(
        title="Novel Short Drama Studio",
        description="单用户单场景短剧工坊 Web 应用",
        version=__version__,
        swagger_ui_oauth2_redirect_url=None,
        lifespan=_lifespan,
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
        # Last-Event-ID：SSE 断线重连续传游标；Cache-Control：部分浏览器在
        # 跨域预检里带上它。缺了这两个头，带 Last-Event-ID 的重连请求会被预检拦下。
        allow_headers=[
            "Content-Type",
            "Authorization",
            "X-Requested-With",
            "Last-Event-ID",
            "Cache-Control",
        ],
    )
    # JSON 目录/摘要都在 100KB 以上，压缩是读路径的默认能力；SSE 由中间件跳过。
    app.add_middleware(GZipMiddleware, minimum_size=1024, compresslevel=5)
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
            if request.url.path.startswith(("/api/", "/deliver/", "/assets/objects/")):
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
    @app.get("/api/health", response_model=HealthResponse, include_in_schema=False)
    async def health():
        online = workers_online()
        worker = worker_supervisor.effective_worker_state(online)
        return {
            "ok": True,
            "auth_enabled": settings.auth_enabled,
            "instance_id": INSTANCE_ID,
            "restarting": system.restart_pending(),
            "worker_online": bool(online),
            "worker_count": len(online),
            "worker_ids": [worker["worker_id"] for worker in online],
            "worker_state": worker["state"],
            "worker_since": worker["since"],
            "worker_restarts": worker["restart_count"],
            "worker_managed": worker["managed"],
        }

    _OBJECT_FILENAME_RE = re.compile(r"^[0-9a-f]{64}\.(png|jpg|jpeg|webp|bmp|tiff|gif)$")


    @app.get("/assets/objects/{filename}", response_class=FileResponse)
    async def serve_object_asset(
        filename: str,
        project: Optional[str] = Query(None),
        drama: Optional[str] = Query(None),
    ):
        if not _OBJECT_FILENAME_RE.fullmatch(filename):
            raise HTTPException(status_code=404, detail="对象文件不存在")
        project_dir = get_active_project_dir(project or drama)
        file_path = resolve_under(project_dir, "assets", "objects", filename)
        if not file_path.is_file():
            raise HTTPException(status_code=404, detail="对象文件不存在")
        return FileResponse(str(file_path))

    @app.get("/deliver/{file_path:path}", response_class=FileResponse)
    async def serve_deliver_asset(file_path: str):
        project_dir = get_active_project_dir()
        real_path = resolve_under(project_dir, "deliver", file_path)
        if not real_path.is_file():
            raise HTTPException(status_code=404, detail="交付文件不存在")
        return FileResponse(str(real_path))

    # Code root, not the data workspace: STUDIO_WORKSPACE_ROOT may point at a
    # mounted project volume that has no frontend/dist.
    repo_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    dist_dir = os.path.join(repo_root, "frontend", "dist")
    if os.path.isdir(dist_dir) and os.path.isfile(os.path.join(dist_dir, "index.html")):
        app.mount("/", SPAStaticFiles(directory=dist_dir, html=True), name="frontend")

    openapi = app.openapi()
    generic_paths = set()
    http_methods = {"get", "post", "put", "patch", "delete", "head", "options", "trace"}
    for path, path_item in openapi.get("paths", {}).items():
        for method, operation in path_item.items():
            if method not in http_methods:
                continue
            responses = operation.get("responses", {})
            for status in ("200", "201", "202", "204"):
                response = responses.get(status)
                if not response:
                    continue
                schema = response.get("content", {}).get("application/json", {}).get("schema", {})
                if schema.get("additionalProperties") is True:
                    generic_paths.add(path)
                break
    stale_allowlist = GENERIC_RESPONSE_ALLOWLIST - generic_paths
    if stale_allowlist:
        raise RuntimeError(
            "generic response allowlist contains stale paths: %s"
            % ", ".join(sorted(stale_allowlist))
        )

    return app


app = create_app()
