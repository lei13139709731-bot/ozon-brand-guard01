"""add Ozon synchronization run history

Revision ID: e71f0c2d9a84
Revises: d0f6a4c8b321
Create Date: 2026-07-29 12:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "e71f0c2d9a84"
down_revision: str | None = "d0f6a4c8b321"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SYNC_TYPES = ("products", "prices", "stocks", "full")
_SYNC_STATUSES = ("pending", "running", "completed", "partial", "failed", "skipped")


def upgrade() -> None:
    """Create credential-free summaries for bounded, read-only Ozon synchronization."""
    op.create_table(
        "ozon_sync_runs",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column(
            "sync_type",
            sa.Enum(*_SYNC_TYPES, name="ozon_sync_type", native_enum=False),
            nullable=False,
        ),
        sa.Column(
            "status",
            sa.Enum(*_SYNC_STATUSES, name="ozon_sync_status", native_enum=False),
            nullable=False,
        ),
        sa.Column("dry_run", sa.Boolean(), nullable=False),
        sa.Column("network_mode", sa.String(length=32), nullable=False),
        sa.Column("endpoint_name", sa.String(length=255), nullable=False),
        sa.Column("endpoint_version", sa.String(length=64), nullable=False),
        sa.Column("endpoint_verified", sa.Boolean(), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True)),
        sa.Column("finished_at", sa.DateTime(timezone=True)),
        sa.Column("pages_processed", sa.Integer(), nullable=False),
        sa.Column("records_received", sa.Integer(), nullable=False),
        sa.Column("records_created", sa.Integer(), nullable=False),
        sa.Column("records_updated", sa.Integer(), nullable=False),
        sa.Column("records_skipped", sa.Integer(), nullable=False),
        sa.Column("records_failed", sa.Integer(), nullable=False),
        sa.Column("error_summary_json", sa.JSON(), nullable=False),
        sa.Column("checkpoint_json", sa.JSON(), nullable=False),
        sa.Column("request_id", sa.String(length=128), nullable=False),
        sa.Column("triggered_by", sa.String(length=255), nullable=False),
        sa.Column("idempotency_key", sa.String(length=128), nullable=False),
        sa.Column("request_fingerprint", sa.String(length=64), nullable=False),
        sa.Column("active_lock_key", sa.String(length=32)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_ozon_sync_runs"),
    )
    op.create_index(
        "ix_ozon_sync_runs_type_created",
        "ozon_sync_runs",
        ["sync_type", "created_at"],
        unique=False,
    )
    op.create_index(
        "ix_ozon_sync_runs_status",
        "ozon_sync_runs",
        ["status"],
        unique=False,
    )
    op.create_index(
        "uq_ozon_sync_runs_type_idempotency",
        "ozon_sync_runs",
        ["sync_type", "idempotency_key"],
        unique=True,
    )
    op.create_index(
        "uq_ozon_sync_runs_active_lock",
        "ozon_sync_runs",
        ["active_lock_key"],
        unique=True,
    )


def downgrade() -> None:
    """Remove only the seventh-stage synchronization history."""
    op.drop_index("uq_ozon_sync_runs_active_lock", table_name="ozon_sync_runs")
    op.drop_index("uq_ozon_sync_runs_type_idempotency", table_name="ozon_sync_runs")
    op.drop_index("ix_ozon_sync_runs_status", table_name="ozon_sync_runs")
    op.drop_index("ix_ozon_sync_runs_type_created", table_name="ozon_sync_runs")
    op.drop_table("ozon_sync_runs")
