"""add phase three detection fields

Revision ID: b36a7f2c910e
Revises: 855f88866511
Create Date: 2026-07-24 12:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "b36a7f2c910e"
down_revision: str | None = "855f88866511"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Add import batch identity and explainable, database-backed incident deduplication."""
    op.add_column("seller_snapshots", sa.Column("import_batch_id", sa.String(64), nullable=True))
    op.create_index(
        "ix_seller_snapshots_batch_product",
        "seller_snapshots",
        ["import_batch_id", "product_id"],
        unique=False,
    )

    op.add_column(
        "incidents",
        sa.Column("risk_factors_json", sa.JSON(), server_default="{}", nullable=False),
    )
    op.add_column(
        "incidents",
        sa.Column("deduplication_key", sa.String(128), nullable=True),
    )
    op.add_column(
        "incidents",
        sa.Column("occurrence_count", sa.Integer(), server_default="1", nullable=False),
    )
    op.execute(
        sa.text(
            "UPDATE incidents "
            "SET deduplication_key = 'legacy:' || CAST(id AS VARCHAR) "
            "WHERE deduplication_key IS NULL"
        )
    )
    with op.batch_alter_table("incidents") as batch_op:
        batch_op.alter_column(
            "deduplication_key",
            existing_type=sa.String(128),
            nullable=False,
        )
    op.drop_index("ix_incidents_deduplication", table_name="incidents")
    op.create_index(
        "ix_incidents_dedup_lookup",
        "incidents",
        ["product_id", "seller_id", "incident_type", "last_detected_at"],
        unique=False,
    )
    op.create_index(
        "uq_incidents_deduplication_key",
        "incidents",
        ["deduplication_key"],
        unique=True,
    )


def downgrade() -> None:
    """Remove only phase-three fields and restore the phase-two lookup index."""
    op.drop_index("uq_incidents_deduplication_key", table_name="incidents")
    op.drop_index("ix_incidents_dedup_lookup", table_name="incidents")
    op.create_index(
        "ix_incidents_deduplication",
        "incidents",
        ["product_id", "seller_id", "incident_type", "last_detected_at"],
        unique=False,
    )
    with op.batch_alter_table("incidents") as batch_op:
        batch_op.drop_column("occurrence_count")
        batch_op.drop_column("deduplication_key")
        batch_op.drop_column("risk_factors_json")

    op.drop_index("ix_seller_snapshots_batch_product", table_name="seller_snapshots")
    with op.batch_alter_table("seller_snapshots") as batch_op:
        batch_op.drop_column("import_batch_id")
