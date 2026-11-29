# -*- coding: utf-8 -*-
"""Job ledger repository backed by SQLAlchemy 2.

This module replaces the former hand-written ``sqlite3`` layer.  The public
function names and returned dictionaries are kept stable so routers and the
in-process task manager can migrate incrementally.  New code should prefer the
async session factory in :mod:`server.db.session`; this repository uses the
synchronous engine because the legacy task manager calls it from worker
threads.
"""

from __future__ import annotations

import json
import os
import threading
import time
import uuid
from contextlib import contextmanager
from typing import Any, Dict, Iterator, List, Optional, Sequence, Tuple

from sqlalchemy import delete, exists, false, func, inspect, or_, select, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from server.db.models import Base, ExternalCall, Job, JobEvent, PendingCancel, WorkerHeartbeat
from server.db.session import create_all, get_session_factory, get_sync_engine
from server.settings import get_settings


def get_default_db_path() -> str:
    """Return the configured database path, creating its parent directory.

    ``STUDIO_DATABASE_URL`` is the single source of truth; the workspace-root
    default only applies when no URL is configured.
    """
    db_path = str(get_settings().db_path)
    os.makedirs(os.path.dirname(db_path), exist_ok=True)
    return db_path


# init_db runs on almost every repository call; after the first successful pass
# for a path the schema is stable and re-inspecting it every write would add
# three statements to every SSE frame flush.
_INIT_LOCK = threading.Lock()
_INITIALISED: set[str] = set()

# Serialises the check-then-insert section of create_or_attach_job inside this
# process.  SQLite's unique indexes are the cross-process backstop.
_LEDGER_LOCK = threading.Lock()


@contextmanager
def get_db(db_path: Optional[str] = None) -> Iterator[Session]:
    """Yield a SQLAlchemy session (compatibility shim for legacy callers)."""
    factory = get_session_factory(db_path or get_default_db_path())
    session = factory()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


_LEASE_COLUMNS = {
    "lease_owner": "VARCHAR",
    "lease_expires_at": "FLOAT",
    "lease_epoch": "INTEGER NOT NULL DEFAULT 0",
    "attempts": "INTEGER NOT NULL DEFAULT 0",
    "cancel_requested": "BOOLEAN NOT NULL DEFAULT 0",
    "client_request_id": "VARCHAR",
    "active_dedupe_key": "VARCHAR",
    "max_attempts": "INTEGER NOT NULL DEFAULT 3",
    "kind": "VARCHAR NOT NULL DEFAULT 'default'",
}

_EXTRA_INDEXES = (
    # A browser request id identifies exactly one submit; NULLs never collide.
    "CREATE UNIQUE INDEX IF NOT EXISTS ix_jobs_client_request_id "
    "ON jobs (client_request_id) WHERE client_request_id IS NOT NULL",
    # Only live jobs hold the mutual-exclusion key, so a finished run does not
    # block the next one.  Terminal transitions clear the key as well (belt and
    # braces) so a plain read of the ledger never sees a stale active key.
    "CREATE UNIQUE INDEX IF NOT EXISTS ix_jobs_active_dedupe "
    "ON jobs (active_dedupe_key) "
    "WHERE active_dedupe_key IS NOT NULL AND status IN ('queued', 'running')",
    "CREATE INDEX IF NOT EXISTS ix_job_events_id_job ON job_events (id, job_id)",
)


def init_db(db_path: Optional[str] = None) -> None:
    """Create tables and self-heal a pre-lease/pre-durable database.

    Production upgrades should use ``alembic upgrade head``; this helper keeps
    an existing single-user database usable when the app starts before the
    migration is run.  It only adds additive columns/indexes, never drops.
    数据自愈同样只做无损归一：遗留的绝对路径 ``jobs.project`` 改写为 canonical
    目录名（见 :func:`project_key`），不改任何其他字段。
    """
    path = db_path or get_default_db_path()
    normalised = os.path.abspath(path)
    with _INIT_LOCK:
        if normalised in _INITIALISED:
            return
        create_all(path)
        engine = get_sync_engine(path)
        inspector = inspect(engine)
        if not inspector.has_table("jobs"):
            return
        existing = {column["name"] for column in inspector.get_columns("jobs")}
        missing = [name for name in _LEASE_COLUMNS if name not in existing]
        with engine.begin() as connection:
            for name in missing:
                definition = _LEASE_COLUMNS[name]
                connection.execute(text(f"ALTER TABLE jobs ADD COLUMN {name} {definition}"))
            for statement in _EXTRA_INDEXES:
                connection.execute(text(statement))
            _heal_legacy_project_values(connection)
        _INITIALISED.add(normalised)


def _heal_legacy_project_values(connection: Any) -> None:
    """Canonicalise legacy path-shaped ``jobs.project`` values to folder names.

    durable 台账早期写入的是绝对路径；canonical 值一直是目录名。路径形遗留行
    会从所有按剧目过滤的读路径里静默消失，这里在 init_db 时一次性归一（幂等：
    已是目录名的行原样跳过）。
    """
    rows = connection.execute(text("SELECT DISTINCT project FROM jobs")).fetchall()
    for (value,) in rows:
        if not value:
            continue
        canonical = project_key(value)
        if canonical and canonical != value:
            connection.execute(
                text("UPDATE jobs SET project = :canonical WHERE project = :raw"),
                {"canonical": canonical, "raw": value},
            )


