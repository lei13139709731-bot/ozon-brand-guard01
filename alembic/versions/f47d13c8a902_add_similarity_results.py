"""add similarity results

Revision ID: f47d13c8a902
Revises: b36a7f2c910e
Create Date: 2026-07-24 16:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "f47d13c8a902"
down_revision: str | None = "b36a7f2c910e"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Create stable similarity result storage and product comparison text."""
    op.add_column("products", sa.Column("description", sa.Text(), nullable=True))
    op.create_table(
        "similarity_results",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("product_id", sa.Integer(), nullable=False),
        sa.Column("seller_snapshot_id", sa.Integer(), nullable=False),
        sa.Column(
            "comparison_type",
            sa.Enum(
                "image_phash",
                "image_dhash",
                "image_ahash",
                "title_similarity",
                "description_similarity",
                "brand_similarity",
                name="comparison_type",
                native_enum=False,
            ),
            nullable=False,
        ),
        sa.Column("source_reference", sa.String(length=255), nullable=False),
        sa.Column("target_reference", sa.String(length=255), nullable=False),
        sa.Column("algorithm", sa.String(length=64), nullable=False),
        sa.Column("algorithm_version", sa.String(length=32), nullable=False),
        sa.Column("similarity_score", sa.Numeric(precision=7, scale=6), nullable=True),
        sa.Column("threshold", sa.Numeric(precision=7, scale=6), nullable=False),
        sa.Column("matched", sa.Boolean(), nullable=False),
        sa.Column(
            "confidence",
            sa.Enum(
                "low",
                "medium",
                "high",
                name="similarity_confidence",
                native_enum=False,
            ),
            nullable=False,
        ),
        sa.Column("source_hash", sa.String(length=64), nullable=True),
        sa.Column("target_hash", sa.String(length=64), nullable=True),
        sa.Column("normalized_source_text", sa.Text(), nullable=True),
        sa.Column("normalized_target_text", sa.Text(), nullable=True),
        sa.Column("metadata_json", sa.JSON(), server_default="{}", nullable=False),
        sa.Column("error_code", sa.String(length=64), nullable=True),
        sa.Column("error_message", sa.String(length=512), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "similarity_score IS NULL OR "
            "(similarity_score >= 0 AND similarity_score <= 1)",
            name=op.f("ck_similarity_results_similarity_score_range"),
        ),
        sa.CheckConstraint(
            "threshold >= 0 AND threshold <= 1",
            name=op.f("ck_similarity_results_threshold_range"),
        ),
        sa.ForeignKeyConstraint(
            ["product_id"],
            ["products.id"],
            name=op.f("fk_similarity_results_product_id_products"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["seller_snapshot_id"],
            ["seller_snapshots.id"],
            name=op.f("fk_similarity_results_seller_snapshot_id_seller_snapshots"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_similarity_results")),
        sa.UniqueConstraint(
            "seller_snapshot_id",
            "comparison_type",
            "algorithm",
            "algorithm_version",
            name=op.f("uq_similarity_results_snapshot_algorithm_version"),
        ),
    )
    op.create_index(
        "ix_similarity_results_product_id",
        "similarity_results",
        ["product_id"],
        unique=False,
    )
    op.create_index(
        "ix_similarity_results_snapshot_id",
        "similarity_results",
        ["seller_snapshot_id"],
        unique=False,
    )
    op.create_index(
        "ix_similarity_results_comparison_type",
        "similarity_results",
        ["comparison_type"],
        unique=False,
    )


def downgrade() -> None:
    """Remove only phase-four similarity data structures."""
    op.drop_index(
        "ix_similarity_results_comparison_type",
        table_name="similarity_results",
    )
    op.drop_index("ix_similarity_results_snapshot_id", table_name="similarity_results")
    op.drop_index("ix_similarity_results_product_id", table_name="similarity_results")
    op.drop_table("similarity_results")
    with op.batch_alter_table("products") as batch_op:
        batch_op.drop_column("description")
