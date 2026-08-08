"""Phase-eight dry-run repricing integration and safety tests."""

import asyncio
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from fastapi import FastAPI
from httpx import AsyncClient
from pydantic import SecretStr
from sqlalchemy import func, select

from app.constants import PriceChangeStatus
from app.models.audit_log import AuditLog
from app.models.authorized_seller import AuthorizedSeller
from app.models.product import Product
from app.models.seller import Seller
from app.models.seller_snapshot import SellerSnapshot

ADMIN = {"X-Admin-Token": "phase-eight-admin-token"}


@pytest.fixture
async def repricing_client(test_settings, tmp_path) -> tuple[AsyncClient, FastAPI]:
    from httpx import ASGITransport

    from app.database.base import Base
    from app.main import create_app

    settings = test_settings.model_copy(
        update={"admin_api_token": SecretStr(ADMIN["X-Admin-Token"])}
    )
    application = create_app(settings)
    async with application.router.lifespan_context(application):
        async with application.state.database.engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        transport = ASGITransport(app=application)
        async with AsyncClient(transport=transport, base_url="http://testserver") as client:
            yield client, application


async def _product(application: FastAPI, *, price: str = "100.00") -> int:
    async with application.state.database.session() as session:
        product = Product(
            offer_id=f"offer-{price}",
            sku=f"sku-{price}",
            name="Safe product",
            brand="Brand",
            current_price=Decimal(price),
            currency="RUB",
            stock=1,
            is_active=True,
            monitoring_enabled=True,
            repricing_enabled=True,
        )
        session.add(product)
        await session.flush()
        return product.id


def _rule(product_id: int, **updates: object) -> dict[str, object]:
    payload: dict[str, object] = {
        "product_id": product_id,
        "strategy": "fixed",
        "minimum_price": "50.00",
        "target_price": "95.00",
        "maximum_single_change_percent": "20.00",
    }
    payload.update(updates)
    return payload


@pytest.mark.asyncio
async def test_repricing_writes_require_explicit_admin(
    repricing_client: tuple[AsyncClient, FastAPI],
) -> None:
    client, application = repricing_client
    product_id = await _product(application)
    assert (await client.post("/api/price-rules", json=_rule(product_id))).status_code == 401
    assert (
        await client.post(
            "/api/price-rules",
            json=_rule(product_id),
            headers={"X-Admin-Token": "wrong"},
        )
    ).status_code == 403
    async with application.state.database.session() as session:
        assert (
            await session.scalar(
                select(func.count(AuditLog.id)).where(AuditLog.entity_type == "repricing")
            )
            == 2
        )


@pytest.mark.asyncio
async def test_cost_formula_decimal_manual_floor_and_audit(
    repricing_client: tuple[AsyncClient, FastAPI],
) -> None:
    client, application = repricing_client
    product_id = await _product(application)
    async with application.state.database.session() as session:
        product = await session.get(Product, product_id)
        assert product is not None
        product.minimum_price = Decimal("50.00")
    costs = {
        "purchase_cost": "10.11",
        "logistics_cost": "2.22",
        "commission_cost": "3.33",
        "advertising_cost": "4.44",
        "return_reserve": "5.55",
        "tax_cost": "6.66",
        "minimum_profit": "7.77",
        "currency": "RUB",
    }
    response = await client.put(f"/api/products/{product_id}/costs", json=costs, headers=ADMIN)
    assert response.status_code == 200
    assert response.json()["purchase_cost"] == "10.11"
    assert (await client.get(f"/api/products/{product_id}/costs")).json()["currency"] == "RUB"
    calculated = await client.post(
        f"/api/products/{product_id}/minimum-price/calculate", headers=ADMIN
    )
    assert calculated.status_code == 200
    assert calculated.json()["calculated_minimum_price"] == "40.08"
    assert calculated.json()["effective_minimum_price"] == "50.00"
    assert calculated.json()["calculation"]["rounding"] == "ROUND_HALF_UP:0.01"
    async with application.state.database.session() as session:
        product = await session.get(Product, product_id)
        assert product is not None
        assert isinstance(product.minimum_price, Decimal)
        assert product.minimum_price == Decimal("50.00")
        actions = set((await session.scalars(select(AuditLog.action))).all())
        assert "product_cost_created" in actions
        assert "minimum_price_calculated" in actions


