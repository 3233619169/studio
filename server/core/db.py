# -*- coding: utf-8 -*-
"""server/core/db.py — 基于 SQLite WAL 模式的统一任务与状态持久化引擎。

提供零外部依赖、强 ACID 保证的轻量级任务数据库：
- WAL (Write-Ahead Logging) 模式保障高并发读写与崩溃恢复
- 统一持久化 jobs 与 job_events 表结构
- 支持原子更新、事件流水记录、按幂等键去重
"""

from __future__ import annotations

import json
import os
import sqlite3
import time
import uuid
from contextlib import contextmanager
from typing import Any, Dict, Generator, List, Optional, Tuple

from server.state import get_workspace_root

_DEFAULT_DB_REL_PATH = os.path.join(".studio", "studio.db")


def get_default_db_path() -> str:
    """获取全局数据库绝对路径，自动确保父级目录存在。"""
    ws = get_workspace_root()
    db_path = os.path.join(ws, _DEFAULT_DB_REL_PATH)
    os.makedirs(os.path.dirname(db_path), exist_ok=True)
    return db_path


@contextmanager
def get_db(db_path: Optional[str] = None) -> Generator[sqlite3.Connection, None, None]:
    """获取配置好 WAL 模式与行映射的 SQLite 连接上下文管理器。"""
    path = db_path or get_default_db_path()
    conn = sqlite3.connect(path, timeout=10.0)
    conn.row_factory = sqlite3.Row
    # 强制启用 WAL 模式与安全并发配置
    conn.execute("PRAGMA journal_mode = WAL;")
    conn.execute("PRAGMA busy_timeout = 5000;")
    conn.execute("PRAGMA synchronous = NORMAL;")
    conn.execute("PRAGMA foreign_keys = ON;")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db(db_path: Optional[str] = None) -> None:
    """初始化数据库表结构与索引（幂等执行）。"""
    with get_db(db_path) as conn:
        conn.executescript("""
        CREATE TABLE IF NOT EXISTS jobs (
            id TEXT PRIMARY KEY,
            type TEXT NOT NULL,
            project TEXT,
            ep INTEGER,
            segment_id INTEGER,
            status TEXT NOT NULL DEFAULT 'queued',
            progress REAL NOT NULL DEFAULT 0.0,
            message TEXT DEFAULT '',
            idempotency_key TEXT UNIQUE,
            payload TEXT,
            result TEXT,
            error TEXT,
            created_at REAL NOT NULL,
            updated_at REAL NOT NULL
        );

        CREATE INDEX IF NOT EXISTS idx_jobs_project_status ON jobs(project, status);
        CREATE INDEX IF NOT EXISTS idx_jobs_type_status ON jobs(type, status);
        CREATE INDEX IF NOT EXISTS idx_jobs_ep ON jobs(project, ep);
        CREATE INDEX IF NOT EXISTS idx_jobs_created_at ON jobs(created_at DESC);

        CREATE TABLE IF NOT EXISTS job_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            job_id TEXT NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
            event_type TEXT NOT NULL,
            message TEXT,
            data TEXT,
            created_at REAL NOT NULL
        );

        CREATE INDEX IF NOT EXISTS idx_job_events_job_id ON job_events(job_id, id ASC);
        """)


def generate_job_id(prefix: str = "job") -> str:
    """生成带前缀的唯一任务 ID。"""
    ts = int(time.time() * 1000)
    rand_hex = uuid.uuid4().hex[:8]
    return f"{prefix}_{ts}_{rand_hex}"


def create_job(
    job_type: str,
    project: Optional[str] = None,
    ep: Optional[int] = None,
    segment_id: Optional[int] = None,
    payload: Optional[Dict[str, Any]] = None,
    idempotency_key: Optional[str] = None,
    message: str = "任务已入队",
    db_path: Optional[str] = None,
) -> Dict[str, Any]:
    """创建新任务，若指定幂等键且已存在则返回已有记录。"""
    init_db(db_path)
    now = time.time()

    with get_db(db_path) as conn:
        if idempotency_key:
            row = conn.execute(
                "SELECT * FROM jobs WHERE idempotency_key = ?", (idempotency_key,)
            ).fetchone()
            if row:
                return dict(row)

        job_id = generate_job_id(job_type)
        payload_str = json.dumps(payload or {}, ensure_ascii=False)
        conn.execute(
            """
            INSERT INTO jobs (
                id, type, project, ep, segment_id, status, progress, message,
                idempotency_key, payload, result, error, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, 'queued', 0.0, ?, ?, ?, NULL, NULL, ?, ?)
            """,
            (job_id, job_type, project, ep, segment_id, message, idempotency_key, payload_str, now, now),
        )

        conn.execute(
            """
            INSERT INTO job_events (job_id, event_type, message, data, created_at)
            VALUES (?, 'status', ?, ?, ?)
            """,
            (job_id, message, json.dumps({"status": "queued"}, ensure_ascii=False), now),
        )

        row = conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
        return dict(row)


