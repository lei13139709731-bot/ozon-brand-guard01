"""Foundational schema and transaction tests."""

from decimal import Decimal
from pathlib import Path

import pytest
from sqlalchemy import func, select, text

import app.models  # noqa: F401
from app.constants import IncidentStatus, IncidentType, RiskLevel
from app.database.base import Base
from app.database.session import DatabaseManager
from app.models.incident import Incident
from app.models.product import Product
from app.models.seller import Seller


async def _insert_then_fail(manager: DatabaseManager) -> None:
    async with manager.session() as session:
        session.add(
            Product(
                offer_id="rolled-back",
                sku="sku",
                name="Not persisted",
                current_price=Decimal("1.00"),
            )
        )
        raise RuntimeError("stop")


def test_all_foundational_tables_are_registered() -> None:
    assert set(Base.metadata.tables) == {
        "products",
        "sellers",
        "seller_snapshots",
        "authorized_sellers",
        "incidents",
        "evidence",
        "price_rules",
        "price_changes",
        "notification_logs",
        "audit_logs",
        "system_settings",
        "similarity_results",
        "incident_reviews",
        "ozon_sync_runs",
        "product_costs",
    }


@pytest.mark.asyncio
async def test_decimal_money_and_pending_incident_default(tmp_path: Path) -> None:
    manager = DatabaseManager(f"sqlite+aiosqlite:///{tmp_path / 'models.db'}")
    async with manager.engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)

    async with manager.session() as session:
        product = Product(
            offer_id="offer-1",
            sku="sku-1",
            name="Owned product",
            current_price=Decimal("1250.55"),
            minimum_price=Decimal("1000.00"),
        )
        seller = Seller(external_seller_id="seller-1", seller_name="Seller")
        session.add_all([product, seller])
        await session.flush()
        incident = Incident(
            product_id=product.id,
            seller_id=seller.id,
            incident_type=IncidentType.NEW_SELLER,
            title="New seller",
            description="Requires manual review",
            risk_score=20,
            risk_level=RiskLevel.LOW,
        )
        session.add(incident)

    async with manager.session() as session:
        stored_product = await session.scalar(select(Product))
        stored_incident = await session.scalar(select(Incident))

        assert stored_product is not None
        assert stored_product.current_price == Decimal("1250.55")
        assert isinstance(stored_product.current_price, Decimal)
        assert stored_incident is not None
        assert stored_incident.status is IncidentStatus.PENDING_REVIEW

    await manager.dispose()


@pytest.mark.asyncio
async def test_transaction_rolls_back_on_exception(tmp_path: Path) -> None:
    manager = DatabaseManager(f"sqlite+aiosqlite:///{tmp_path / 'rollback.db'}")
    async with manager.engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)

    with pytest.raises(RuntimeError, match="stop"):
        await _insert_then_fail(manager)

    async with manager.session() as session:
        count = await session.scalar(select(func.count()).select_from(Product))
        assert count == 0

    await manager.dispose()


@pytest.mark.asyncio
async def test_database_health_and_migration_revision_are_safe(tmp_path: Path) -> None:
    manager = DatabaseManager(f"sqlite+aiosqlite:///{tmp_path / 'health.db'}")

    assert await manager.check_connection() is True
    assert await manager.migration_revision() is None

    async with manager.engine.begin() as connection:
        await connection.execute(
            text("CREATE TABLE alembic_version (version_num VARCHAR(32) NOT NULL)")
        )
        await connection.execute(
            text("INSERT INTO alembic_version (version_num) VALUES ('phase10-test-head')")
        )

    assert await manager.migration_revision() == "phase10-test-head"
    await manager.dispose()
