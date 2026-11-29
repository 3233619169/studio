# -*- coding: utf-8 -*-
"""SQLAlchemy ORM models for the studio job ledger.

The tables intentionally keep the historical ``jobs`` / ``job_events`` column
names and SQLite representations.  JSON payloads are stored as TEXT so an
existing database can be opened by SQLAlchemy without a data rewrite; the
repository layer remains responsible for encode/decode.
"""

from __future__ import annotations

from typing import Optional

from sqlalchemy import Boolean, Float, ForeignKey, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class Base(DeclarativeBase):
    pass


class Job(Base):
    __tablename__ = "jobs"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    type: Mapped[str] = mapped_column(String, nullable=False)
    project: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    ep: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    segment_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    status: Mapped[str] = mapped_column(String, nullable=False, default="queued", index=True)
    progress: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    message: Mapped[Optional[str]] = mapped_column(Text, nullable=True, default="")
    idempotency_key: Mapped[Optional[str]] = mapped_column(String, nullable=True, unique=True)
    payload: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    result: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    error: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_at: Mapped[float] = mapped_column(Float, nullable=False)
    updated_at: Mapped[float] = mapped_column(Float, nullable=False)

    # Worker lease metadata.  A queued/running job can only be executed by the
    # worker that currently owns a non-expired lease.
    lease_owner: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    lease_expires_at: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    # Monotonic generation of the lease, independent from retry budgeting.  Every
    # claim increments it; reusing a worker_id must never revive an old fence.
    lease_epoch: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    cancel_requested: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    # Durable-submit metadata (additive, backward compatible).
    # - client_request_id: browser-generated UUID used for submit idempotency and
    #   precise cancellation (``POST /api/llm/cancel`` before the job exists).
    # - active_dedupe_key: mutual-exclusion key so two tabs / double clicks on the
    #   same project+stage reuse one running job instead of paying twice.
    # - max_attempts: paid AI jobs pass 1, so an expired lease is never re-run.
    # - kind: worker scheduling pool (llm / image / video / default).
    client_request_id: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    active_dedupe_key: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    max_attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=3)
    kind: Mapped[str] = mapped_column(String, nullable=False, default="default")

    events: Mapped[list["JobEvent"]] = relationship(
        back_populates="job",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )

    __table_args__ = (
        Index("idx_jobs_project_status", "project", "status"),
        Index("idx_jobs_type_status", "type", "status"),
        Index("idx_jobs_ep", "project", "ep"),
        Index("idx_jobs_created_at", "created_at"),
        Index("idx_jobs_lease", "status", "lease_expires_at"),
        Index("idx_jobs_kind_status", "kind", "status"),
    )


class ExternalCall(Base):
    """Durable side-effect ledger for one paid provider operation.

    ``request_id`` is the local reconciliation identity.  It is deliberately not
    presented as a provider idempotency key: OpenAI-compatible image/LLM APIs do
    not all honour one.  ``dispatched`` and ``unknown`` are therefore terminal for
    automatic replay even when the job still has retry budget.
    """

    __tablename__ = "external_calls"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    job_id: Mapped[str] = mapped_column(
        String, ForeignKey("jobs.id", ondelete="CASCADE"), nullable=False
    )
    call_key: Mapped[str] = mapped_column(String, nullable=False)
    request_id: Mapped[str] = mapped_column(String, nullable=False)
    status: Mapped[str] = mapped_column(String, nullable=False, default="dispatched", index=True)
    lease_owner: Mapped[str] = mapped_column(String, nullable=False)
    lease_epoch: Mapped[int] = mapped_column(Integer, nullable=False)
    result: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    error: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_at: Mapped[float] = mapped_column(Float, nullable=False)
    updated_at: Mapped[float] = mapped_column(Float, nullable=False)
    completed_at: Mapped[Optional[float]] = mapped_column(Float, nullable=True)

    __table_args__ = (
        UniqueConstraint("job_id", "call_key", name="uq_external_calls_job_key"),
        Index("idx_external_calls_job_status", "job_id", "status"),
    )


class JobEvent(Base):
    __tablename__ = "job_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    job_id: Mapped[str] = mapped_column(
        String, ForeignKey("jobs.id", ondelete="CASCADE"), nullable=False
    )
    event_type: Mapped[str] = mapped_column(String, nullable=False)
    message: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    data: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_at: Mapped[float] = mapped_column(Float, nullable=False)

    job: Mapped[Job] = relationship(back_populates="events")

    __table_args__ = (Index("idx_job_events_job_id", "job_id", "id"),)


class PendingCancel(Base):
    """Cancellation that arrived before the job row existed (cancel-before-register).

    A stop click can race the submit POST: the browser sends ``/api/llm/cancel``
    with a ``client_request_id`` while the job is still being validated.  Instead
    of pretending the cancel succeeded, we park the intent here and consume it
    when the matching job is inserted.
    """

    __tablename__ = "pending_cancels"

    request_id: Mapped[str] = mapped_column(String, primary_key=True)
    reason: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_at: Mapped[float] = mapped_column(Float, nullable=False)
    expires_at: Mapped[float] = mapped_column(Float, nullable=False, index=True)


class WorkerHeartbeat(Base):
    """Liveness row for an out-of-process worker.

    The API cannot answer "is a worker actually consuming the queue?" otherwise,
    which is exactly the silent-dead-queue failure mode users hit when the
    ``start_worker`` process was never started.
    """

    __tablename__ = "worker_heartbeats"

    worker_id: Mapped[str] = mapped_column(String, primary_key=True)
    pid: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    hostname: Mapped[str] = mapped_column(String, nullable=False, default="")
    concurrency: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    active_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    last_seen_at: Mapped[float] = mapped_column(Float, nullable=False, index=True)
