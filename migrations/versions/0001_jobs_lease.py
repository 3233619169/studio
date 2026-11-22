"""initial job ledger with worker leases

Revision ID: 0001_jobs_lease
Revises:
Create Date: 2026-11-22
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0001_jobs_lease"
down_revision: Union[str, None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _columns(bind, table: str) -> set[str]:
    return {column["name"] for column in sa.inspect(bind).get_columns(table)}


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)

    if not inspector.has_table("jobs"):
        op.create_table(
            "jobs",
            sa.Column("id", sa.String(), primary_key=True),
            sa.Column("type", sa.String(), nullable=False),
            sa.Column("project", sa.String(), nullable=True),
            sa.Column("ep", sa.Integer(), nullable=True),
            sa.Column("segment_id", sa.Integer(), nullable=True),
            sa.Column("status", sa.String(), nullable=False, server_default="queued"),
            sa.Column("progress", sa.Float(), nullable=False, server_default="0"),
            sa.Column("message", sa.Text(), nullable=True, server_default=""),
            sa.Column("idempotency_key", sa.String(), nullable=True, unique=True),
            sa.Column("payload", sa.Text(), nullable=True),
            sa.Column("result", sa.Text(), nullable=True),
            sa.Column("error", sa.Text(), nullable=True),
            sa.Column("created_at", sa.Float(), nullable=False),
            sa.Column("updated_at", sa.Float(), nullable=False),
            sa.Column("lease_owner", sa.String(), nullable=True),
            sa.Column("lease_expires_at", sa.Float(), nullable=True),
            sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("cancel_requested", sa.Boolean(), nullable=False, server_default=sa.false()),
        )
        op.create_index("idx_jobs_project_status", "jobs", ["project", "status"])
        op.create_index("idx_jobs_type_status", "jobs", ["type", "status"])
        op.create_index("idx_jobs_ep", "jobs", ["project", "ep"])
        op.create_index("idx_jobs_created_at", "jobs", ["created_at"])
        op.create_index("idx_jobs_lease", "jobs", ["status", "lease_expires_at"])
    else:
        existing = _columns(bind, "jobs")
        with op.batch_alter_table("jobs") as batch:
            if "lease_owner" not in existing:
                batch.add_column(sa.Column("lease_owner", sa.String(), nullable=True))
            if "lease_expires_at" not in existing:
                batch.add_column(sa.Column("lease_expires_at", sa.Float(), nullable=True))
            if "attempts" not in existing:
                batch.add_column(sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"))
            if "cancel_requested" not in existing:
                batch.add_column(sa.Column("cancel_requested", sa.Boolean(), nullable=False, server_default=sa.false()))
        indexes = {index["name"] for index in sa.inspect(bind).get_indexes("jobs")}
        if "idx_jobs_lease" not in indexes:
            op.create_index("idx_jobs_lease", "jobs", ["status", "lease_expires_at"])

    if not sa.inspect(bind).has_table("job_events"):
        op.create_table(
            "job_events",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("job_id", sa.String(), sa.ForeignKey("jobs.id", ondelete="CASCADE"), nullable=False),
            sa.Column("event_type", sa.String(), nullable=False),
            sa.Column("message", sa.Text(), nullable=True),
            sa.Column("data", sa.Text(), nullable=True),
            sa.Column("created_at", sa.Float(), nullable=False),
        )
        op.create_index("idx_job_events_job_id", "job_events", ["job_id", "id"])


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if inspector.has_table("jobs"):
        existing = _columns(bind, "jobs")
        with op.batch_alter_table("jobs") as batch:
            for column in ("cancel_requested", "attempts", "lease_expires_at", "lease_owner"):
                if column in existing:
                    batch.drop_column(column)
        indexes = {index["name"] for index in sa.inspect(bind).get_indexes("jobs")}
        if "idx_jobs_lease" in indexes:
            op.drop_index("idx_jobs_lease", table_name="jobs")
