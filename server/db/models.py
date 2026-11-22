# -*- coding: utf-8 -*-
"""SQLAlchemy ORM models for the studio job ledger.

The tables intentionally keep the historical ``jobs`` / ``job_events`` column
names and SQLite representations.  JSON payloads are stored as TEXT so an
existing database can be opened by SQLAlchemy without a data rewrite; the
repository layer remains responsible for encode/decode.
"""

from __future__ import annotations

from typing import Optional

from sqlalchemy import Boolean, Float, ForeignKey, Index, Integer, String, Text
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
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    cancel_requested: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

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