def update_job_progress(
    job_id: str,
    progress: float,
    message: Optional[str] = None,
    db_path: Optional[str] = None,
) -> bool:
    """更新任务执行进度与状态说明。"""
    now = time.time()
    clamped_progress = max(0.0, min(1.0, float(progress)))
    with get_db(db_path) as conn:
        cursor = conn.execute(
            """
            UPDATE jobs
            SET progress = ?,
                message = COALESCE(?, message),
                updated_at = ?
            WHERE id = ? AND status IN ('queued', 'running')
            """,
            (clamped_progress, message, now, job_id),
        )
        if cursor.rowcount > 0:
            conn.execute(
                """
                INSERT INTO job_events (job_id, event_type, message, data, created_at)
                VALUES (?, 'progress', ?, ?, ?)
                """,
                (job_id, message or "", json.dumps({"progress": clamped_progress}, ensure_ascii=False), now),
            )
            return True
        return False


def heartbeat_job(
    job_id: str,
    message: Optional[str] = None,
    db_path: Optional[str] = None,
) -> bool:
    """刷新任务台账的 ``updated_at``（流式心跳），不改进度、不写事件流。

    流式生成期间每几秒调一次，让轮询型任务中心能区分「模型在吐字」与
    「真的没数据了」。与 update_job_progress 的区别：心跳频率高，写
    job_events 会把事件流刷爆，这里只动 jobs 行本身的 updated_at。"""
    now = time.time()
    with get_db(db_path) as conn:
        cursor = conn.execute(
            """
            UPDATE jobs
            SET message = COALESCE(?, message),
                updated_at = ?
            WHERE id = ? AND status IN ('queued', 'running')
            """,
            (message, now, job_id),
        )
        return cursor.rowcount > 0


def set_job_running(
    job_id: str,
    message: str = "任务执行中...",
    db_path: Optional[str] = None,
) -> bool:
    """将任务标记为 running 状态。"""
    now = time.time()
    with get_db(db_path) as conn:
        cursor = conn.execute(
            """
            UPDATE jobs
            SET status = 'running',
                message = ?,
                updated_at = ?
            WHERE id = ? AND status = 'queued'
            """,
            (message, now, job_id),
        )
        if cursor.rowcount > 0:
            conn.execute(
                """
                INSERT INTO job_events (job_id, event_type, message, data, created_at)
                VALUES (?, 'status', ?, ?, ?)
                """,
                (job_id, message, json.dumps({"status": "running"}, ensure_ascii=False), now),
            )
            return True
        return False


def complete_job(
    job_id: str,
    result: Optional[Dict[str, Any]] = None,
    message: str = "任务已完成",
    db_path: Optional[str] = None,
) -> bool:
    """将任务标记为已完成并记录产物。"""
    now = time.time()
    result_str = json.dumps(result or {}, ensure_ascii=False)
    with get_db(db_path) as conn:
        cursor = conn.execute(
            """
            UPDATE jobs
            SET status = 'done',
                progress = 1.0,
                message = ?,
                result = ?,
                updated_at = ?
            WHERE id = ? AND status IN ('queued', 'running')
            """,
            (message, result_str, now, job_id),
        )
        if cursor.rowcount > 0:
            conn.execute(
                """
                INSERT INTO job_events (job_id, event_type, message, data, created_at)
                VALUES (?, 'done', ?, ?, ?)
                """,
                (job_id, message, result_str, now),
            )
            return True
        return False


