"""durable SSE job ledger: request ids, active dedupe, pools, cancel buffer

Revision ID: 0002_jobs_durable_sse
Revises: 0001_jobs_lease
Create Date: 2026-11-27
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0002_jobs_durable_sse"
down_revision: Union[str, None] = "0001_jobs_lease"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_NEW_COLUMNS = (
    ("client_request_id", sa.Column("client_request_id", sa.String(), nullable=True)),
    ("active_dedupe_key", sa.Column("active_dedupe_key", sa.String(), nullable=True)),
    (
        "max_attempts",
        sa.Column("max_attempts", sa.Integer(), nullable=False, server_default="3"),
    ),
    (
        "kind",
        sa.Column("kind", sa.String(), nullable=False, server_default="default"),
    ),
)


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if not inspector.has_table("jobs"):
        return

    existing = {column["name"] for column in inspector.get_columns("jobs")}
    with op.batch_alter_table("jobs") as batch:
        for name, column in _NEW_COLUMNS:
            if name not in existing:
                batch.add_column(column)

    op.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS ix_jobs_client_request_id "
        "ON jobs (client_request_id) WHERE client_request_id IS NOT NULL"
    )
    op.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS ix_jobs_active_dedupe "
        "ON jobs (active_dedupe_key) "
        "WHERE active_dedupe_key IS NOT NULL AND status IN ('queued', 'running')"
    )
    existing_indexes = {index["name"] for index in sa.inspect(bind).get_indexes("jobs")}
    if "idx_jobs_kind_status" not in existing_indexes:
        op.create_index("idx_jobs_kind_status", "jobs", ["kind", "status"])

    if sa.inspect(bind).has_table("job_events"):
        op.execute(
            "CREATE INDEX IF NOT EXISTS ix_job_events_id_job ON job_events (id, job_id)"
        )

    if not sa.inspect(bind).has_table("pending_cancels"):
        op.create_table(
            "pending_cancels",
            sa.Column("request_id", sa.String(), primary_key=True),
            sa.Column("reason", sa.Text(), nullable=True),
            sa.Column("created_at", sa.Float(), nullable=False),
            sa.Column("expires_at", sa.Float(), nullable=False),
        )
        op.create_index("ix_pending_cancels_expires_at", "pending_cancels", ["expires_at"])

    if not sa.inspect(bind).has_table("worker_heartbeats"):
        op.create_table(
            "worker_heartbeats",
            sa.Column("worker_id", sa.String(), primary_key=True),
            sa.Column("pid", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("hostname", sa.String(), nullable=False, server_default=""),
            sa.Column("concurrency", sa.Integer(), nullable=False, server_default="1"),
            sa.Column("active_count", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("last_seen_at", sa.Float(), nullable=False),
        )
        op.create_index(
            "ix_worker_heartbeats_last_seen_at", "worker_heartbeats", ["last_seen_at"]
        )


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    for table in ("pending_cancels", "worker_heartbeats"):
        if inspector.has_table(table):
            op.drop_table(table)
    if inspector.has_table("jobs"):
        op.execute("DROP INDEX IF EXISTS ix_jobs_active_dedupe")
        op.execute("DROP INDEX IF EXISTS ix_jobs_client_request_id")
        existing_indexes = {index["name"] for index in sa.inspect(bind).get_indexes("jobs")}
        if "idx_jobs_kind_status" in existing_indexes:
            op.drop_index("idx_jobs_kind_status", table_name="jobs")
        existing = {column["name"] for column in sa.inspect(bind).get_columns("jobs")}
        with op.batch_alter_table("jobs") as batch:
            for name, _column in reversed(_NEW_COLUMNS):
                if name in existing:
                    batch.drop_column(name)