@pytest.mark.asyncio
async def test_cost_failures_are_clear_and_float_is_rejected(
    repricing_client: tuple[AsyncClient, FastAPI],
) -> None:
    client, application = repricing_client
    product_id = await _product(application)
    incomplete = await client.put(
        f"/api/products/{product_id}/costs",
        json={"purchase_cost": "1.00", "currency": "RUB"},
        headers=ADMIN,
    )
    assert incomplete.status_code == 200
    result = await client.post(f"/api/products/{product_id}/minimum-price/calculate", headers=ADMIN)
    assert result.status_code == 422
    assert result.json()["error"]["code"] == "INSUFFICIENT_COST_DATA"
    async with application.state.database.session() as session:
        assert "minimum_price_calculation_failed" in set(
            (await session.scalars(select(AuditLog.action))).all()
        )
    float_result = await client.put(
        f"/api/products/{product_id}/costs",
        json={"purchase_cost": 1.5, "currency": "RUB"},
        headers=ADMIN,
    )
    assert float_result.status_code == 422
    mismatch = await client.put(
        f"/api/products/{product_id}/costs",
        json={"purchase_cost": "1.50", "currency": "USD", "expected_version": 1},
        headers=ADMIN,
    )
    assert mismatch.status_code == 422
    assert mismatch.json()["error"]["code"] == "CURRENCY_MISMATCH"


@pytest.mark.asyncio
async def test_fixed_dry_run_idempotency_history_and_apply_fail_closed(
    repricing_client: tuple[AsyncClient, FastAPI],
) -> None:
    client, application = repricing_client
    product_id = await _product(application)
    created = await client.post("/api/price-rules", json=_rule(product_id), headers=ADMIN)
    assert created.status_code == 201
    rule = created.json()
    assert rule["enabled"] is False
    assert rule["dry_run"] is True
    assert [item["id"] for item in (await client.get("/api/price-rules")).json()] == [rule["id"]]
    enabled = await client.post(
        f"/api/price-rules/{rule['id']}/enable",
        json={"expected_version": 1},
        headers=ADMIN,
    )
    assert enabled.status_code == 200
    first = await client.post(
        f"/api/repricing/simulate/{product_id}",
        json={"idempotency_key": "fixed-1"},
        headers=ADMIN,
    )
    assert first.status_code == 200
    body = first.json()
    assert body["status"] == PriceChangeStatus.DRY_RUN
    assert body["proposed_price"] == "95.00"
    assert body["applied_price"] is None
    assert body["calculation_json"]["external_requests"] == 0
    replay = await client.post(
        f"/api/repricing/simulate/{product_id}",
        json={"idempotency_key": "fixed-1"},
        headers=ADMIN,
    )
    assert replay.json()["id"] == body["id"]
    conflict = await client.post(
        f"/api/repricing/simulate/{product_id}",
        json={"idempotency_key": "fixed-1", "manual_price": "90.00"},
        headers=ADMIN,
    )
    assert conflict.status_code == 409
    history = await client.get(f"/api/repricing/history?product_id={product_id}")
    assert [item["id"] for item in history.json()] == [body["id"]]
    assert (await client.get(f"/api/repricing/history/{body['id']}")).status_code == 200
    apply = await client.post(
        f"/api/repricing/apply/{product_id}",
        json={"idempotency_key": "never-live"},
        headers=ADMIN,
    )
    assert apply.status_code == 403
    assert apply.json()["error"]["code"] == "LIVE_REPRICING_NOT_AVAILABLE"
    async with application.state.database.session() as session:
        actions = set((await session.scalars(select(AuditLog.action))).all())
        assert "repricing_idempotent_replay" in actions
        assert "live_repricing_rejected" in actions