def _json_dump(value: Any) -> Optional[str]:
    if value is None:
        return None
    return json.dumps(value, ensure_ascii=False)


def _json_load(value: Any) -> Any:
    if not value:
        return value
    if isinstance(value, (dict, list)):
        return value
    try:
        return json.loads(value)
    except Exception:
        return value


def _as_dict(job: Job) -> Dict[str, Any]:
    data = {column.name: getattr(job, column.name) for column in job.__table__.columns}
    data["payload"] = _json_load(data.get("payload"))
    data["result"] = _json_load(data.get("result"))
    return data


def _event_as_dict(event: JobEvent) -> Dict[str, Any]:
    data = {column.name: getattr(event, column.name) for column in event.__table__.columns}
    data["data"] = _json_load(data.get("data"))
    return data


def _external_call_as_dict(call: ExternalCall) -> Dict[str, Any]:
    data = {column.name: getattr(call, column.name) for column in call.__table__.columns}
    data["result"] = _json_load(data.get("result"))
    return data


def _lease_clause(
    job_id: str,
    lease_owner: Optional[str],
    lease_epoch: Optional[int],
    *,
    internal: bool,
) -> Any:
    """Build the owner+epoch predicate shared by every worker mutation.

    Ownerless inline task-manager writes remain compatible.  They cannot touch a
    row that currently has a worker lease.  Administrative repair of a leased
    row must opt in explicitly with ``internal=True``.
    """
    clauses = [Job.id == job_id]
    if internal:
        return clauses
    if lease_owner is None and lease_epoch is None:
        # Ownerless epoch-0 rows are the inline task-manager compatibility path.
        # Once a job has ever been leased, administrative writes must be explicit.
        clauses.extend([Job.lease_owner.is_(None), Job.lease_epoch == 0])
        return clauses
    if lease_owner is None or lease_epoch is None:
        # Keep a malformed fence from becoming an unfenced update.
        clauses.append(false())
        return clauses
    clauses.extend([Job.lease_owner == lease_owner, Job.lease_epoch == lease_epoch])
    return clauses


def _add_event(
    session: Session,
    job_id: str,
    event_type: str,
    message: Optional[str],
    data: Optional[Dict[str, Any]],
    created_at: Optional[float] = None,
) -> None:
    session.add(
        JobEvent(
            job_id=job_id,
            event_type=event_type,
            message=message or "",
            data=_json_dump(data or {}),
            created_at=created_at if created_at is not None else time.time(),
        )
    )


def add_job_event(
    job_id: str,
    event_type: str,
    message: Optional[str] = None,
    data: Optional[Dict[str, Any]] = None,
    db_path: Optional[str] = None,
) -> None:
    """公有事件写入口：D13 rule_usage 与任务阶段事件共用，不直接碰私有 `_add_event`。"""
    init_db(db_path)
    factory = get_session_factory(db_path or get_default_db_path())
    with factory() as session, session.begin():
        _add_event(session, job_id, event_type, message, data)


def generate_job_id(prefix: str = "job") -> str:
    ts = int(time.time() * 1000)
    return f"{prefix}_{ts}_{uuid.uuid4().hex[:8]}"


def project_key(project: Any) -> str:
    """Canonical ``jobs.project`` value: the drama folder name.

    台账里同一部剧曾经并存「绝对路径」与「目录名」两种写法，读侧被迫用
    四路 LIKE 模糊匹配兜底，全局事件流的精确过滤则直接漏掉目录名行——
    这是全局 SSE 流丢 task_update 的根因。现在列值域统一为本函数的返回值：
    写入（create_or_attach_job）与读取过滤（list_jobs / list_global_task_events）
    都必须经过它，不允许任何旁路。
    """
    value = str(project or "").strip().replace("\\", "/").rstrip("/")
    if not value:
        return ""
    return os.path.basename(value)


def create_or_attach_job(
    job_type: str,
    project: Optional[str] = None,
    ep: Optional[int] = None,
    segment_id: Optional[int] = None,
    payload: Optional[Dict[str, Any]] = None,
    idempotency_key: Optional[str] = None,
    message: str = "任务已入队",
    db_path: Optional[str] = None,
    *,
    client_request_id: Optional[str] = None,
    active_dedupe_key: Optional[str] = None,
    max_attempts: int = 3,
    kind: str = "default",
) -> Tuple[Dict[str, Any], bool]:
    """Insert a durable job, or attach to the equivalent live one.

    Returns ``(job, reused)``.  ``reused=True`` means the caller must subscribe
    to the existing job instead of expecting a fresh execution (dedupe / same
    browser request / same idempotency key).

    Cancel-before-register: if ``client_request_id`` already has a pending
    cancel, the job is born terminal (``cancelled``) so a late submit can never
    overwrite the user's stop click.
    """
    init_db(db_path)
    now = time.time()
    factory = get_session_factory(db_path or get_default_db_path())
    job_id = generate_job_id(job_type)

    def _existing(session: Session) -> Optional[Job]:
        if client_request_id:
            found = session.scalar(
                select(Job).where(Job.client_request_id == client_request_id)
            )
            if found:
                return found
        if idempotency_key:
            found = session.scalar(select(Job).where(Job.idempotency_key == idempotency_key))
            if found:
                return found
        if active_dedupe_key:
            found = session.scalar(
                select(Job).where(
                    Job.active_dedupe_key == active_dedupe_key,
                    Job.status.in_(("queued", "running")),
                )
            )
            if found:
                return found
        return None

    with _LEDGER_LOCK:
        with factory() as session, session.begin():
            pending = None
            if client_request_id:
                pending = session.get(PendingCancel, client_request_id)
                if pending is not None:
                    session.delete(pending)
                    pending = pending.reason

            reused = _existing(session)
            if reused is not None:
                return (_as_dict(reused), True)

            cancelled_by_pending = pending is not None
            job = Job(
                id=job_id,
                type=job_type,
                project=project_key(project) or None,
                ep=ep,
                segment_id=segment_id,
                status="cancelled" if cancelled_by_pending else "queued",
                progress=0.0,
                message="任务已被用户提前取消" if cancelled_by_pending else message,
                idempotency_key=idempotency_key,
                payload=_json_dump(payload or {}),
                created_at=now,
                updated_at=now,
                attempts=0,
                lease_epoch=0,
                cancel_requested=bool(cancelled_by_pending),
                client_request_id=client_request_id,
                active_dedupe_key=None if cancelled_by_pending else active_dedupe_key,
                max_attempts=max(1, int(max_attempts)),
                kind=kind or "default",
            )
            session.add(job)
            event_type = "cancelled" if cancelled_by_pending else "status"
            _add_event(
                session,
                job_id,
                event_type,
                job.message,
                {"status": job.status},
                now,
            )
        with factory() as session:
            created = session.get(Job, job_id)
            return (_as_dict(created) if created else {}, False)


