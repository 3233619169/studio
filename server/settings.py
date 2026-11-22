# -*- coding: utf-8 -*-
"""server/settings.py — typed application settings loaded from env/.env.

Project-level creative settings stay in projects/<id>/studio_config.json.
Secrets and process-level settings live here and never get persisted to JSON.
"""

from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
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

    cors_origins: str = ""
    max_upload_mb: int = 200
    allow_external_projects: bool = False

    price_asset_image_cny: float = 0.15
    price_video_second_cny: float = 0.25
    price_tts_100_chars_cny: float = 0.02
    episode_cost_cap_cny: float = 200.0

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
            return Path(raw).expanduser().resolve()
        return self.root / ".studio" / "studio.db"

    @property
    def cors_origin_list(self) -> list[str]:
        return [item.strip() for item in self.cors_origins.split(",") if item.strip()]


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
