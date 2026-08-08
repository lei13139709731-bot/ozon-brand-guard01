"""Destructive phase-ten checks for an explicitly disposable PostgreSQL database."""

from __future__ import annotations

import asyncio
import os
from collections.abc import AsyncIterator, Iterator
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any, cast
from uuid import uuid4

import pytest
from alembic.config import Config
from sqlalchemy import CursorResult, inspect, select, text, update
from sqlalchemy.engine import make_url
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    async_sessionmaker,
    create_async_engine,
)

from alembic import command
from app.config import get_settings
from app.constants import (
    IncidentStatus,
    IncidentType,
    OzonSyncStatus,
    OzonSyncType,
    PriceChangeStatus,
    RiskLevel,
)
from app.models.incident import Incident
from app.models.ozon_sync_run import OzonSyncRun
from app.models.price_change import PriceChange
from app.models.product import Product
from app.models.seller import Seller

POSTGRES_URL = os.getenv("PHASE10_POSTGRES_URL", "")
pytestmark = [
    pytest.mark.postgres,
    pytest.mark.skipif(
        not POSTGRES_URL,
        reason="PHASE10_POSTGRES_URL 未设置。PostgreSQL 实机测试未执行",
    ),
]


def _guard_disposable_database() -> None:
    database = make_url(POSTGRES_URL).database or ""
    if not database.endswith("_phase10_test"):
        pytest.fail("PHASE10_POSTGRES_URL 必须指向以 _phase10_test 结尾的专用数据库")


@pytest.fixture(scope="module", autouse=True)
def migrated_postgres() -> Iterator[None]:
    _guard_disposable_database()
    previous_database_url = os.environ.get("DATABASE_URL")
    previous_app_env = os.environ.get("APP_ENV")
    config = Config("alembic.ini")
    try:
        os.environ["DATABASE_URL"] = POSTGRES_URL
        os.environ["APP_ENV"] = "testing"
        get_settings.cache_clear()
        command.upgrade(config, "head")
        command.downgrade(config, "base")
        command.upgrade(config, "head")
        command.check(config)
        yield
    finally:
        try:
            # The guarded target is disposable. Returning it to base removes all test
            # tables and data, including after a failed assertion or migration check.
            command.downgrade(config, "base")
        finally:
            if previous_database_url is None:
                os.environ.pop("DATABASE_URL", None)
            else:
                os.environ["DATABASE_URL"] = previous_database_url
            if previous_app_env is None:
                os.environ.pop("APP_ENV", None)
            else:
                os.environ["APP_ENV"] = previous_app_env
            get_settings.cache_clear()


@pytest.fixture
async def postgres_engine() -> AsyncIterator[AsyncEngine]:
    engine = create_async_engine(POSTGRES_URL, pool_pre_ping=True)
    try:
        yield engine
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_postgresql_schema_numeric_json_utc_and_constraints(
    postgres_engine: AsyncEngine,
) -> None:
    async with postgres_engine.connect() as connection:
        schema = await connection.run_sync(
            lambda sync_connection: {
                "tables": set(inspect(sync_connection).get_table_names()),
                "product_indexes": {
                    item["name"] for item in inspect(sync_connection).get_indexes("products")
                },
                "snapshot_foreign_keys": inspect(sync_connection).get_foreign_keys(
                    "seller_snapshots"
                ),
            }
        )
        numeric = (
            await connection.execute(
                text(
                    "SELECT data_type, numeric_precision, numeric_scale "
                    "FROM information_schema.columns "
                    "WHERE table_schema = current_schema() "
                    "AND table_name = 'products' AND column_name = 'current_price'"
                )
            )
        ).one()
        json_type = await connection.scalar(
            text(
                "SELECT data_type FROM information_schema.columns "
                "WHERE table_schema = current_schema() "
                "AND table_name = 'seller_snapshots' AND column_name = 'raw_payload'"
            )
        )
        revision = await connection.scalar(text("SELECT version_num FROM alembic_version"))

    assert {"products", "incidents", "price_changes", "ozon_sync_runs"}.issubset(schema["tables"])
    assert "ix_products_ozon_product_id" in schema["product_indexes"]
    assert schema["snapshot_foreign_keys"]
    assert tuple(numeric) == ("numeric", 18, 2)
    assert json_type == "json"
    assert revision == "f8a1c3d5e709"

    session_factory = async_sessionmaker(postgres_engine, expire_on_commit=False)
    async with session_factory() as session:
        product = Product(
            offer_id=f"postgres-{uuid4().hex}",
            sku="postgres-utc",
            name="PostgreSQL UTC test",
            current_price=Decimal("123.45"),
            minimum_price=Decimal("100.00"),
            currency="RUB",
        )
        session.add(product)
        await session.commit()
        await session.refresh(product)
        assert product.created_at.tzinfo is not None
        assert isinstance(product.current_price, Decimal)


