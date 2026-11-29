# -*- coding: utf-8 -*-
"""server/settings.py — typed application settings loaded from env/.env.

Project-level creative settings stay in projects/<id>/studio_config.json.
Secrets and process-level settings live here and never get persisted to JSON.
"""

from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

_WEAK_SESSION_SECRETS = {"", "dev-only-change-me", "change-me-to-a-long-random-string"}


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        # 仓库根的绝对路径：server.app 与 server.worker 在任意工作目录启动
        # 都必须读到同一份 .env，否则两边会拿到不同的 db / API Key。
        env_file=str(Path(__file__).resolve().parent.parent / ".env"),
        env_file_encoding="utf-8",
        env_prefix="STUDIO_",
        extra="ignore",
        case_sensitive=False,
    )

    workspace_root: str | None = None
    database_url: str | None = None

    text_api_base: str = ""
    text_api_key: str = ""
    image_api_base: str = ""
    image_api_key: str = ""

    session_secret: str = "dev-only-change-me"
    cookie_secure: bool = False
    auth_username: str = "studio"
    auth_password_hash: str = ""
    auth_enabled: bool = False
    deployment_mode: Literal["local", "public"] = "local"

    cors_origins: str = ""
    max_upload_mb: int = 200
    allow_external_projects: bool = False
    # API 侧 supervisor 在 Worker 心跳缺失时自动拉起独立 worker 进程；
    # Docker Compose 的 api 服务设为 false（worker 由 compose 服务监督）。
    auto_spawn_worker: bool = True

    price_asset_image_cny: float = 0.15
    price_video_second_cny: float = 0.25
    price_tts_100_chars_cny: float = 0.02
    episode_cost_cap_cny: float = 200.0

    @model_validator(mode="after")
    def _auth_must_be_usable(self) -> "Settings":
        if self.auth_enabled:
            if not self.auth_password_hash:
                raise ValueError("STUDIO_AUTH_ENABLED=true requires STUDIO_AUTH_PASSWORD_HASH")
            if self.session_secret in _WEAK_SESSION_SECRETS:
                raise ValueError("STUDIO_AUTH_ENABLED=true requires a non-placeholder STUDIO_SESSION_SECRET")
        return self

    @property
    def root(self) -> Path:
        raw = self.workspace_root or os.environ.get("STUDIO_WORKSPACE_ROOT")
        if raw:
            return Path(raw).expanduser().resolve()
        return Path(__file__).resolve().parent.parent

    @property
    def db_path(self) -> Path:
        if self.database_url and self.database_url.startswith("sqlite"):
            raw = self.database_url.split("///", 1)[-1]
            path = Path(raw).expanduser()
            if not path.is_absolute():
                path = self.root / path
            return path.resolve()
        return self.root / ".studio" / "studio.db"

    @property
    def cors_origin_list(self) -> list[str]:
        return [item.strip() for item in self.cors_origins.split(",") if item.strip()]


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
