"""add monotonic lease fencing and durable external-call outcomes

Revision ID: 0003_jobs_lease_fencing
Revises: 0002_jobs_durable_sse
Create Date: 2026-11-29
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0003_jobs_lease_fencing"
down_revision: Union[str, None] = "0002_jobs_durable_sse"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if not inspector.has_table("jobs"):
        return

    existing = {column["name"] for column in inspector.get_columns("jobs")}
    if "lease_epoch" not in existing:
        with op.batch_alter_table("jobs") as batch:
            batch.add_column(
                sa.Column("lease_epoch", sa.Integer(), nullable=False, server_default="0")
            )

    if not inspector.has_table("external_calls"):
        op.create_table(
            "external_calls",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("job_id", sa.String(), sa.ForeignKey("jobs.id", ondelete="CASCADE"), nullable=False),
            sa.Column("call_key", sa.String(), nullable=False),
            sa.Column("request_id", sa.String(), nullable=False),
            sa.Column("status", sa.String(), nullable=False),
            sa.Column("lease_owner", sa.String(), nullable=False),
            sa.Column("lease_epoch", sa.Integer(), nullable=False),
            sa.Column("result", sa.Text(), nullable=True),
            sa.Column("error", sa.Text(), nullable=True),
            sa.Column("created_at", sa.Float(), nullable=False),
            sa.Column("updated_at", sa.Float(), nullable=False),
            sa.Column("completed_at", sa.Float(), nullable=True),
            sa.UniqueConstraint("job_id", "call_key", name="uq_external_calls_job_key"),
        )
        op.create_index("ix_external_calls_status", "external_calls", ["status"])
        op.create_index("idx_external_calls_job_status", "external_calls", ["job_id", "status"])


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if inspector.has_table("external_calls"):
        op.drop_table("external_calls")
    if inspector.has_table("jobs"):
        existing = {column["name"] for column in inspector.get_columns("jobs")}
        if "lease_epoch" in existing:
            with op.batch_alter_table("jobs") as batch:
                batch.drop_column("lease_epoch")
