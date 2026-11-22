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
import time
import uuid
from contextlib import contextmanager
from typing import Any, Dict, Iterator, List, Optional, Tuple

from sqlalchemy import delete, func, inspect, literal, or_, select, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from server.db.models import Base, Job, JobEvent
from server.db.session import create_all, get_session_factory, get_sync_engine
from server.state import get_workspace_root

_DEFAULT_DB_REL_PATH = os.path.join(".studio", "studio.db")


def get_default_db_path() -> str:
    """Return the global database path, creating its parent directory."""
    ws = get_workspace_root()
    db_path = os.path.join(ws, _DEFAULT_DB_REL_PATH)
    os.makedirs(os.path.dirname(db_path), exist_ok=True)
    return db_path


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
    "attempts": "INTEGER NOT NULL DEFAULT 0",
    "cancel_requested": "BOOLEAN NOT NULL DEFAULT 0",
}


def init_db(db_path: Optional[str] = None) -> None:
    """Create tables and self-heal a pre-lease database.

    Production upgrades should use ``alembic upgrade head``; this helper keeps
    an existing single-user database usable when the app starts before the
    migration is run.  It only adds the additive lease columns, never drops.
    """
    path = db_path or get_default_db_path()
    create_all(path)
    engine = get_sync_engine(path)
    inspector = inspect(engine)
    if not inspector.has_table("jobs"):
        return
    existing = {column["name"] for column in inspector.get_columns("jobs")}
    missing = [name for name in _LEASE_COLUMNS if name not in existing]
    if not missing:
        return
    with engine.begin() as connection:
        for name in missing:
            definition = _LEASE_COLUMNS[name]
            connection.execute(text(f"ALTER TABLE jobs ADD COLUMN {name} {definition}"))
        indexes = {index["name"] for index in inspector.get_indexes("jobs")}
        if "idx_jobs_lease" not in indexes:
            connection.execute(
                text("CREATE INDEX IF NOT EXISTS idx_jobs_lease ON jobs (status, lease_expires_at)")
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


def generate_job_id(prefix: str = "job") -> str:
    ts = int(time.time() * 1000)
    return f"{prefix}_{ts}_{uuid.uuid4().hex[:8]}"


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
    init_db(db_path)
    now = time.time()
    factory = get_session_factory(db_path or get_default_db_path())

    if idempotency_key:
        with factory() as session:
            existing = session.scalar(select(Job).where(Job.idempotency_key == idempotency_key))
            if existing:
                return _as_dict(existing)

    job_id = generate_job_id(job_type)
    try:
        with factory() as session, session.begin():
            job = Job(
                id=job_id,
                type=job_type,
                project=project,
                ep=ep,
                segment_id=segment_id,
                status="queued",
                progress=0.0,
                message=message,
                idempotency_key=idempotency_key,
                payload=_json_dump(payload or {}),
                created_at=now,
                updated_at=now,
                attempts=0,
                cancel_requested=False,
            )
            session.add(job)
            _add_event(session, job_id, "status", message, {"status": "queued"}, now)
        with factory() as session:
            created = session.get(Job, job_id)
            return _as_dict(created) if created else {}
    except IntegrityError:
        # Race on the idempotency key: return the winner's row.
        if idempotency_key:
            with factory() as session:
                existing = session.scalar(select(Job).where(Job.idempotency_key == idempotency_key))
                if existing:
                    return _as_dict(existing)
        raise


def update_job_progress(
    job_id: str,
    progress: float,
    message: Optional[str] = None,
    db_path: Optional[str] = None,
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
        _add_event(session, job_id, "progress", message, {"progress": clamped}, now)
    return True


def heartbeat_job(
    job_id: str,
    message: Optional[str] = None,
    db_path: Optional[str] = None,
) -> bool:
    now = time.time()
    factory = get_session_factory(db_path or get_default_db_path())
    with factory() as session, session.begin():
        result = session.execute(
            update(Job)
            .where(Job.id == job_id, Job.status.in_(("queued", "running")))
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
) -> bool:
    now = time.time()
    factory = get_session_factory(db_path or get_default_db_path())
    values: Dict[str, Any] = {
        "status": status,
        "message": message,
        "updated_at": now,
        "lease_owner": None,
        "lease_expires_at": None,
    }
    if result is not None:
        values["progress"] = 1.0
        values["result"] = _json_dump(result)
    if error is not None:
        values["error"] = error
    with factory() as session, session.begin():
        job = session.get(Job, job_id)
        if not job or job.status not in ("queued", "running"):
            return False
        for key, value in values.items():
            setattr(job, key, value)
        event_data = {"error": error} if error is not None else (result or {})
        _add_event(session, job_id, event_type, message, event_data, now)
    return True


def complete_job(
    job_id: str,
    result: Optional[Dict[str, Any]] = None,
    message: str = "任务已完成",
    db_path: Optional[str] = None,
) -> bool:
    return _finish(
        job_id,
        "done",
        message,
        result=result or {},
        event_type="done",
        db_path=db_path,
    )


def fail_job(
    job_id: str,
    error: str,
    message: str = "任务执行失败",
    db_path: Optional[str] = None,
) -> bool:
    return _finish(
        job_id,
        "failed",
        message,
        error=error,
        event_type="error",
        db_path=db_path,
    )


def cancel_job_record(
    job_id: str,
    message: str = "任务已取消",
    db_path: Optional[str] = None,
) -> bool:
    now = time.time()
    factory = get_session_factory(db_path or get_default_db_path())
    with factory() as session, session.begin():
        result = session.execute(
            update(Job)
            .where(Job.id == job_id, Job.status.in_(("queued", "running")))
            .values(
                status="cancelled",
                message=message,
                updated_at=now,
                cancel_requested=True,
                lease_owner=None,
                lease_expires_at=None,
            )
        )
        if not result.rowcount:
            return False
        _add_event(
            session, job_id, "status", message, {"status": "cancelled"}, now
        )
    return True


def get_job(job_id: str, db_path: Optional[str] = None) -> Optional[Dict[str, Any]]:
    init_db(db_path)
    factory = get_session_factory(db_path or get_default_db_path())
    with factory() as session:
        job = session.get(Job, job_id)
        return _as_dict(job) if job else None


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
        p_clean = project.strip().replace("\\", "/").rstrip("/").split("/")[-1]
        clauses.append(
            or_(
                Job.project == project,
                Job.project.like(f"%{project}%"),
                Job.project.like(f"%/{p_clean}"),
                literal(project).like(func.concat("%", Job.project, "%")),
            )
        )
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


def claim_job(
    worker_id: str,
    lease_seconds: float = 60.0,
    db_path: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    """Atomically claim one runnable job.

    A worker may take a ``queued`` job, or a ``running`` job whose previous
    lease expired (crash recovery).  Cancelled jobs are never claimed.
    """
    init_db(db_path)
    now = time.time()
    factory = get_session_factory(db_path or get_default_db_path())
    with factory() as session, session.begin():
        candidate = session.scalar(
            select(Job.id)
            .where(
                Job.cancel_requested.is_(False),
                or_(
                    Job.status == "queued",
                    (Job.status == "running") & (Job.lease_expires_at.is_(None) | (Job.lease_expires_at < now)),
                ),
            )
            .order_by(Job.created_at.asc())
            .limit(1)
        )
        if not candidate:
            return None
        result = session.execute(
            update(Job)
            .where(
                Job.id == candidate,
                Job.cancel_requested.is_(False),
                or_(
                    Job.status == "queued",
                    (Job.status == "running") & (Job.lease_expires_at.is_(None) | (Job.lease_expires_at < now)),
                ),
            )
            .values(
                status="running",
                lease_owner=worker_id,
                lease_expires_at=now + lease_seconds,
                attempts=Job.attempts + 1,
                updated_at=now,
                message="任务执行中...",
            )
        )
        if not result.rowcount:
            return None
        job = session.get(Job, candidate)
        _add_event(session, candidate, "status", "任务执行中...", {"status": "running", "worker": worker_id}, now)
        return _as_dict(job) if job else None


def heartbeat_lease(
    job_id: str,
    worker_id: str,
    lease_seconds: float = 60.0,
    db_path: Optional[str] = None,
) -> bool:
    now = time.time()
    factory = get_session_factory(db_path or get_default_db_path())
    with factory() as session, session.begin():
        result = session.execute(
            update(Job)
            .where(Job.id == job_id, Job.lease_owner == worker_id, Job.status == "running")
            .values(lease_expires_at=now + lease_seconds, updated_at=now)
        )
        return bool(result.rowcount)


def release_lease(
    job_id: str,
    worker_id: str,
    *,
    requeue: bool = True,
    db_path: Optional[str] = None,
) -> bool:
    """Release a lease after a worker crashes or stops mid-job."""
    now = time.time()
    factory = get_session_factory(db_path or get_default_db_path())
    with factory() as session, session.begin():
        job = session.get(Job, job_id)
        if not job or job.lease_owner != worker_id:
            return False
        job.lease_owner = None
        job.lease_expires_at = None
        if requeue and job.status == "running" and not job.cancel_requested:
            job.status = "queued"
            job.message = "任务已重新排队"
        job.updated_at = now
    return True


def is_cancel_requested(job_id: str, db_path: Optional[str] = None) -> bool:
    factory = get_session_factory(db_path or get_default_db_path())
    with factory() as session:
        value = session.scalar(select(Job.cancel_requested).where(Job.id == job_id))
        return bool(value)


def schema_metadata() -> Base.metadata:
    return Base.metadata