def create_job(
    job_type: str,
    project: Optional[str] = None,
    ep: Optional[int] = None,
    segment_id: Optional[int] = None,
    payload: Optional[Dict[str, Any]] = None,
    idempotency_key: Optional[str] = None,
    message: str = "任务已入队",
    db_path: Optional[str] = None,
    *,
    client_request_id: Optional[str] = None,
    active_dedupe_key: Optional[str] = None,
    max_attempts: int = 3,
    kind: str = "default",
) -> Dict[str, Any]:
    """Backward-compatible single-row insert; see :func:`create_or_attach_job`."""
    job, _reused = create_or_attach_job(
        job_type,
        project=project,
        ep=ep,
        segment_id=segment_id,
        payload=payload,
        idempotency_key=idempotency_key,
        message=message,
        db_path=db_path,
        client_request_id=client_request_id,
        active_dedupe_key=active_dedupe_key,
        max_attempts=max_attempts,
        kind=kind,
    )
    return job


def append_job_events(
    job_id: str,
    events: Sequence[Tuple[str, Optional[str], Optional[Dict[str, Any]]]],
    db_path: Optional[str] = None,
) -> None:
    """Write several events in one transaction (JobEventBuffer flush path)."""
    if not events:
        return
    now = time.time()
    factory = get_session_factory(db_path or get_default_db_path())
    with factory() as session, session.begin():
        for event_type, message, data in events:
            _add_event(session, job_id, event_type, message, data, now)


def update_job_progress(
    job_id: str,
    progress: float,
    message: Optional[str] = None,
    db_path: Optional[str] = None,
    *,
    emit_event: bool = True,
) -> bool:
    now = time.time()
    clamped = max(0.0, min(1.0, float(progress)))
    factory = get_session_factory(db_path or get_default_db_path())
    with factory() as session, session.begin():
        result = session.execute(
            update(Job)
            .where(Job.id == job_id, Job.status.in_(("queued", "running")))
            .values(progress=clamped, message=func.coalesce(message, Job.message), updated_at=now)
        )
        if not result.rowcount:
            return False
        if emit_event:
            _add_event(session, job_id, "progress", message, {"progress": clamped}, now)
    return True


def heartbeat_job(
    job_id: str,
    message: Optional[str] = None,
    db_path: Optional[str] = None,
    *,
    lease_owner: Optional[str] = None,
    lease_epoch: Optional[int] = None,
    internal: bool = False,
) -> bool:
    now = time.time()
    factory = get_session_factory(db_path or get_default_db_path())
    with factory() as session, session.begin():
        result = session.execute(
            update(Job)
            .where(
                *_lease_clause(
                    job_id, lease_owner, lease_epoch, internal=internal
                ),
                Job.status.in_(("queued", "running")),
            )
            .values(message=func.coalesce(message, Job.message), updated_at=now)
        )
        return bool(result.rowcount)


def set_job_running(
    job_id: str,
    message: str = "任务执行中...",
    db_path: Optional[str] = None,
) -> bool:
    now = time.time()
    factory = get_session_factory(db_path or get_default_db_path())
    with factory() as session, session.begin():
        result = session.execute(
            update(Job)
            .where(Job.id == job_id, Job.status == "queued", Job.cancel_requested.is_(False))
            .values(status="running", message=message, updated_at=now)
        )
        if not result.rowcount:
            return False
        _add_event(session, job_id, "status", message, {"status": "running"}, now)
    return True


