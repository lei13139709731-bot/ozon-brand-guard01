"""Phase-three local detection, deduplication, monitor, and incident API tests."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import AsyncClient
from sqlalchemy import func, select

from app.config import Settings
from app.constants import IncidentStatus, IncidentType, RiskLevel
from app.models.audit_log import AuditLog
from app.models.authorized_seller import AuthorizedSeller
from app.models.incident import Incident
from app.models.seller import Seller
from app.models.seller_snapshot import SellerSnapshot
from app.repositories.incident_repository import IncidentRepository
from app.services.audit_service import AuditContext
from app.services.detection_service import DetectionService, DetectionStats


async def _create_product(
    client: AsyncClient,
    *,
    offer_id: str = "phase-three-product",
    brand: str | None = "Acme",
    monitoring_enabled: bool = True,
) -> int:
    response = await client.post(
        "/api/products",
        json={
            "offer_id": offer_id,
            "sku": f"sku-{offer_id}",
            "name": "Detection product",
            "brand": brand,
            "current_price": "100.00",
            "previous_price": "98.00",
            "minimum_price": "80.00",
            "currency": "RUB",
            "monitoring_enabled": monitoring_enabled,
        },
    )
    assert response.status_code == 201
    return int(response.json()["id"])


def _snapshot(
    seller_id: str,
    *,
    price: str = "100.00",
    currency: str = "RUB",
    captured_at: str = "2026-07-24T08:00:00+00:00",
    brand: str | None = "Acme",
) -> dict[str, Any]:
    return {
        "offer_id": "phase-three-product",
        "sku": "sku-phase-three-product",
        "seller_external_id": seller_id,
        "seller_name": f"Seller {seller_id}",
        "price": price,
        "currency": currency,
        "captured_at": captured_at,
        "source": "manual_authorized_export",
        "source_reference": f"ticket-{seller_id}-{captured_at}",
        "brand": brand,
    }


async def _import_batch(client: AsyncClient, rows: list[dict[str, Any]]) -> None:
    response = await client.post("/api/imports/seller-snapshots/json", json=rows)
    assert response.status_code == 200
    assert response.json()["failure_count"] == 0


async def _detect(client: AsyncClient, product_id: int, *, dry_run: bool = False) -> dict[str, Any]:
    response = await client.post(
        f"/api/products/{product_id}/detect",
        json={"dry_run": dry_run},
    )
    assert response.status_code == 200
    return response.json()


async def _incidents(application: FastAPI) -> list[Incident]:
    async with application.state.database.session() as session:
        return list((await session.scalars(select(Incident).order_by(Incident.id))).all())


@pytest.mark.asyncio
async def test_initial_batch_is_baseline_without_incidents(
    client: tuple[AsyncClient, FastAPI],
) -> None:
    http_client, application = client
    product_id = await _create_product(http_client)
    await _import_batch(http_client, [_snapshot("baseline", price="50.00")])

    stats = await _detect(http_client, product_id)

    assert stats["incidents_created"] == 0
    assert stats["skipped"] == 1
    assert await _incidents(application) == []


@pytest.mark.asyncio
async def test_new_seller_creates_explainable_deduplicated_events(
    client: tuple[AsyncClient, FastAPI],
) -> None:
    http_client, application = client
    product_id = await _create_product(http_client)
    await _import_batch(http_client, [_snapshot("existing")])
    await _detect(http_client, product_id)
    await _import_batch(
        http_client,
        [
            _snapshot("existing", captured_at="2026-07-24T09:00:00+00:00"),
            _snapshot("new", price="70.00", captured_at="2026-07-24T09:00:00+00:00"),
        ],
    )

    first = await _detect(http_client, product_id)
    stored_once = await _incidents(application)
    second = await _detect(http_client, product_id)
    stored_twice = await _incidents(application)

    types = {incident.incident_type for incident in stored_once}
    assert {
        IncidentType.NEW_SELLER,
        IncidentType.UNAUTHORIZED_SELLER,
        IncidentType.ABNORMAL_LOW_PRICE,
        IncidentType.COMBINED_RISK,
        IncidentType.SELLER_COUNT_CHANGED,
    }.issubset(types)
    assert first["incidents_created"] == len(stored_once)
    assert second["incidents_created"] == 0
    assert second["incidents_updated"] == len(stored_once)
    assert len(stored_twice) == len(stored_once)
    assert all(incident.occurrence_count == 2 for incident in stored_twice)
    low_price = next(
        item for item in stored_twice if item.incident_type is IncidentType.ABNORMAL_LOW_PRICE
    )
    assert low_price.risk_level.value in {"low", "medium"}
    assert low_price.risk_factors_json["factors"][0]["evidence"]["observed_price"] == "70.00"


@pytest.mark.asyncio
async def test_active_brand_authorization_suppresses_unauthorized_event(
    client: tuple[AsyncClient, FastAPI],
) -> None:
    http_client, application = client
    product_id = await _create_product(http_client)
    await _import_batch(http_client, [_snapshot("existing")])
    await _import_batch(
        http_client,
        [_snapshot("authorized", captured_at="2026-07-24T09:00:00+00:00")],
    )
    async with application.state.database.session() as session:
        seller = await session.scalar(
            select(Seller).where(Seller.external_seller_id == "authorized")
        )
        assert seller is not None
        session.add(
            AuthorizedSeller(
                seller_id=seller.id,
                brand="acme",
                authorization_reference="contract-1",
                valid_from=datetime(2026, 1, 1, tzinfo=UTC),
                valid_until=datetime(2027, 1, 1, tzinfo=UTC),
            )
        )

    await _detect(http_client, product_id)
    incidents = await _incidents(application)

    assert IncidentType.NEW_SELLER in {item.incident_type for item in incidents}
    assert IncidentType.UNAUTHORIZED_SELLER not in {item.incident_type for item in incidents}
    new_event = next(item for item in incidents if item.incident_type is IncidentType.NEW_SELLER)
    assert new_event.risk_score == 0
    assert any(
        factor["code"] == "authorized_seller" for factor in new_event.risk_factors_json["factors"]
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("authorized_brand", "valid_until"),
    [
        ("OtherBrand", datetime(2027, 1, 1, tzinfo=UTC)),
        ("Acme", datetime(2026, 1, 1, tzinfo=UTC)),
    ],
)
async def test_expired_or_other_brand_authorization_is_not_effective(
    client: tuple[AsyncClient, FastAPI],
    authorized_brand: str,
    valid_until: datetime,
) -> None:
    http_client, application = client
    product_id = await _create_product(http_client)
    await _import_batch(http_client, [_snapshot("existing")])
    await _import_batch(
        http_client,
        [_snapshot("candidate", captured_at="2026-07-24T09:00:00+00:00")],
    )
    async with application.state.database.session() as session:
        seller = await session.scalar(
            select(Seller).where(Seller.external_seller_id == "candidate")
        )
        assert seller is not None
        session.add(
            AuthorizedSeller(
                seller_id=seller.id,
                brand=authorized_brand,
                authorization_reference="old-contract",
                valid_until=valid_until,
            )
        )

    await _detect(http_client, product_id)

    assert IncidentType.UNAUTHORIZED_SELLER in {
        incident.incident_type for incident in await _incidents(application)
    }


@pytest.mark.asyncio
async def test_seller_count_increase_records_before_after_and_new_ids(
    client: tuple[AsyncClient, FastAPI],
) -> None:
    http_client, application = client
    product_id = await _create_product(http_client)
    await _import_batch(http_client, [_snapshot("one")])
    await _import_batch(
        http_client,
        [
            _snapshot("one", captured_at="2026-07-24T09:00:00+00:00"),
            _snapshot("two", captured_at="2026-07-24T09:00:00+00:00"),
        ],
    )

    await _detect(http_client, product_id)
    event = next(
        item
        for item in await _incidents(application)
        if item.incident_type is IncidentType.SELLER_COUNT_CHANGED
    )
    evidence = event.risk_factors_json["factors"][0]["evidence"]

    assert evidence["before_count"] == 1
    assert evidence["after_count"] == 2
    assert len(evidence["new_seller_ids"]) == 1


@pytest.mark.asyncio
async def test_seller_count_decrease_does_not_create_count_incident(
    client: tuple[AsyncClient, FastAPI],
) -> None:
    http_client, application = client
    product_id = await _create_product(http_client)
    await _import_batch(http_client, [_snapshot("one"), _snapshot("two")])
    await _import_batch(
        http_client,
        [_snapshot("one", captured_at="2026-07-24T09:00:00+00:00")],
    )

    stats = await _detect(http_client, product_id)

    assert stats["skipped"] >= 1
    assert IncidentType.SELLER_COUNT_CHANGED not in {
        item.incident_type for item in await _incidents(application)
    }
    async with application.state.database.session() as session:
        decrease_audit = await session.scalar(
            select(func.count())
            .select_from(AuditLog)
            .where(AuditLog.action == "seller_count_decreased")
        )
    assert decrease_audit == 1


@pytest.mark.asyncio
async def test_different_currency_skips_low_price_comparison(
    client: tuple[AsyncClient, FastAPI],
) -> None:
    http_client, application = client
    product_id = await _create_product(http_client)
    await _import_batch(http_client, [_snapshot("existing")])
    await _import_batch(
        http_client,
        [
            _snapshot(
                "foreign",
                price="1.00",
                currency="USD",
                captured_at="2026-07-24T09:00:00+00:00",
            )
        ],
    )

    await _detect(http_client, product_id)

    assert IncidentType.ABNORMAL_LOW_PRICE not in {
        item.incident_type for item in await _incidents(application)
    }


@pytest.mark.asyncio
async def test_zero_price_is_skipped_without_stopping_valid_snapshot(
    client: tuple[AsyncClient, FastAPI],
) -> None:
    http_client, application = client
    product_id = await _create_product(http_client)
    await _import_batch(http_client, [_snapshot("existing")])
    await _import_batch(
        http_client,
        [
            _snapshot("invalid", price="0", captured_at="2026-07-24T09:00:00+00:00"),
            _snapshot("valid", price="90", captured_at="2026-07-24T09:00:00+00:00"),
        ],
    )

    stats = await _detect(http_client, product_id)

    assert stats["skipped"] >= 1
    assert stats["incidents_created"] > 0
    assert all(item.seller_id for item in await _incidents(application))
    async with application.state.database.session() as session:
        skipped_audit = await session.scalar(
            select(func.count())
            .select_from(AuditLog)
            .where(AuditLog.action == "invalid_snapshot_skipped")
        )
    assert skipped_audit == 1


@pytest.mark.asyncio
async def test_own_seller_identity_is_excluded(
    client: tuple[AsyncClient, FastAPI],
) -> None:
    http_client, application = client
    application.state.settings.own_seller_external_ids = "our-store"
    product_id = await _create_product(http_client)
    await _import_batch(http_client, [_snapshot("existing")])
    await _import_batch(
        http_client,
        [_snapshot("our-store", captured_at="2026-07-24T09:00:00+00:00")],
    )

    stats = await _detect(http_client, product_id)

    async with application.state.database.session() as session:
        own = await session.scalar(select(Seller).where(Seller.external_seller_id == "our-store"))
    assert own is not None
    assert stats["skipped"] >= 1
    assert all(item.seller_id != own.id for item in await _incidents(application))


@pytest.mark.asyncio
async def test_missing_product_brand_does_not_create_unauthorized_event(
    client: tuple[AsyncClient, FastAPI],
) -> None:
    http_client, application = client
    product_id = await _create_product(http_client, brand=None)
    await _import_batch(http_client, [_snapshot("existing", brand=None)])
    await _import_batch(
        http_client,
        [_snapshot("new", brand=None, captured_at="2026-07-24T09:00:00+00:00")],
    )

    await _detect(http_client, product_id)

    assert IncidentType.UNAUTHORIZED_SELLER not in {
        item.incident_type for item in await _incidents(application)
    }


@pytest.mark.asyncio
async def test_closed_incident_recurrence_preserves_history(
    client: tuple[AsyncClient, FastAPI],
) -> None:
    http_client, application = client
    product_id = await _create_product(http_client)
    await _import_batch(http_client, [_snapshot("existing")])
    await _import_batch(
        http_client,
        [_snapshot("new", captured_at="2026-07-24T09:00:00+00:00")],
    )
    await _detect(http_client, product_id)
    original = await _incidents(application)
    async with application.state.database.session() as session:
        for incident in (await session.scalars(select(Incident))).all():
            incident.status = IncidentStatus.RESOLVED

    await _detect(http_client, product_id)
    after = await _incidents(application)

    assert len(after) == len(original) * 2
    assert sum(item.status is IncidentStatus.RESOLVED for item in after) == len(original)
    assert len({item.deduplication_key for item in after}) == len(after)


@pytest.mark.asyncio
async def test_monitor_run_status_and_audit_are_reported(
    client: tuple[AsyncClient, FastAPI],
) -> None:
    http_client, application = client
    product_id = await _create_product(http_client)
    await _import_batch(http_client, [_snapshot("existing")])
    await _import_batch(
        http_client,
        [_snapshot("new", captured_at="2026-07-24T09:00:00+00:00")],
    )

    response = await http_client.post(
        "/api/monitor/run",
        json={"product_id": product_id, "dry_run": False},
    )
    status = await http_client.get("/api/monitor/status")

    assert response.status_code == 200
    assert response.json()["products_processed"] == 1
    assert status.status_code == 200
    assert status.json()["running"] is False
    assert status.json()["created_incidents"] == response.json()["incidents_created"]
    assert response.json()["error_count"] == 0
    async with application.state.database.session() as session:
        actions = set((await session.scalars(select(AuditLog.action))).all())
    assert {"detection_started", "detection_completed", "incident_created"}.issubset(actions)


@pytest.mark.asyncio
async def test_dry_run_writes_no_incidents(
    client: tuple[AsyncClient, FastAPI],
) -> None:
    http_client, application = client
    product_id = await _create_product(http_client)
    await _import_batch(http_client, [_snapshot("existing")])
    await _import_batch(
        http_client,
        [_snapshot("new", captured_at="2026-07-24T09:00:00+00:00")],
    )

    stats = await _detect(http_client, product_id, dry_run=True)

    assert stats["incidents_created"] == 0
    assert stats["skipped"] > 0
    assert await _incidents(application) == []


@pytest.mark.asyncio
async def test_incident_list_filters_detail_and_timeline(
    client: tuple[AsyncClient, FastAPI],
) -> None:
    http_client, _ = client
    product_id = await _create_product(http_client)
    await _import_batch(http_client, [_snapshot("existing")])
    await _import_batch(
        http_client,
        [_snapshot("new", captured_at="2026-07-24T09:00:00+00:00")],
    )
    await _detect(http_client, product_id)

    listing = await http_client.get(
        "/api/incidents",
        params={"incident_type": "new_seller", "product_id": product_id, "limit": 10},
    )
    assert listing.status_code == 200
    assert listing.json()["total"] == 1
    event = listing.json()["items"][0]

    detail = await http_client.get(f"/api/incidents/{event['id']}")

    assert detail.status_code == 200
    assert detail.json()["product"]["id"] == product_id
    assert detail.json()["seller"]["external_seller_id"] == "new"
    assert detail.json()["related_snapshots"]
    assert any(item["action"] == "incident_created" for item in detail.json()["timeline"])


@pytest.mark.asyncio
async def test_incident_date_filter_requires_timezone_and_valid_order(
    client: tuple[AsyncClient, FastAPI],
) -> None:
    http_client, _ = client

    naive = await http_client.get("/api/incidents", params={"created_from": "2026-07-24"})
    reversed_range = await http_client.get(
        "/api/incidents",
        params={
            "created_from": "2026-07-25T00:00:00Z",
            "created_to": "2026-07-24T00:00:00Z",
        },
    )

    assert naive.status_code == 422
    assert reversed_range.status_code == 422


@pytest.mark.asyncio
async def test_detection_unknown_product_and_body_path_mismatch(
    client: tuple[AsyncClient, FastAPI],
) -> None:
    http_client, _ = client

    missing = await http_client.post("/api/products/999/detect", json={})
    mismatch = await http_client.post(
        "/api/products/999/detect",
        json={"product_id": 998},
    )

    assert missing.status_code == 404
    assert mismatch.status_code == 422


@pytest.mark.asyncio
async def test_initial_baseline_can_be_explicitly_enabled(
    client: tuple[AsyncClient, FastAPI],
) -> None:
    http_client, application = client
    application.state.settings.create_incidents_on_initial_baseline = True
    product_id = await _create_product(http_client)
    await _import_batch(http_client, [_snapshot("first")])

    stats = await _detect(http_client, product_id)

    assert stats["incidents_created"] > 0
    assert IncidentType.NEW_SELLER in {
        event.incident_type for event in await _incidents(application)
    }


@pytest.mark.asyncio
async def test_concurrent_repository_writes_resolve_to_one_incident(
    client: tuple[AsyncClient, FastAPI],
) -> None:
    http_client, application = client
    product_id = await _create_product(http_client)
    await _import_batch(http_client, [_snapshot("race")])
    async with application.state.database.session() as session:
        seller = await session.scalar(select(Seller).where(Seller.external_seller_id == "race"))
        assert seller is not None
        seller_id = seller.id

    async def upsert() -> tuple[int, bool]:
        async with application.state.database.session() as session:
            incident, created, _ = await IncidentRepository(session).upsert_detected(
                product_id=product_id,
                seller_id=seller_id,
                incident_type=IncidentType.NEW_SELLER,
                title="Concurrent signal",
                description="Concurrent local test",
                risk_score=20,
                risk_level=RiskLevel.LOW,
                risk_factors_json={"score": 20, "factors": []},
                detected_at=datetime(2026, 7, 24, 10, 0, tzinfo=UTC),
                dedup_window_hours=24,
                scope_key=f"seller:{seller_id}",
            )
            return incident.id, created

    results = await asyncio.gather(upsert(), upsert())

    incidents = await _incidents(application)
    assert len(incidents) == 1
    assert sum(created for _, created in results) == 1
    assert incidents[0].occurrence_count == 2


@pytest.mark.asyncio
async def test_monitor_reentry_is_rejected(
    client: tuple[AsyncClient, FastAPI],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    http_client, _ = client
    started = asyncio.Event()
    release = asyncio.Event()

    async def slow_run(
        _service: DetectionService,
        *,
        product_id: int | None = None,
        dry_run: bool = False,
    ) -> DetectionStats:
        del product_id, dry_run
        started.set()
        await release.wait()
        return DetectionStats()

    monkeypatch.setattr(DetectionService, "run_detection_batch", slow_run)
    first_task = asyncio.create_task(http_client.post("/api/monitor/run", json={}))
    await started.wait()

    second = await http_client.post("/api/monitor/run", json={})
    release.set()
    first = await first_task

    assert first.status_code == 200
    assert second.status_code == 409
    assert "already in progress" in second.json()["error"]["message"]


@pytest.mark.asyncio
async def test_detect_snapshot_entrypoint_and_missing_snapshot(
    client: tuple[AsyncClient, FastAPI],
    test_settings: Settings,
) -> None:
    http_client, application = client
    await _create_product(http_client)
    await _import_batch(http_client, [_snapshot("existing")])
    await _import_batch(
        http_client,
        [_snapshot("new", captured_at="2026-07-24T09:00:00+00:00")],
    )
    async with application.state.database.session() as session:
        snapshot_id = await session.scalar(
            select(SellerSnapshot.id)
            .join(Seller, Seller.id == SellerSnapshot.seller_id)
            .where(Seller.external_seller_id == "new")
        )
        assert snapshot_id is not None
        service = DetectionService(
            session,
            test_settings,
            audit_context=AuditContext("test", "request", None),
        )
        result = await service.detect_snapshot(snapshot_id)
        with pytest.raises(Exception, match="not found"):
            await service.detect_snapshot(99999)

    assert result.snapshots_processed == 1
    assert result.incidents_created > 0


@pytest.mark.asyncio
async def test_product_without_snapshots_and_missing_incident_are_safe(
    client: tuple[AsyncClient, FastAPI],
) -> None:
    http_client, _ = client
    product_id = await _create_product(http_client)

    stats = await _detect(http_client, product_id)
    detail = await http_client.get("/api/incidents/99999")

    assert stats["skipped"] == 1
    assert detail.status_code == 404


@pytest.mark.asyncio
@pytest.mark.parametrize("invalid_price", ["-1.00", None, "999999999999999999999.00"])
async def test_invalid_snapshot_prices_are_rejected_before_detection(
    client: tuple[AsyncClient, FastAPI],
    invalid_price: str | None,
) -> None:
    http_client, _ = client
    await _create_product(http_client)
    payload = _snapshot("invalid-price")
    if invalid_price is None:
        payload.pop("price")
    else:
        payload["price"] = invalid_price

    response = await http_client.post("/api/imports/seller-snapshots/json", json=[payload])

    assert response.status_code == 200
    assert response.json()["success_count"] == 0
    assert response.json()["failure_count"] == 1
