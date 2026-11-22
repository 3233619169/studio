# -*- coding: utf-8 -*-
"""server/app.py — FastAPI 应用入口与静态资产挂载。"""

from __future__ import annotations

import os
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from server.routers import (
    assets,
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
from server.state import get_active_project_dir, get_workspace_root


def create_app() -> FastAPI:
    app = FastAPI(
        title="Novel Short Drama Studio",
        description="单用户单场景短剧工坊（Minimax H3 & Seedance 2.0 双轨视听引擎）",
        version="2.0.0",
        swagger_ui_oauth2_redirect_url=None,
    )

    # 跨域配置
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    # 注册模块化路由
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

    # 动态剧目参考图挂载: /assets/ref/{filename}
    @app.get("/assets/ref/{filename}")
    async def serve_ref_asset(filename: str):
        project_dir = get_active_project_dir()
        file_path = os.path.join(project_dir, "assets", "ref", filename)
        if not os.path.isfile(file_path):
            raise HTTPException(status_code=404, detail="参考图不存在")
        return FileResponse(file_path)

    # 动态剧目成片与交付产物挂载: /deliver/{file_path:path}
    @app.get("/deliver/{file_path:path}")
    async def serve_deliver_asset(file_path: str):
        project_dir = get_active_project_dir()
        real_path = os.path.join(project_dir, "deliver", file_path)
        if not os.path.isfile(real_path):
            raise HTTPException(status_code=404, detail="交付文件不存在")
        return FileResponse(real_path)

    # 前端产物挂载
    ws = get_workspace_root()
    dist_dir = os.path.join(ws, "frontend", "dist")
    if os.path.isdir(dist_dir) and os.path.isfile(os.path.join(dist_dir, "index.html")):
        app.mount("/", StaticFiles(directory=dist_dir, html=True), name="frontend")

    return app


app = create_app()