def _finish(
    job_id: str,
    status: str,
    message: str,
    *,
    result: Optional[Dict[str, Any]] = None,
    error: Optional[str] = None,
    event_type: str,
    db_path: Optional[str] = None,
    emit_event: bool = True,
    lease_owner: Optional[str] = None,
    lease_epoch: Optional[int] = None,
    internal: bool = False,
) -> bool:
    now = time.time()
    factory = get_session_factory(db_path or get_default_db_path())
    values: Dict[str, Any] = {
        "status": status,
        "message": message,
        "updated_at": now,
        "lease_owner": None,
        "lease_expires_at": None,
        # Release the mutual-exclusion key so the same project+stage can run
        # again after this job reaches a terminal state.
        "active_dedupe_key": None,
    }
    if result is not None:
        values["progress"] = 1.0
        values["result"] = _json_dump(result)
    if error is not None:
        values["error"] = error
    with factory() as session, session.begin():
        result_row = session.execute(
            update(Job)
            .where(
                *_lease_clause(
                    job_id, lease_owner, lease_epoch, internal=internal
                ),
                Job.status.in_(("queued", "running")),
            )
            .values(**values)
        )
        if not result_row.rowcount:
            return False
        event_data = {"error": error} if error is not None else (result or {})
        if emit_event:
            _add_event(session, job_id, event_type, message, event_data, now)
    return True


def complete_job(
    job_id: str,
    result: Optional[Dict[str, Any]] = None,
    message: str = "任务已完成",
    db_path: Optional[str] = None,
    *,
    emit_event: bool = True,
    lease_owner: Optional[str] = None,
    lease_epoch: Optional[int] = None,
    internal: bool = False,
) -> bool:
    return _finish(
        job_id,
        "done",
        message,
        result=result or {},
        event_type="done",
        db_path=db_path,
        emit_event=emit_event,
        lease_owner=lease_owner,
        lease_epoch=lease_epoch,
        internal=internal,
    )


def fail_job(
    job_id: str,
    error: str,
    message: str = "任务执行失败",
    db_path: Optional[str] = None,
    *,
    emit_event: bool = True,
    lease_owner: Optional[str] = None,
    lease_epoch: Optional[int] = None,
    internal: bool = False,
) -> bool:
    return _finish(
        job_id,
        "failed",
        message,
        error=error,
        event_type="error",
        db_path=db_path,
        emit_event=emit_event,
        lease_owner=lease_owner,
        lease_epoch=lease_epoch,
        internal=internal,
    )


def cancel_job_record(
    job_id: str,
    message: str = "任务已取消",
    db_path: Optional[str] = None,
    *,
    lease_owner: Optional[str] = None,
    lease_epoch: Optional[int] = None,
    internal: bool = False,
) -> bool:
    now = time.time()
    factory = get_session_factory(db_path or get_default_db_path())
    with factory() as session, session.begin():
        result = session.execute(
            update(Job)
            .where(
                *_lease_clause(
                    job_id, lease_owner, lease_epoch, internal=internal
                ),
                Job.status.in_(("queued", "running")),
            )
            .values(
                status="cancelled",
                message=message,
                updated_at=now,
                cancel_requested=True,
                lease_owner=None,
                lease_expires_at=None,
                active_dedupe_key=None,
            )
        )
        if not result.rowcount:
            return False
        _add_event(
            session, job_id, "cancelled", message, {"status": "cancelled"}, now
        )
    return True


def get_job(job_id: str, db_path: Optional[str] = None) -> Optional[Dict[str, Any]]:
    init_db(db_path)
    factory = get_session_factory(db_path or get_default_db_path())
    with factory() as session:
        job = session.get(Job, job_id)
        if not job:
            return None
        data = _as_dict(job)
        calls = session.scalars(
            select(ExternalCall)
            .where(ExternalCall.job_id == job_id)
            .order_by(ExternalCall.id.asc())
        ).all()
        data["external_calls"] = [_external_call_as_dict(call) for call in calls]
        return data


def list_jobs(
    project: Optional[str] = None,
    ep: Optional[int] = None,
    job_type: Optional[str] = None,
    status: Optional[str] = None,
    limit: int = 50,
    offset: int = 0,
    db_path: Optional[str] = None,
) -> Tuple[List[Dict[str, Any]], int]:
    init_db(db_path)
    factory = get_session_factory(db_path or get_default_db_path())
    clauses = []
    if project:
        # 列值域已 canonical（见 project_key）；精确单口径匹配，不再用 LIKE
        # 兜底——模糊匹配曾在同名子串剧目间误伤（"demo" LIKE 进 "demo2"）。
        clauses.append(Job.project == project_key(project))
    if ep is not None:
        clauses.append(Job.ep == ep)
    if job_type:
        clauses.append(Job.type == job_type)
    if status:
        clauses.append(Job.status == status)

    with factory() as session:
        count_stmt = select(func.count(Job.id))
        query = select(Job).order_by(Job.created_at.desc()).limit(limit).offset(offset)
        if clauses:
            count_stmt = count_stmt.where(*clauses)
            query = query.where(*clauses)
        total = int(session.scalar(count_stmt) or 0)
        jobs = session.scalars(query).all()
        return [_as_dict(job) for job in jobs], total


def list_job_events(
    job_id: str,
    since_id: int = 0,
    limit: int = 200,
    db_path: Optional[str] = None,
) -> List[Dict[str, Any]]:
    init_db(db_path)
    factory = get_session_factory(db_path or get_default_db_path())
    with factory() as session:
        events = session.scalars(
            select(JobEvent)
            .where(JobEvent.job_id == job_id, JobEvent.id > since_id)
            .order_by(JobEvent.id.asc())
            .limit(limit)
        ).all()
        return [_event_as_dict(event) for event in events]


def clear_finished_jobs(db_path: Optional[str] = None) -> int:
    """Delete terminal jobs and, via FK cascade, their event rows."""
    init_db(db_path)
    factory = get_session_factory(db_path or get_default_db_path())
    with factory() as session, session.begin():
        result = session.execute(
            delete(Job).where(Job.status.in_(("done", "failed", "cancelled")))
        )
        return int(result.rowcount or 0)


