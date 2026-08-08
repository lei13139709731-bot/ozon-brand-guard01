"""complete evidence storage

Revision ID: a92c4d7e510f
Revises: f47d13c8a902
Create Date: 2026-07-24 18:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "a92c4d7e510f"
down_revision: str | None = "f47d13c8a902"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_OLD_EVIDENCE_TYPES = (
    "screenshot",
    "original_image",
    "suspected_image",
    "comparison_image",
    "html_report",
    "pdf_report",
    "json_snapshot",
    "text_comparison",
    "document",
)
_NEW_EVIDENCE_TYPES = (
    "screenshot",
    "original_image",
    "suspected_image",
    "comparison_image",
    "similarity_summary",
    "html_report",
    "pdf_report",
    "json_snapshot",
    "text_comparison",
    "appeal_draft",
    "document",
)


def upgrade() -> None:
    """Add immutable evidence links and verified file metadata."""
    with op.batch_alter_table("evidence") as batch_op:
        batch_op.alter_column(
            "evidence_type",
            existing_type=sa.Enum(
                *_OLD_EVIDENCE_TYPES,
                name="evidence_type",
                native_enum=False,
            ),
            type_=sa.Enum(
                *_NEW_EVIDENCE_TYPES,
                name="evidence_type",
                native_enum=False,
            ),
            existing_nullable=False,
        )
        batch_op.drop_constraint(
            "fk_evidence_incident_id_incidents",
            type_="foreignkey",
        )
        batch_op.create_foreign_key(
            "fk_evidence_incident_id_incidents",
            "incidents",
            ["incident_id"],
            ["id"],
            ondelete="RESTRICT",
        )
        batch_op.add_column(sa.Column("seller_snapshot_id", sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column("similarity_result_id", sa.Integer(), nullable=True))
        batch_op.add_column(
            sa.Column(
                "mime_type",
                sa.String(length=127),
                server_default="application/octet-stream",
                nullable=False,
            )
        )
        batch_op.add_column(
            sa.Column("file_size", sa.Integer(), server_default="0", nullable=False)
        )
        batch_op.add_column(
            sa.Column(
                "updated_at",
                sa.DateTime(timezone=True),
                server_default=sa.func.now(),
                nullable=False,
            )
        )
        batch_op.create_foreign_key(
            "fk_evidence_seller_snapshot_id_seller_snapshots",
            "seller_snapshots",
            ["seller_snapshot_id"],
            ["id"],
            ondelete="SET NULL",
        )
        batch_op.create_foreign_key(
            "fk_evidence_similarity_result_id_similarity_results",
            "similarity_results",
            ["similarity_result_id"],
            ["id"],
            ondelete="SET NULL",
        )
        batch_op.create_check_constraint(
            "ck_evidence_file_size_nonnegative",
            "file_size >= 0",
        )

    op.create_index("ix_evidence_incident_id", "evidence", ["incident_id"], unique=False)
    op.create_index(
        "ix_evidence_seller_snapshot_id",
        "evidence",
        ["seller_snapshot_id"],
        unique=False,
    )
    op.create_index(
        "ix_evidence_similarity_result_id",
        "evidence",
        ["similarity_result_id"],
        unique=False,
    )


def downgrade() -> None:
    """Remove only the fifth-stage evidence metadata additions."""
    op.drop_index("ix_evidence_similarity_result_id", table_name="evidence")
    op.drop_index("ix_evidence_seller_snapshot_id", table_name="evidence")
    op.drop_index("ix_evidence_incident_id", table_name="evidence")

    with op.batch_alter_table("evidence") as batch_op:
        batch_op.alter_column(
            "evidence_type",
            existing_type=sa.Enum(
                *_NEW_EVIDENCE_TYPES,
                name="evidence_type",
                native_enum=False,
            ),
            type_=sa.Enum(
                *_OLD_EVIDENCE_TYPES,
                name="evidence_type",
                native_enum=False,
            ),
            existing_nullable=False,
        )
        batch_op.drop_constraint(
            "fk_evidence_similarity_result_id_similarity_results",
            type_="foreignkey",
        )
        batch_op.drop_constraint(
            "fk_evidence_seller_snapshot_id_seller_snapshots",
            type_="foreignkey",
        )
        batch_op.drop_constraint(
            "fk_evidence_incident_id_incidents",
            type_="foreignkey",
        )
        batch_op.drop_constraint("ck_evidence_file_size_nonnegative", type_="check")
        batch_op.drop_column("updated_at")
        batch_op.drop_column("file_size")
        batch_op.drop_column("mime_type")
        batch_op.drop_column("similarity_result_id")
        batch_op.drop_column("seller_snapshot_id")
        batch_op.create_foreign_key(
            "fk_evidence_incident_id_incidents",
            "incidents",
            ["incident_id"],
            ["id"],
            ondelete="CASCADE",
        )
