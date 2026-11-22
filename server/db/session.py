# -*- coding: utf-8 -*-
"""Database engines and sessions.

Two engines point at the same SQLite file:

* the synchronous engine is used by the legacy in-process task manager and by
  Alembic; it keeps the public repository API stable for existing callers.
* the async engine is used by new FastAPI endpoints.  SQLite serialises writes
  anyway, so a single-file WAL database is the correct deployment model here.
"""

from __future__ import annotations

import os
import threading
from pathlib import Path
from typing import Dict, Tuple

from sqlalchemy import URL, create_engine, event
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import Session, sessionmaker

from server.db.models import Base

_ENGINE_LOCK = threading.Lock()
_SYNC_ENGINES: Dict[str, Tuple[object, sessionmaker[Session]]] = {}
_ASYNC_ENGINES: Dict[str, Tuple[AsyncEngine, async_sessionmaker[AsyncSession]]] = {}


def _normalise(path: str | os.PathLike[str]) -> str:
    return str(Path(path).expanduser().resolve())


def sqlite_url(path: str, *, async_driver: bool = False) -> URL:
    """Build a SQLAlchemy URL without manual Windows path quoting."""
    return URL.create(
        drivername="sqlite+aiosqlite" if async_driver else "sqlite+pysqlite",
        database=_normalise(path),
    )


def _apply_sqlite_pragmas(dbapi_connection, _connection_record) -> None:
    cursor = dbapi_connection.cursor()
    try:
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute("PRAGMA busy_timeout=5000")
        cursor.execute("PRAGMA synchronous=NORMAL")
        cursor.execute("PRAGMA foreign_keys=ON")
    finally:
        cursor.close()


def get_sync_engine(path: str):
    key = _normalise(path)
    with _ENGINE_LOCK:
        entry = _SYNC_ENGINES.get(key)
        if entry:
            return entry[0]
        Path(key).parent.mkdir(parents=True, exist_ok=True)
        engine = create_engine(
            sqlite_url(key),
            future=True,
            pool_pre_ping=True,
            connect_args={"timeout": 10.0},
        )
        event.listen(engine, "connect", _apply_sqlite_pragmas)
        _SYNC_ENGINES[key] = (engine, sessionmaker(bind=engine, expire_on_commit=False))
        return engine


def get_session_factory(path: str) -> sessionmaker[Session]:
    get_sync_engine(path)
    return _SYNC_ENGINES[_normalise(path)][1]


def get_async_engine(path: str) -> AsyncEngine:
    key = _normalise(path)
    with _ENGINE_LOCK:
        entry = _ASYNC_ENGINES.get(key)
        if entry:
            return entry[0]
        Path(key).parent.mkdir(parents=True, exist_ok=True)
        engine = create_async_engine(
            sqlite_url(key, async_driver=True),
            future=True,
            pool_pre_ping=True,
            connect_args={"timeout": 10.0},
        )
        event.listen(engine.sync_engine, "connect", _apply_sqlite_pragmas)
        _ASYNC_ENGINES[key] = (
            engine,
            async_sessionmaker(bind=engine, expire_on_commit=False),
        )
        return engine


def get_async_session_factory(path: str) -> async_sessionmaker[AsyncSession]:
    get_async_engine(path)
    return _ASYNC_ENGINES[_normalise(path)][1]


def create_all(path: str) -> None:
    """Test/bootstrap helper. Production uses ``alembic upgrade head``."""
    engine = get_sync_engine(path)
    Base.metadata.create_all(engine)