# ---------------------------------------------------------------------------
# Worker leases
# ---------------------------------------------------------------------------


def reap_expired_leases(db_path: Optional[str] = None) -> int:
    """Reclaim jobs whose worker died before finishing.

    Two safety outcomes and one safe-retry outcome:
    - ``attempts >= max_attempts`` (all paid AI jobs use ``max_attempts=1``):
      the job is marked ``failed``.
    - any ``dispatched``/``unknown`` external call: it becomes ``unknown`` and the
      job fails for manual reconciliation, regardless of remaining attempts.
    - otherwise the lease is cleared and the job returns to ``queued``; the next
      claim increments both ``attempts`` and the independent ``lease_epoch``.

    Returns the number of rows touched.
    """
    init_db(db_path)
    now = time.time()
    factory = get_session_factory(db_path or get_default_db_path())
    touched = 0
    with factory() as session, session.begin():
        expired = session.scalars(
            select(Job).where(
                Job.status == "running",
                Job.lease_expires_at.is_not(None),
                Job.lease_expires_at < now,
            )
        ).all()
        for job in expired:
            touched += 1
            uncertain_calls = session.scalars(
                select(ExternalCall).where(
                    ExternalCall.job_id == job.id,
                    ExternalCall.status.in_(("dispatched", "unknown")),
                )
            ).all()
            for call in uncertain_calls:
                call.status = "unknown"
                call.error = call.error or "worker.lease_expired: 调用结果无法确认，需人工对账"
                call.completed_at = call.completed_at or now
                call.updated_at = now
                _add_event(
                    session,
                    job.id,
                    "external_call",
                    "外部调用结果不确定，已禁止自动重试",
                    {
                        "status": "unknown",
                        "call_key": call.call_key,
                        "request_id": call.request_id,
                        "lease_epoch": call.lease_epoch,
                    },
                    now,
                )
            exhausted = int(job.attempts or 0) >= max(1, int(job.max_attempts or 1))
            if exhausted or uncertain_calls:
                job.status = "failed"
                job.error = (
                    "worker.lease_expired: 执行进程中断或租约超时，"
                    "为防重复扣费已停止自动重试"
                )
                if uncertain_calls:
                    request_ids = ", ".join(call.request_id for call in uncertain_calls)
                    job.error += f"；不确定外部调用 {request_ids}，请人工对账"
                job.message = "任务执行中断（租约为防重复扣费不再重跑）"
                job.lease_owner = None
                job.lease_expires_at = None
                job.active_dedupe_key = None
                _add_event(
                    session,
                    job.id,
                    "error",
                    job.message,
                    {
                        "error": job.error,
                        "stage": "worker",
                        "attempts": job.attempts,
                        "lease_epoch": job.lease_epoch,
                    },
                    now,
                )
            else:
                job.status = "queued"
                job.message = "任务已重新排队"
                job.lease_owner = None
                job.lease_expires_at = None
                _add_event(
                    session,
                    job.id,
                    "status",
                    job.message,
                    {"status": "queued", "attempts": job.attempts},
                    now,
                )
    return touched