@pytest.mark.asyncio
async def test_guards_disabled_below_minimum_zero_and_maximum_change(
    repricing_client: tuple[AsyncClient, FastAPI],
) -> None:
    client, application = repricing_client
    product_id = await _product(application)
    created = (
        await client.post(
            "/api/price-rules",
            json=_rule(product_id, strategy="manual", minimum_price="50.00"),
            headers=ADMIN,
        )
    ).json()
    skipped = await client.post(
        f"/api/repricing/simulate/{product_id}",
        json={"idempotency_key": "disabled", "manual_price": "90.00"},
        headers=ADMIN,
    )
    assert skipped.json()["status"] == "skipped"
    await client.post(
        f"/api/price-rules/{created['id']}/enable",
        json={"expected_version": 1},
        headers=ADMIN,
    )
    below = await client.post(
        f"/api/repricing/simulate/{product_id}",
        json={"idempotency_key": "below", "manual_price": "40.00"},
        headers=ADMIN,
    )
    assert below.json()["status"] == "rejected"
    assert below.json()["reason"] == "BELOW_MINIMUM_PRICE"
    zero = await client.post(
        f"/api/repricing/simulate/{product_id}",
        json={"idempotency_key": "zero", "manual_price": "0"},
        headers=ADMIN,
    )
    assert zero.json()["status"] == "circuit_breaker"
    negative = await client.post(
        f"/api/repricing/simulate/{product_id}",
        json={"idempotency_key": "negative", "manual_price": "-1.00"},
        headers=ADMIN,
    )
    assert negative.json()["status"] == "circuit_breaker"
    assert negative.json()["reason"] == "ZERO_OR_NEGATIVE_PRICE"
    large = await client.post(
        f"/api/repricing/simulate/{product_id}",
        json={"idempotency_key": "large", "manual_price": "79.00"},
        headers=ADMIN,
    )
    assert large.json()["status"] == "rejected"
    assert large.json()["reason"] == "MAXIMUM_SINGLE_CHANGE_EXCEEDED"


@pytest.mark.asyncio
async def test_follow_lowest_filters_outlier_and_batch_is_bounded(
    repricing_client: tuple[AsyncClient, FastAPI],
) -> None:
    client, application = repricing_client
    product_id = await _product(application, price="110.00")
    async with application.state.database.session() as session:
        for number, value in enumerate(("100", "101", "102", "1"), start=1):
            seller = Seller(
                external_seller_id=f"seller-{number}",
                seller_name=f"Seller {number}",
                first_seen_at=datetime.now(UTC),
                last_seen_at=datetime.now(UTC),
            )
            session.add(seller)
            await session.flush()
            session.add(
                SellerSnapshot(
                    product_id=product_id,
                    seller_id=seller.id,
                    observed_price=Decimal(value),
                    currency="RUB",
                    source="manual",
                    source_reference=f"snapshot-{number}",
                    captured_at=datetime.now(UTC),
                    raw_payload={},
                )
            )
    rule = (
        await client.post(
            "/api/price-rules",
            json=_rule(
                product_id,
                strategy="follow_lowest",
                target_price=None,
                maximum_single_change_percent="20.00",
            ),
            headers=ADMIN,
        )
    ).json()
    await client.post(
        f"/api/price-rules/{rule['id']}/enable",
        json={"expected_version": 1},
        headers=ADMIN,
    )
    result = await client.post(
        f"/api/repricing/simulate/{product_id}",
        json={"idempotency_key": "follow"},
        headers=ADMIN,
    )
    assert result.json()["proposed_price"] == "100.00"
    assert "1" not in result.json()["calculation_json"]["comparison_prices"]
    duplicate = await client.post(
        "/api/repricing/simulate-batch",
        json={"product_ids": [product_id, product_id], "idempotency_key": "batch"},
        headers=ADMIN,
    )
    assert duplicate.status_code == 422


