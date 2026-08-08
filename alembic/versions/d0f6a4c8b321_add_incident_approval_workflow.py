"""add incident approval workflow

Revision ID: d0f6a4c8b321
Revises: a92c4d7e510f
Create Date: 2026-07-24 21:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "d0f6a4c8b321"
down_revision: str | None = "a92c4d7e510f"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_OLD_EVIDENCE_TYPES = (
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
_NEW_EVIDENCE_TYPES = (
    *_OLD_EVIDENCE_TYPES[:-1],
    "approved_appeal_package",
    "evidence_manifest",
    "document",
)
_INCIDENT_STATUSES = (
    "pending_review",
    "investigating",
    "approved",
    "rejected",
    "resolved",
    "ignored",
    "reopened",
)
_REVIEW_ACTIONS = (
    "start_investigation",
    "approve",
    "reject",
    "ignore",
    "resolve",
    "reopen",
)


def upgrade() -> None:
    """Add immutable reviews, optimistic versioning, and package artifact identity."""
    with op.batch_alter_table("incidents") as batch_op:
        batch_op.add_column(
            sa.Column("version", sa.Integer(), server_default="1", nullable=False)
        )
        batch_op.add_column(sa.Column("investigating_at", sa.DateTime(timezone=True)))
        batch_op.add_column(sa.Column("ignored_at", sa.DateTime(timezone=True)))
        batch_op.add_column(sa.Column("resolved_at", sa.DateTime(timezone=True)))
        batch_op.add_column(sa.Column("reopened_at", sa.DateTime(timezone=True)))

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
        batch_op.add_column(sa.Column("artifact_key", sa.String(length=255)))

    op.create_index(
        "uq_evidence_incident_type_artifact_key",
        "evidence",
        ["incident_id", "evidence_type", "artifact_key"],
        unique=True,
    )
    op.create_table(
        "incident_reviews",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("incident_id", sa.Integer(), nullable=False),
        sa.Column(
            "action",
            sa.Enum(
                *_REVIEW_ACTIONS,
                name="review_action",
                native_enum=False,
            ),
            nullable=False,
        ),
        sa.Column(
            "previous_status",
            sa.Enum(
                *_INCIDENT_STATUSES,
                name="incident_status",
                native_enum=False,
            ),
            nullable=False,
        ),
        sa.Column(
            "new_status",
            sa.Enum(
                *_INCIDENT_STATUSES,
                name="incident_status",
                native_enum=False,
            ),
            nullable=False,
        ),
        sa.Column("actor", sa.String(length=255), nullable=False),
        sa.Column("actor_type", sa.String(length=64), nullable=False),
        sa.Column("reason", sa.String(length=128)),
        sa.Column("notes", sa.Text(), nullable=False),
        sa.Column("decision_metadata_json", sa.JSON(), nullable=False),
        sa.Column("idempotency_key", sa.String(length=128), nullable=False),
        sa.Column("request_id", sa.String(length=128), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["incident_id"],
            ["incidents.id"],
            name="fk_incident_reviews_incident_id_incidents",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_incident_reviews"),
    )
    op.create_index(
        "ix_incident_reviews_incident_id",
        "incident_reviews",
        ["incident_id"],
        unique=False,
    )
    op.create_index(
        "ix_incident_reviews_incident_created",
        "incident_reviews",
        ["incident_id", "created_at"],
        unique=False,
    )
    op.create_index(
        "uq_incident_reviews_incident_idempotency",
        "incident_reviews",
        ["incident_id", "idempotency_key"],
        unique=True,
    )


def downgrade() -> None:
    """Remove phase-six workflow structures without touching earlier migrations."""
    op.drop_index(
        "uq_incident_reviews_incident_idempotency",
        table_name="incident_reviews",
    )
    op.drop_index("ix_incident_reviews_incident_created", table_name="incident_reviews")
    op.drop_index("ix_incident_reviews_incident_id", table_name="incident_reviews")
    op.drop_table("incident_reviews")

    op.drop_index("uq_evidence_incident_type_artifact_key", table_name="evidence")
    with op.batch_alter_table("evidence") as batch_op:
        batch_op.drop_column("artifact_key")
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

    with op.batch_alter_table("incidents") as batch_op:
        batch_op.drop_column("reopened_at")
        batch_op.drop_column("resolved_at")
        batch_op.drop_column("ignored_at")
        batch_op.drop_column("investigating_at")
        batch_op.drop_column("version")