def claim_job(
    worker_id: str,
    lease_seconds: float = 60.0,
    db_path: Optional[str] = None,
    kinds: Optional[Sequence[str]] = None,
    *,
    only_job_id: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    """Atomically claim one runnable job.

    A worker may take a ``queued`` job, or a ``running`` job whose previous
    lease expired and still has attempts left.  Jobs that exhausted their
    attempts are reaped to ``failed`` first and are never handed out again.
    """
    init_db(db_path)
    reap_expired_leases(db_path)
    now = time.time()
    factory = get_session_factory(db_path or get_default_db_path())
    runnable = or_(
        Job.status == "queued",
        (Job.status == "running")
        & (Job.lease_expires_at.is_(None) | (Job.lease_expires_at < now)),
    )
    uncertain_call = exists(
        select(ExternalCall.id).where(
            ExternalCall.job_id == Job.id,
            ExternalCall.status.in_(("dispatched", "unknown")),
        )
    )
    kind_clause = Job.kind.in_(tuple(kinds)) if kinds else None
    with factory() as session, session.begin():
        query = select(Job.id).where(
            Job.cancel_requested.is_(False),
            runnable,
            ~uncertain_call,
            Job.attempts < Job.max_attempts,
        )
        if kind_clause is not None:
            query = query.where(kind_clause)
        if only_job_id:
            query = query.where(Job.id == only_job_id)
        candidate = session.scalar(query.order_by(Job.created_at.asc()).limit(1))
        if not candidate:
            return None
        update_query = update(Job).where(
            Job.id == candidate,
            Job.cancel_requested.is_(False),
            runnable,
            ~uncertain_call,
            Job.attempts < Job.max_attempts,
        )
        if kind_clause is not None:
            update_query = update_query.where(kind_clause)
        if only_job_id:
            update_query = update_query.where(Job.id == only_job_id)
        result = session.execute(
            update_query.values(
                status="running",
                lease_owner=worker_id,
                lease_expires_at=now + lease_seconds,
                lease_epoch=Job.lease_epoch + 1,
                attempts=Job.attempts + 1,
                updated_at=now,
                message="任务执行中...",
            )
        )
        if not result.rowcount:
            return None
        job = session.get(Job, candidate)
        _add_event(
            session,
            candidate,
            "status",
            "任务执行中...",
            {
                "status": "running",
                "worker": worker_id,
                "lease_epoch": job.lease_epoch if job else None,
                "attempts": job.attempts if job else None,
            },
            now,
        )
        return _as_dict(job) if job else None


def heartbeat_lease(
    job_id: str,
    worker_id: str,
    lease_seconds: float = 60.0,
    db_path: Optional[str] = None,
    *,
    lease_epoch: int,
) -> bool:
    now = time.time()
    factory = get_session_factory(db_path or get_default_db_path())
    with factory() as session, session.begin():
        result = session.execute(
            update(Job)
            .where(
                Job.id == job_id,
                Job.lease_owner == worker_id,
                Job.lease_epoch == lease_epoch,
                Job.status == "running",
            )
            .values(lease_expires_at=now + lease_seconds, updated_at=now)
        )
        return bool(result.rowcount)


def release_lease(
    job_id: str,
    worker_id: str,
    *,
    lease_epoch: int,
    requeue: bool = True,
    db_path: Optional[str] = None,
) -> bool:
    """Release only the exact lease generation owned by this worker."""
    now = time.time()
    factory = get_session_factory(db_path or get_default_db_path())
    fence = (
        Job.id == job_id,
        Job.lease_owner == worker_id,
        Job.lease_epoch == lease_epoch,
    )
    with factory() as session, session.begin():
        if requeue:
            result = session.execute(
                update(Job)
                .where(*fence, Job.status == "running", Job.cancel_requested.is_(False))
                .values(
                    status="queued",
                    message="任务已重新排队",
                    lease_owner=None,
                    lease_expires_at=None,
                    updated_at=now,
                )
            )
            if result.rowcount:
                return True
        result = session.execute(
            update(Job)
            .where(*fence)
            .values(lease_owner=None, lease_expires_at=None, updated_at=now)
        )
        return bool(result.rowcount)


def _blocked_external_call(call: Optional[ExternalCall], reason: str) -> Dict[str, Any]:
    return {
        "allowed": False,
        "reason": reason,
        "status": call.status if call else "unknown",
        "request_id": call.request_id if call else None,
        "call_key": call.call_key if call else None,
    }


def begin_external_call(
    job_id: str,
    call_key: str,
    lease_owner: str,
    lease_epoch: int,
    db_path: Optional[str] = None,
    *,
    request_id: Optional[str] = None,
) -> Dict[str, Any]:
    """CAS-reserve one paid side effect before crossing the provider boundary.

    The unique ``(job_id, call_key)`` row is the replay guard.  Any existing row
    blocks automatic dispatch, including ``dispatched``/``unknown``; this code
    never guesses that a timed-out provider call was free to repeat.
    """
    init_db(db_path)
    key = str(call_key or "").strip()
    if not key:
        raise ValueError("external call_key is required")
    stable_request_id = str(request_id or f"ext-{uuid.uuid4().hex}")
    now = time.time()
    factory = get_session_factory(db_path or get_default_db_path())

    with factory() as session:
        existing = session.scalar(
            select(ExternalCall).where(
                ExternalCall.job_id == job_id, ExternalCall.call_key == key
            )
        )
        if existing is not None:
            return _blocked_external_call(existing, "duplicate_dispatch")

    try:
        with factory() as session, session.begin():
            # This update is the fence CAS and takes SQLite's write lock before
            # the insert, so a concurrent claimant cannot invalidate the check.
            fenced = session.execute(
                update(Job)
                .where(
                    Job.id == job_id,
                    Job.lease_owner == lease_owner,
                    Job.lease_epoch == lease_epoch,
                    Job.status == "running",
                    Job.cancel_requested.is_(False),
                )
                .values(updated_at=now)
            )
            if not fenced.rowcount:
                return {"allowed": False, "reason": "lease_lost", "status": "unknown"}
            existing = session.scalar(
                select(ExternalCall).where(
                    ExternalCall.job_id == job_id, ExternalCall.call_key == key
                )
            )
            if existing is not None:
                return _blocked_external_call(existing, "duplicate_dispatch")
            call = ExternalCall(
                job_id=job_id,
                call_key=key,
                request_id=stable_request_id,
                status="dispatched",
                lease_owner=lease_owner,
                lease_epoch=lease_epoch,
                created_at=now,
                updated_at=now,
            )
            session.add(call)
            session.flush()
            _add_event(
                session,
                job_id,
                "external_call",
                "外部调用已派发，结果待确认",
                {
                    "status": "dispatched",
                    "call_key": key,
                    "request_id": call.request_id,
                    "lease_owner": lease_owner,
                    "lease_epoch": lease_epoch,
                },
                now,
            )
            return {
                "allowed": True,
                "reason": "dispatched",
                "status": call.status,
                "request_id": call.request_id,
                "call_key": call.call_key,
            }
    except IntegrityError:
        # Cross-process backstop: the loser of the insert race observes the
        # winner's durable row instead of dispatching a second paid request.
        with factory() as session:
            existing = session.scalar(
                select(ExternalCall).where(
                    ExternalCall.job_id == job_id, ExternalCall.call_key == key
                )
            )
        return _blocked_external_call(existing, "duplicate_dispatch")


def finish_external_call(
    job_id: str,
    call_key: str,
    lease_owner: str,
    lease_epoch: int,
    status: str,
    db_path: Optional[str] = None,
    *,
    error: Optional[str] = None,
    result: Optional[Dict[str, Any]] = None,
) -> bool:
    """Record a provider outcome only for the exact owner+epoch that dispatched it."""
    if status not in ("succeeded", "failed", "unknown"):
        raise ValueError(f"unsupported external call status: {status}")
    init_db(db_path)
    now = time.time()
    factory = get_session_factory(db_path or get_default_db_path())
    with factory() as session, session.begin():
        fenced = session.execute(
            update(Job)
            .where(
                Job.id == job_id,
                Job.lease_owner == lease_owner,
                Job.lease_epoch == lease_epoch,
                Job.status == "running",
            )
            .values(updated_at=now)
        )
        if not fenced.rowcount:
            return False
        updated = session.execute(
            update(ExternalCall)
            .where(
                ExternalCall.job_id == job_id,
                ExternalCall.call_key == call_key,
                ExternalCall.lease_owner == lease_owner,
                ExternalCall.lease_epoch == lease_epoch,
                ExternalCall.status == "dispatched",
            )
            .values(
                status=status,
                result=_json_dump(result) if result is not None else None,
                error=error,
                updated_at=now,
                completed_at=now,
            )
        )
        if not updated.rowcount:
            return False
        call = session.scalar(
            select(ExternalCall).where(
                ExternalCall.job_id == job_id, ExternalCall.call_key == call_key
            )
        )
        if call is not None:
            _add_event(
                session,
                job_id,
                "external_call",
                "外部调用结果已确认" if status != "unknown" else "外部调用结果不确定，需人工对账",
                {
                    "status": status,
                    "call_key": call.call_key,
                    "request_id": call.request_id,
                    "error": error,
                    "lease_epoch": lease_epoch,
                },
                now,
            )
    return True


def list_external_calls(job_id: str, db_path: Optional[str] = None) -> List[Dict[str, Any]]:
    init_db(db_path)
    factory = get_session_factory(db_path or get_default_db_path())
    with factory() as session:
        rows = session.scalars(
            select(ExternalCall)
            .where(ExternalCall.job_id == job_id)
            .order_by(ExternalCall.id.asc())
        ).all()
        return [_external_call_as_dict(row) for row in rows]


def is_cancel_requested(job_id: str, db_path: Optional[str] = None) -> bool:
    factory = get_session_factory(db_path or get_default_db_path())
    with factory() as session:
        value = session.scalar(select(Job.cancel_requested).where(Job.id == job_id))
        return bool(value)


def request_cancel(
    job_id: str,
    message: str = "用户取消",
    db_path: Optional[str] = None,
) -> Dict[str, Any]:
    """Mark a live job as cancel-requested.

    ``queued`` jobs become terminal immediately (nothing will ever run them);
    ``running`` jobs only get the flag — the worker's 0.5 s watcher cancels the
    coroutine and writes the terminal ``cancelled`` row itself.  Pretending a
    running job is already cancelled would hide a process that keeps billing.
    """
    now = time.time()
    factory = get_session_factory(db_path or get_default_db_path())
    with factory() as session, session.begin():
        job = session.get(Job, job_id)
        if job is None:
            return {"found": False, "cancelled": False, "status": "unknown"}
        if job.status in ("done", "failed", "cancelled"):
            return {
                "found": True,
                "cancelled": False,
                "status": job.status,
                "job_id": job.id,
            }
        if job.status == "queued":
            job.status = "cancelled"
            job.cancel_requested = True
            job.updated_at = now
            job.lease_owner = None
            job.lease_expires_at = None
            job.active_dedupe_key = None
            _add_event(session, job.id, "cancelled", message, {"status": "cancelled"}, now)
            return {
                "found": True,
                "cancelled": True,
                "status": "cancelled",
                "job_id": job.id,
            }
        job.cancel_requested = True
        job.message = message
        job.updated_at = now
        _add_event(session, job.id, "cancel_requested", message, {"status": "cancelling"}, now)
        return {
            "found": True,
            "cancelled": True,
            "status": "cancelling",
            "job_id": job.id,
        }


def record_pending_cancel(
    request_id: str,
    reason: Optional[str] = None,
    ttl_sec: int = 300,
    db_path: Optional[str] = None,
) -> None:
    """Park a cancel that arrived before the job row (cancel-before-register)."""
    init_db(db_path)
    now = time.time()
    factory = get_session_factory(db_path or get_default_db_path())
    with factory() as session, session.begin():
        session.execute(
            delete(PendingCancel).where(PendingCancel.expires_at < now)
        )
        session.merge(
            PendingCancel(
                request_id=request_id,
                reason=(reason or "用户取消")[:200],
                created_at=now,
                expires_at=now + max(1, int(ttl_sec)),
            )
        )


def cancel_by_id_or_request_id(
    identifier: str,
    message: str = "用户取消",
    db_path: Optional[str] = None,
    *,
    record_pending: bool = True,
    pending_ttl_sec: int = 300,
) -> Dict[str, Any]:
    """Cancel by concrete ``job_id`` first, then by ``client_request_id``.

    Unknown identifiers are not reported as success: they are parked in
    ``pending_cancels`` so a submit that is still in flight is born cancelled.
    """
    init_db(db_path)
    identifier = (identifier or "").strip()
    if not identifier:
        return {"found": False, "cancelled": False, "status": "unknown"}

    job = get_job(identifier, db_path=db_path)
    if job is None:
        factory = get_session_factory(db_path or get_default_db_path())
        with factory() as session:
            by_request = session.scalar(
                select(Job).where(Job.client_request_id == identifier)
            )
            if by_request is not None:
                job = _as_dict(by_request)
    if job is None:
        if record_pending:
            record_pending_cancel(
                identifier, message, ttl_sec=pending_ttl_sec, db_path=db_path
            )
            return {
                "found": False,
                "cancelled": False,
                "pending_recorded": True,
                "status": "unknown",
            }
        return {"found": False, "cancelled": False, "status": "unknown"}

    result = request_cancel(job["id"], message, db_path=db_path)
    return result


def list_global_task_events(
    since_id: int = 0,
    project: Optional[str] = None,
    limit: int = 100,
    db_path: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """Status-level events across all jobs, for ``GET /api/tasks/events``.

    ``thinking`` / ``text`` deltas stay out of this feed on purpose: they carry
    model prose and would turn a small task list into a megabyte stream.
    """
    init_db(db_path)
    factory = get_session_factory(db_path or get_default_db_path())
    status_events = (
        "status", "progress", "done", "error", "cancelled", "cancel_requested",
        "external_call",
    )
    with factory() as session:
        statement = (
            select(JobEvent, Job)
            .join(Job, JobEvent.job_id == Job.id)
            .where(JobEvent.id > int(since_id), JobEvent.event_type.in_(status_events))
            .order_by(JobEvent.id.asc())
            .limit(max(1, int(limit)))
        )
        if project:
            # 与 list_jobs 同一口径（project_key 归一后精确匹配）：这是全局
            # SSE 流丢新任务 task_update 的回归根因，两处必须共用一个函数。
            statement = statement.where(Job.project == project_key(project))
        rows = session.execute(statement).all()
        items: List[Dict[str, Any]] = []
        for event, job in rows:
            item = _event_as_dict(event)
            item.update(
                {
                    "job_id": job.id,
                    "job_type": job.type,
                    "kind": job.kind,
                    "project": job.project,
                    "ep": job.ep,
                    "segment_id": job.segment_id,
                    "status": job.status,
                    "progress": job.progress,
                    "message": job.message,
                    "updated_at": job.updated_at,
                    "created_at": job.created_at,
                }
            )
            items.append(item)
        return items


def latest_global_event_id(db_path: Optional[str] = None) -> int:
    init_db(db_path)
    factory = get_session_factory(db_path or get_default_db_path())
    with factory() as session:
        return int(session.scalar(select(func.max(JobEvent.id))) or 0)


def get_global_stream_snapshot(
    project: Optional[str] = None,
    limit: int = 50,
    db_path: Optional[str] = None,
) -> Tuple[int, List[Dict[str, Any]]]:
    """全局 SSE 流首帧快照：``(cursor, tasks)`` 在同一读事务内一次取齐。

    旧实现分两步调 ``latest_global_event_id()`` 与 ``list_jobs()``，两个独立读
    事务之间插入的新任务会让 snapshot 的 cursor 晚于 tasks 内容（重连按
    ``Last-Event-ID`` 续传时正好跳过这批事件）。现在同一个 ``with factory()``
    读事务里先取 ``max(JobEvent.id)``，再按 ``list_jobs`` 完全相同的
    ``project_key`` 口径取最新任务列表，消除竞态窗口。
    """
    init_db(db_path)
    factory = get_session_factory(db_path or get_default_db_path())
    with factory() as session:
        cursor = int(session.scalar(select(func.max(JobEvent.id))) or 0)
        query = select(Job).order_by(Job.created_at.desc()).limit(max(1, int(limit)))
        if project:
            # 与 list_jobs / list_global_task_events 同一单口径（project_key 归一）。
            query = query.where(Job.project == project_key(project))
        jobs = session.scalars(query).all()
        return cursor, [_as_dict(job) for job in jobs]


# ---------------------------------------------------------------------------
# Worker liveness
# ---------------------------------------------------------------------------


def upsert_worker_heartbeat(
    worker_id: str,
    *,
    pid: int = 0,
    hostname: str = "",
    concurrency: int = 1,
    active_count: int = 0,
    db_path: Optional[str] = None,
) -> None:
    init_db(db_path)
    now = time.time()
    factory = get_session_factory(db_path or get_default_db_path())
    with factory() as session, session.begin():
        session.merge(
            WorkerHeartbeat(
                worker_id=worker_id,
                pid=int(pid),
                hostname=hostname[:200],
                concurrency=int(concurrency),
                active_count=int(active_count),
                last_seen_at=now,
            )
        )


def workers_online(window_sec: float = 15.0, db_path: Optional[str] = None) -> List[Dict[str, Any]]:
    init_db(db_path)
    now = time.time()
    factory = get_session_factory(db_path or get_default_db_path())
    with factory() as session:
        rows = session.scalars(
            select(WorkerHeartbeat)
            .where(WorkerHeartbeat.last_seen_at >= now - window_sec)
            .order_by(WorkerHeartbeat.last_seen_at.desc())
        ).all()
        return [
            {
                "worker_id": row.worker_id,
                "pid": row.pid,
                "hostname": row.hostname,
                "concurrency": row.concurrency,
                "active_count": row.active_count,
                "last_seen_at": row.last_seen_at,
            }
            for row in rows
        ]


def schema_metadata() -> Base.metadata:
    return Base.metadata