@pytest.mark.asyncio
async def test_rule_version_updates_undercut_and_limits(
    repricing_client: tuple[AsyncClient, FastAPI],
) -> None:
    client, application = repricing_client
    product_id = await _product(application, price="105.00")
    async with application.state.database.session() as session:
        for number, value in enumerate(("100", "101", "102"), start=1):
            seller = Seller(
                external_seller_id=f"under-{number}",
                seller_name=f"Seller {number}",
                first_seen_at=datetime.now(UTC),
                last_seen_at=datetime.now(UTC),
            )
            session.add(seller)
            await session.flush()
            session.add(
                SellerSnapshot(
                    product_id=product_id,
                    seller_id=seller.id,
                    observed_price=Decimal(value),
                    currency="RUB",
                    source="manual",
                    source_reference=f"under-{number}",
                    captured_at=datetime.now(UTC),
                    raw_payload={},
                )
            )
    rule = (
        await client.post(
            "/api/price-rules",
            json=_rule(
                product_id,
                strategy="undercut_lowest",
                target_price=None,
                undercut_amount="1.25",
            ),
            headers=ADMIN,
        )
    ).json()
    bad_version = await client.patch(
        f"/api/price-rules/{rule['id']}",
        json={"expected_version": 99, "cooldown_minutes": 0},
        headers=ADMIN,
    )
    assert bad_version.status_code == 409
    updated = await client.patch(
        f"/api/price-rules/{rule['id']}",
        json={
            "expected_version": 1,
            "cooldown_minutes": 0,
            "maximum_daily_changes": 1,
        },
        headers=ADMIN,
    )
    assert updated.json()["version"] == 2
    enabled = await client.post(
        f"/api/price-rules/{rule['id']}/enable",
        json={"expected_version": 2},
        headers=ADMIN,
    )
    assert enabled.json()["version"] == 3
    first = await client.post(
        f"/api/repricing/simulate/{product_id}",
        json={"idempotency_key": "under-1"},
        headers=ADMIN,
    )
    assert first.json()["proposed_price"] == "98.75"
    second = await client.post(
        f"/api/repricing/simulate/{product_id}",
        json={"idempotency_key": "under-2"},
        headers=ADMIN,
    )
    assert second.json()["status"] == "skipped"
    assert second.json()["reason"] == "DAILY_LIMIT_REACHED"
    disabled = await client.post(
        f"/api/price-rules/{rule['id']}/disable",
        json={"expected_version": 3},
        headers=ADMIN,
    )
    assert disabled.json()["enabled"] is False


@pytest.mark.asyncio
async def test_insufficient_and_currency_comparisons_circuit_break(
    repricing_client: tuple[AsyncClient, FastAPI],
) -> None:
    client, application = repricing_client
    product_id = await _product(application, price="120.00")
    async with application.state.database.session() as session:
        seller = Seller(
            external_seller_id="only",
            seller_name="Only",
            first_seen_at=datetime.now(UTC),
            last_seen_at=datetime.now(UTC),
        )
        session.add(seller)
        await session.flush()
        session.add(
            SellerSnapshot(
                product_id=product_id,
                seller_id=seller.id,
                observed_price=Decimal("100"),
                currency="USD",
                source="manual",
                source_reference="currency-mismatch",
                captured_at=datetime.now(UTC),
                raw_payload={},
            )
        )
    rule = (
        await client.post(
            "/api/price-rules",
            json=_rule(product_id, strategy="follow_lowest", target_price=None),
            headers=ADMIN,
        )
    ).json()
    await client.post(
        f"/api/price-rules/{rule['id']}/enable",
        json={"expected_version": 1},
        headers=ADMIN,
    )
    result = await client.post(
        f"/api/repricing/simulate/{product_id}",
        json={"idempotency_key": "currency"},
        headers=ADMIN,
    )
    assert result.json()["status"] == "circuit_breaker"
    assert result.json()["reason"] == "CURRENCY_MISMATCH"
    async with application.state.database.session() as session:
        seller = Seller(
            external_seller_id="single-rub",
            seller_name="Single RUB",
            first_seen_at=datetime.now(UTC),
            last_seen_at=datetime.now(UTC),
        )
        session.add(seller)
        await session.flush()
        session.add(
            SellerSnapshot(
                product_id=product_id,
                seller_id=seller.id,
                observed_price=Decimal("110"),
                currency="RUB",
                source="manual",
                source_reference="single-rub",
                captured_at=datetime.now(UTC),
                raw_payload={},
            )
        )
    insufficient = await client.post(
        f"/api/repricing/simulate/{product_id}",
        json={"idempotency_key": "insufficient"},
        headers=ADMIN,
    )
    assert insufficient.json()["reason"] == "INSUFFICIENT_COMPARISON_SAMPLES"
    third_failure = await client.post(
        f"/api/repricing/simulate/{product_id}",
        json={"idempotency_key": "insufficient-again"},
        headers=ADMIN,
    )
    assert third_failure.json()["status"] == "circuit_breaker"
    repeated = await client.post(
        f"/api/repricing/simulate/{product_id}",
        json={"idempotency_key": "repeated-failure"},
        headers=ADMIN,
    )
    assert repeated.json()["reason"] == "REPEATED_FAILURE_THRESHOLD"


