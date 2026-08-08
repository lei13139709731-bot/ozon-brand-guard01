"""add phase-eight dry-run repricing safeguards

Revision ID: f8a1c3d5e709
Revises: e71f0c2d9a84
Create Date: 2026-07-29 17:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "f8a1c3d5e709"
down_revision: str | None = "e71f0c2d9a84"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_OLD_STATUSES = ("proposed", "skipped", "rejected", "dry_run", "applied", "failed")
_NEW_STATUSES = (*_OLD_STATUSES, "circuit_breaker")


def upgrade() -> None:
    op.create_table(
        "product_costs",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("product_id", sa.Integer(), nullable=False),
        sa.Column("purchase_cost", sa.Numeric(18, 2)),
        sa.Column("logistics_cost", sa.Numeric(18, 2)),
        sa.Column("commission_cost", sa.Numeric(18, 2)),
        sa.Column("advertising_cost", sa.Numeric(18, 2)),
        sa.Column("return_reserve", sa.Numeric(18, 2)),
        sa.Column("tax_cost", sa.Numeric(18, 2)),
        sa.Column("minimum_profit", sa.Numeric(18, 2)),
        sa.Column("currency", sa.String(3), nullable=False),
        sa.Column("calculated_minimum_price", sa.Numeric(18, 2)),
        sa.Column("calculation_json", sa.JSON(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "purchase_cost IS NULL OR purchase_cost >= 0",
            name=op.f("ck_product_costs_purchase_cost_nonnegative"),
        ),
        sa.CheckConstraint(
            "logistics_cost IS NULL OR logistics_cost >= 0",
            name=op.f("ck_product_costs_logistics_cost_nonnegative"),
        ),
        sa.CheckConstraint(
            "commission_cost IS NULL OR commission_cost >= 0",
            name=op.f("ck_product_costs_commission_cost_nonnegative"),
        ),
        sa.CheckConstraint(
            "advertising_cost IS NULL OR advertising_cost >= 0",
            name=op.f("ck_product_costs_advertising_cost_nonnegative"),
        ),
        sa.CheckConstraint(
            "return_reserve IS NULL OR return_reserve >= 0",
            name=op.f("ck_product_costs_return_reserve_nonnegative"),
        ),
        sa.CheckConstraint(
            "tax_cost IS NULL OR tax_cost >= 0",
            name=op.f("ck_product_costs_tax_cost_nonnegative"),
        ),
        sa.CheckConstraint(
            "minimum_profit IS NULL OR minimum_profit >= 0",
            name=op.f("ck_product_costs_minimum_profit_nonnegative"),
        ),
        sa.CheckConstraint(
            "calculated_minimum_price IS NULL OR calculated_minimum_price >= 0",
            name=op.f("ck_product_costs_calculated_minimum_nonnegative"),
        ),
        sa.ForeignKeyConstraint(
            ["product_id"],
            ["products.id"],
            name=op.f("fk_product_costs_product_id_products"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_product_costs")),
        sa.UniqueConstraint("product_id", name=op.f("uq_product_costs_product_id")),
    )
    with op.batch_alter_table("price_rules") as batch:
        batch.add_column(sa.Column("target_price", sa.Numeric(18, 2)))
        batch.add_column(sa.Column("version", sa.Integer(), nullable=False, server_default="1"))
        batch.create_check_constraint(
            "target_price_nonnegative",
            "target_price IS NULL OR target_price >= 0",
        )

    with op.batch_alter_table("price_changes") as batch:
        batch.drop_constraint("proposed_price_nonnegative", type_="check")
        batch.alter_column(
            "status",
            existing_type=sa.Enum(*_OLD_STATUSES, name="price_change_status", native_enum=False),
            type_=sa.Enum(*_NEW_STATUSES, name="price_change_status", native_enum=False),
            existing_nullable=False,
        )
        batch.add_column(sa.Column("price_rule_id", sa.Integer()))
        batch.add_column(sa.Column("minimum_price", sa.Numeric(18, 2)))
        batch.add_column(
            sa.Column(
                "calculation_json",
                sa.JSON(),
                nullable=False,
                server_default=sa.text("'{}'"),
            )
        )
        batch.add_column(sa.Column("idempotency_key", sa.String(128)))
        batch.add_column(sa.Column("request_id", sa.String(128)))
        batch.add_column(sa.Column("request_fingerprint", sa.String(64)))
        batch.add_column(sa.Column("active_lock_key", sa.String(64)))
        batch.create_check_constraint(
            "minimum_price_nonnegative",
            "minimum_price IS NULL OR minimum_price >= 0",
        )
        batch.create_foreign_key(
            "price_rule_id_price_rules",
            "price_rules",
            ["price_rule_id"],
            ["id"],
            ondelete="RESTRICT",
        )
    op.create_index(
        "ix_price_changes_product_created",
        "price_changes",
        ["product_id", "created_at"],
    )
    op.create_index("ix_price_changes_rule_id", "price_changes", ["price_rule_id"])
    op.create_index(
        "uq_price_changes_product_idempotency",
        "price_changes",
        ["product_id", "idempotency_key"],
        unique=True,
    )
    op.create_index(
        "uq_price_changes_active_lock",
        "price_changes",
        ["active_lock_key"],
        unique=True,
    )


def downgrade() -> None:
    # Preserve legacy-table validity when removing phase-eight-only states/values.
    op.execute(
        sa.text("UPDATE price_changes SET status = 'failed' WHERE status = 'circuit_breaker'")
    )
    op.execute(sa.text("UPDATE price_changes SET proposed_price = 0 WHERE proposed_price < 0"))
    op.drop_index("uq_price_changes_active_lock", table_name="price_changes")
    op.drop_index("uq_price_changes_product_idempotency", table_name="price_changes")
    op.drop_index("ix_price_changes_rule_id", table_name="price_changes")
    op.drop_index("ix_price_changes_product_created", table_name="price_changes")
    with op.batch_alter_table("price_changes") as batch:
        batch.drop_constraint("price_rule_id_price_rules", type_="foreignkey")
        batch.drop_constraint("minimum_price_nonnegative", type_="check")
        for column in (
            "active_lock_key",
            "request_fingerprint",
            "request_id",
            "idempotency_key",
            "calculation_json",
            "minimum_price",
            "price_rule_id",
        ):
            batch.drop_column(column)
        batch.alter_column(
            "status",
            existing_type=sa.Enum(*_NEW_STATUSES, name="price_change_status", native_enum=False),
            type_=sa.Enum(*_OLD_STATUSES, name="price_change_status", native_enum=False),
            existing_nullable=False,
        )
        batch.create_check_constraint("proposed_price_nonnegative", "proposed_price >= 0")
    with op.batch_alter_table("price_rules") as batch:
        batch.drop_constraint("target_price_nonnegative", type_="check")
        batch.drop_column("version")
        batch.drop_column("target_price")
    op.drop_table("product_costs")