async def _seed_incident(engine: AsyncEngine) -> tuple[int, int]:
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    async with session_factory() as session:
        now = datetime.now(UTC)
        product = Product(
            offer_id=f"concurrency-{uuid4().hex}",
            sku="concurrency",
            name="PostgreSQL concurrency",
            current_price=Decimal("100.00"),
            minimum_price=Decimal("80.00"),
            currency="RUB",
        )
        seller = Seller(
            external_seller_id=f"seller-{uuid4().hex}",
            seller_name="Concurrency seller",
            first_seen_at=now,
            last_seen_at=now,
        )
        session.add_all([product, seller])
        await session.flush()
        incident = Incident(
            product_id=product.id,
            seller_id=seller.id,
            incident_type=IncidentType.NEW_SELLER,
            title="Concurrent review",
            description="PostgreSQL conditional update test",
            risk_score=20,
            risk_level=RiskLevel.LOW,
            status=IncidentStatus.PENDING_REVIEW,
            risk_factors_json={"factors": [{"code": "new_seller"}]},
            first_detected_at=now,
            last_detected_at=now,
        )
        session.add(incident)
        await session.commit()
        return product.id, incident.id


@pytest.mark.asyncio
async def test_postgresql_concurrent_approval_condition_allows_one_winner(
    postgres_engine: AsyncEngine,
) -> None:
    _, incident_id = await _seed_incident(postgres_engine)
    session_factory = async_sessionmaker(postgres_engine, expire_on_commit=False)

    async def transition() -> int:
        async with session_factory() as session:
            result = cast(
                CursorResult[Any],
                await session.execute(
                    update(Incident)
                    .where(
                        Incident.id == incident_id,
                        Incident.status == IncidentStatus.PENDING_REVIEW,
                        Incident.version == 1,
                    )
                    .values(status=IncidentStatus.INVESTIGATING, version=2)
                    .execution_options(synchronize_session=False)
                ),
            )
            await session.commit()
            return result.rowcount

    rowcounts = await asyncio.gather(transition(), transition())

    assert sorted(rowcounts) == [0, 1]


@pytest.mark.asyncio
async def test_postgresql_idempotency_and_sync_lock_uniqueness(
    postgres_engine: AsyncEngine,
) -> None:
    product_id, _ = await _seed_incident(postgres_engine)
    session_factory = async_sessionmaker(postgres_engine, expire_on_commit=False)

    async def add_price_change() -> bool:
        async with session_factory() as session:
            session.add(
                PriceChange(
                    product_id=product_id,
                    old_price=Decimal("100.00"),
                    proposed_price=Decimal("95.00"),
                    calculation_json={"external_requests": 0},
                    reason="postgres-idempotency",
                    dry_run=True,
                    status=PriceChangeStatus.DRY_RUN,
                    idempotency_key="same-price-key",
                    request_fingerprint="a" * 64,
                )
            )
            try:
                await session.commit()
                return True
            except IntegrityError:
                await session.rollback()
                return False

    price_results = await asyncio.gather(add_price_change(), add_price_change())
    assert sorted(price_results) == [False, True]

    async def add_sync_lock() -> bool:
        async with session_factory() as session:
            session.add(
                OzonSyncRun(
                    sync_type=OzonSyncType.PRODUCTS,
                    status=OzonSyncStatus.RUNNING,
                    dry_run=True,
                    network_mode="mock",
                    endpoint_name="postgres-lock-test",
                    endpoint_version="mock-v1",
                    endpoint_verified=False,
                    request_id=uuid4().hex,
                    triggered_by="phase10-test",
                    idempotency_key=uuid4().hex,
                    request_fingerprint=uuid4().hex,
                    active_lock_key="phase10-products-lock",
                )
            )
            try:
                await session.commit()
                return True
            except IntegrityError:
                await session.rollback()
                return False

    lock_results = await asyncio.gather(add_sync_lock(), add_sync_lock())
    assert sorted(lock_results) == [False, True]


@pytest.mark.asyncio
async def test_postgresql_transaction_rollback_leaves_no_partial_data(
    postgres_engine: AsyncEngine,
) -> None:
    offer_id = f"rollback-{uuid4().hex}"
    session_factory = async_sessionmaker(postgres_engine, expire_on_commit=False)
    async with session_factory() as session:
        try:
            session.add(
                Product(
                    offer_id=offer_id,
                    sku="rollback",
                    name="Must roll back",
                    current_price=Decimal("10.00"),
                    currency="RUB",
                )
            )
            await session.flush()
            raise RuntimeError("forced rollback")
        except RuntimeError:
            await session.rollback()

    async with session_factory() as session:
        assert await session.scalar(select(Product.id).where(Product.offer_id == offer_id)) is None