@pytest.mark.asyncio
async def test_stale_comparison_data_trips_circuit_breaker(
    repricing_client: tuple[AsyncClient, FastAPI],
) -> None:
    client, application = repricing_client
    product_id = await _product(application, price="121.00")
    async with application.state.database.session() as session:
        for number in range(3):
            seller = Seller(
                external_seller_id=f"stale-{number}",
                seller_name=f"Stale {number}",
                first_seen_at=datetime.now(UTC),
                last_seen_at=datetime.now(UTC),
            )
            session.add(seller)
            await session.flush()
            session.add(
                SellerSnapshot(
                    product_id=product_id,
                    seller_id=seller.id,
                    observed_price=Decimal("110"),
                    currency="RUB",
                    source="manual",
                    source_reference=f"stale-{number}",
                    captured_at=datetime.now(UTC) - timedelta(days=2),
                    raw_payload={},
                )
            )
    rule = (
        await client.post(
            "/api/price-rules",
            json=_rule(product_id, strategy="follow_lowest", target_price=None),
            headers=ADMIN,
        )
    ).json()
    await client.post(
        f"/api/price-rules/{rule['id']}/enable",
        json={"expected_version": 1},
        headers=ADMIN,
    )
    result = await client.post(
        f"/api/repricing/simulate/{product_id}",
        json={"idempotency_key": "stale"},
        headers=ADMIN,
    )
    assert result.json()["status"] == "circuit_breaker"
    assert result.json()["reason"] == "STALE_COMPARISON_DATA"


@pytest.mark.asyncio
async def test_authorized_strategy_ignores_unauthorized_and_expired_sellers(
    repricing_client: tuple[AsyncClient, FastAPI],
) -> None:
    client, application = repricing_client
    product_id = await _product(application, price="130.00")
    async with application.state.database.session() as session:
        for number, value in enumerate(("80", "110", "70"), start=1):
            seller = Seller(
                external_seller_id=f"auth-{number}",
                seller_name=f"Seller {number}",
                first_seen_at=datetime.now(UTC),
                last_seen_at=datetime.now(UTC),
            )
            session.add(seller)
            await session.flush()
            session.add(
                SellerSnapshot(
                    product_id=product_id,
                    seller_id=seller.id,
                    observed_price=Decimal(value),
                    currency="RUB",
                    source="manual",
                    source_reference=f"auth-{number}",
                    captured_at=datetime.now(UTC),
                    raw_payload={},
                )
            )
            if number == 2:
                session.add(
                    AuthorizedSeller(
                        seller_id=seller.id,
                        brand="Brand",
                        authorization_reference="contract",
                        is_active=True,
                    )
                )
            if number == 3:
                session.add(
                    AuthorizedSeller(
                        seller_id=seller.id,
                        brand="Brand",
                        authorization_reference="expired",
                        valid_until=datetime.now(UTC) - timedelta(days=1),
                        is_active=True,
                    )
                )
    rule = (
        await client.post(
            "/api/price-rules",
            json=_rule(
                product_id,
                strategy="match_authorized_seller",
                target_price=None,
                maximum_single_change_percent="20.00",
            ),
            headers=ADMIN,
        )
    ).json()
    await client.post(
        f"/api/price-rules/{rule['id']}/enable",
        json={"expected_version": 1},
        headers=ADMIN,
    )
    result = await client.post(
        f"/api/repricing/simulate/{product_id}",
        json={"idempotency_key": "authorized"},
        headers=ADMIN,
    )
    assert result.json()["status"] == "dry_run"
    assert result.json()["proposed_price"] == "110.00"
    async with application.state.database.session() as session:
        authorization = await session.scalar(
            select(AuthorizedSeller).where(AuthorizedSeller.valid_until.is_(None))
        )
        assert authorization is not None
        authorization.is_active = False
    missing = await client.post(
        f"/api/repricing/simulate/{product_id}",
        json={"idempotency_key": "authorized-missing"},
        headers=ADMIN,
    )
    assert missing.json()["status"] == "circuit_breaker"
    assert missing.json()["reason"] == "NO_AUTHORIZED_SELLER_DATA"