def fail_job(
    job_id: str,
    error: str,
    message: str = "任务执行失败",
    db_path: Optional[str] = None,
) -> bool:
    """将任务标记为失败并记录错误信息。"""
    now = time.time()
    with get_db(db_path) as conn:
        cursor = conn.execute(
            """
            UPDATE jobs
            SET status = 'failed',
                message = ?,
                error = ?,
                updated_at = ?
            WHERE id = ? AND status IN ('queued', 'running')
            """,
            (message, error, now, job_id),
        )
        if cursor.rowcount > 0:
            conn.execute(
                """
                INSERT INTO job_events (job_id, event_type, message, data, created_at)
                VALUES (?, 'error', ?, ?, ?)
                """,
                (job_id, message, json.dumps({"error": error}, ensure_ascii=False), now),
            )
            return True
        return False


def cancel_job_record(
    job_id: str,
    message: str = "任务已取消",
    db_path: Optional[str] = None,
) -> bool:
    """将任务标记为已取消。"""
    now = time.time()
    with get_db(db_path) as conn:
        cursor = conn.execute(
            """
            UPDATE jobs
            SET status = 'cancelled',
                message = ?,
                updated_at = ?
            WHERE id = ? AND status IN ('queued', 'running')
            """,
            (message, now, job_id),
        )
        if cursor.rowcount > 0:
            conn.execute(
                """
                INSERT INTO job_events (job_id, event_type, message, data, created_at)
                VALUES (?, 'status', ?, ?, ?)
                """,
                (job_id, message, json.dumps({"status": "cancelled"}, ensure_ascii=False), now),
            )
            return True
        return False


def get_job(job_id: str, db_path: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """获取单个任务详情。"""
    init_db(db_path)
    with get_db(db_path) as conn:
        row = conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
        if not row:
            return None
        d = dict(row)
        if d.get("payload"):
            try:
                d["payload"] = json.loads(d["payload"])
            except Exception:
                pass
        if d.get("result"):
            try:
                d["result"] = json.loads(d["result"])
            except Exception:
                pass
        return d


def list_jobs(
    project: Optional[str] = None,
    ep: Optional[int] = None,
    job_type: Optional[str] = None,
    status: Optional[str] = None,
    limit: int = 50,
    offset: int = 0,
    db_path: Optional[str] = None,
) -> Tuple[List[Dict[str, Any]], int]:
    """按条件查询任务列表并返回分页与总数。"""
    init_db(db_path)
    conditions = []
    params: List[Any] = []

    if project:
        p_clean = project.strip().replace("\\", "/").rstrip("/").split("/")[-1]
        conditions.append("(project = ? OR project LIKE ? OR project LIKE ? OR ? LIKE ('%' || project || '%'))")
        params.extend([project, f"%{project}%", f"%/{p_clean}", project])
    if ep is not None:
        conditions.append("ep = ?")
        params.append(ep)
    if job_type:
        conditions.append("type = ?")
        params.append(job_type)
    if status:
        conditions.append("status = ?")
        params.append(status)

    where_clause = f"WHERE {' AND '.join(conditions)}" if conditions else ""

    with get_db(db_path) as conn:
        count_sql = f"SELECT COUNT(*) as cnt FROM jobs {where_clause}"
        total = conn.execute(count_sql, params).fetchone()["cnt"]

        query_sql = f"""
            SELECT * FROM jobs
            {where_clause}
            ORDER BY created_at DESC
            LIMIT ? OFFSET ?
        """
        rows = conn.execute(query_sql, params + [limit, offset]).fetchall()
        items = []
        for r in rows:
            d = dict(r)
            if d.get("payload"):
                try:
                    d["payload"] = json.loads(d["payload"])
                except Exception:
                    pass
            if d.get("result"):
                try:
                    d["result"] = json.loads(d["result"])
                except Exception:
                    pass
            items.append(d)

        return items, total


def list_job_events(
    job_id: str,
    since_id: int = 0,
    limit: int = 200,
    db_path: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """查询指定任务的事件流水（支持增量拉取）。"""
    init_db(db_path)
    with get_db(db_path) as conn:
        rows = conn.execute(
            """
            SELECT * FROM job_events
            WHERE job_id = ? AND id > ?
            ORDER BY id ASC
            LIMIT ?
            """,
            (job_id, since_id, limit),
        ).fetchall()
        events = []
        for r in rows:
            d = dict(r)
            if d.get("data"):
                try:
                    d["data"] = json.loads(d["data"])
                except Exception:
                    pass
            events.append(d)
        return events