@pytest.mark.asyncio
async def test_product_disable_cooldown_and_successful_batch(
    repricing_client: tuple[AsyncClient, FastAPI],
) -> None:
    client, application = repricing_client
    first_id = await _product(application, price="140.00")
    second_id = await _product(application, price="141.00")
    for product_id, target in ((first_id, "135.00"), (second_id, "136.00")):
        rule = (
            await client.post(
                "/api/price-rules",
                json=_rule(
                    product_id,
                    target_price=target,
                    cooldown_minutes=60,
                    maximum_single_change_percent="20.00",
                ),
                headers=ADMIN,
            )
        ).json()
        await client.post(
            f"/api/price-rules/{rule['id']}/enable",
            json={"expected_version": 1},
            headers=ADMIN,
        )
    batch = await client.post(
        "/api/repricing/simulate-batch",
        json={"product_ids": [first_id, second_id], "idempotency_key": "success"},
        headers=ADMIN,
    )
    assert batch.status_code == 200
    assert [row["status"] for row in batch.json()["results"]] == [
        "dry_run",
        "dry_run",
    ]
    cooldown = await client.post(
        f"/api/repricing/simulate/{first_id}",
        json={"idempotency_key": "cooldown"},
        headers=ADMIN,
    )
    assert cooldown.json()["status"] == "skipped"
    assert cooldown.json()["reason"] == "COOLDOWN_ACTIVE"
    async with application.state.database.session() as session:
        product = await session.get(Product, second_id)
        assert product is not None
        product.repricing_enabled = False
    disabled = await client.post(
        f"/api/repricing/simulate/{second_id}",
        json={"idempotency_key": "product-disabled"},
        headers=ADMIN,
    )
    assert disabled.json()["status"] == "skipped"
    assert disabled.json()["reason"] == "PRODUCT_REPRICING_DISABLED"


@pytest.mark.asyncio
async def test_concurrent_same_idempotency_key_never_duplicates_proposal(
    repricing_client: tuple[AsyncClient, FastAPI],
) -> None:
    client, application = repricing_client
    product_id = await _product(application, price="150.00")
    rule = (
        await client.post(
            "/api/price-rules",
            json=_rule(
                product_id,
                target_price="145.00",
                maximum_single_change_percent="20.00",
            ),
            headers=ADMIN,
        )
    ).json()
    await client.post(
        f"/api/price-rules/{rule['id']}/enable",
        json={"expected_version": 1},
        headers=ADMIN,
    )

    async def request() -> object:
        return await client.post(
            f"/api/repricing/simulate/{product_id}",
            json={"idempotency_key": "concurrent-same"},
            headers=ADMIN,
        )

    first, second = await asyncio.gather(request(), request())
    assert {first.status_code, second.status_code} <= {200, 409}
    successful_ids = {
        response.json()["id"] for response in (first, second) if response.status_code == 200
    }
    assert len(successful_ids) == 1
    history = (await client.get(f"/api/repricing/history?product_id={product_id}")).json()
    assert len(history) == 1
