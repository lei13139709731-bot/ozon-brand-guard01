"""Phase-four persistence, API, audit, idempotency, and detection integration."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import AsyncClient
from PIL import Image, ImageDraw
from sqlalchemy import func, select

from app.constants import IncidentType
from app.models.audit_log import AuditLog
from app.models.authorized_seller import AuthorizedSeller
from app.models.incident import Incident
from app.models.product import Product
from app.models.seller import Seller
from app.models.seller_snapshot import SellerSnapshot
from app.models.similarity_result import SimilarityResult


def _image(path: Path, *, alternate: bool = False) -> None:
    image = Image.new("RGB", (96, 64), (245, 245, 245))
    draw = ImageDraw.Draw(image)
    if alternate:
        draw.rectangle((0, 0, 25, 63), fill=(10, 20, 220))
    else:
        draw.rectangle((0, 0, 95, 18), fill=(220, 30, 30))
    draw.ellipse((15, 24, 55, 60), fill=(20, 160, 70))
    image.save(path, format="PNG")


async def _create_product(client: AsyncClient) -> int:
    response = await client.post(
        "/api/products",
        json={
            "offer_id": "similarity-product",
            "sku": "similarity-sku",
            "name": "Acme Смартфон X100 128GB",
            "description": "Acme X100 smartphone with 128 GB memory and blue case",
            "brand": "Acme",
            "current_price": "100.00",
            "minimum_price": "80.00",
            "monitoring_enabled": True,
        },
    )
    assert response.status_code == 201
    return int(response.json()["id"])


def _snapshot(
    seller_id: str,
    *,
    captured_at: str,
    with_text: bool = True,
) -> dict[str, Any]:
    return {
        "offer_id": "similarity-product",
        "sku": "similarity-sku",
        "seller_external_id": seller_id,
        "seller_name": f"Seller {seller_id}",
        "price": "95.00",
        "currency": "RUB",
        "title": "ACME смартфон X100 128 GB" if with_text else None,
        "description": (
            "Acme X100 smartphone with 128GB memory and blue case" if with_text else None
        ),
        "brand": "ACME" if with_text else None,
        "captured_at": captured_at,
        "source": "manual_authorized_export",
        "source_reference": f"ticket-{seller_id}-{captured_at}",
    }


async def _import(client: AsyncClient, rows: list[dict[str, Any]]) -> None:
    response = await client.post("/api/imports/seller-snapshots/json", json=rows)
    assert response.status_code == 200
    assert response.json()["failure_count"] == 0


async def _snapshot_id(application: FastAPI, seller_external_id: str) -> int:
    async with application.state.database.session() as session:
        value = await session.scalar(
            select(SellerSnapshot.id)
            .join(Seller, Seller.id == SellerSnapshot.seller_id)
            .where(Seller.external_seller_id == seller_external_id)
            .order_by(SellerSnapshot.id.desc())
        )
    assert value is not None
    return value


async def _set_images(
    application: FastAPI,
    product_id: int,
    snapshot_id: int,
    source: Path,
    target: Path,
) -> None:
    async with application.state.database.session() as session:
        product = await session.get(Product, product_id)
        snapshot = await session.get(SellerSnapshot, snapshot_id)
        assert product is not None
        assert snapshot is not None
        product.original_image_path = str(source)
        snapshot.local_image_path = str(target)


@pytest.mark.asyncio
async def test_snapshot_similarity_api_persists_six_explainable_results(
    client: tuple[AsyncClient, FastAPI],
    tmp_path: Path,
) -> None:
    http_client, application = client
    product_id = await _create_product(http_client)
    product_response = await http_client.get(f"/api/products/{product_id}")
    assert "original_image_path" not in product_response.json()
    await _import(
        http_client,
        [_snapshot("one", captured_at="2026-07-24T08:00:00+00:00")],
    )
    snapshot_id = await _snapshot_id(application, "one")
    source = tmp_path / "source.png"
    target = tmp_path / "target.png"
    _image(source)
    _image(target)
    await _set_images(application, product_id, snapshot_id, source, target)

    response = await http_client.post(f"/api/similarity/snapshots/{snapshot_id}/compare")
    listing = await http_client.get(f"/api/similarity/snapshots/{snapshot_id}")

    assert response.status_code == 200
    assert response.json()["results_created"] == 6
    assert response.json()["failed"] == 0
    assert len(response.json()["results"]) == 6
    assert listing.status_code == 200
    assert len(listing.json()) == 6
    assert {item["comparison_type"] for item in listing.json()} == {
        "image_phash",
        "image_dhash",
        "image_ahash",
        "title_similarity",
        "description_similarity",
        "brand_similarity",
    }
    assert all(item["algorithm_version"] == "1" for item in listing.json())
    assert all("threshold" in item for item in listing.json())
    assert all("server" not in item["source_reference"] for item in listing.json())


@pytest.mark.asyncio
async def test_repeat_is_idempotent_and_force_updates_without_duplicates(
    client: tuple[AsyncClient, FastAPI],
    tmp_path: Path,
) -> None:
    http_client, application = client
    product_id = await _create_product(http_client)
    await _import(
        http_client,
        [_snapshot("one", captured_at="2026-07-24T08:00:00+00:00")],
    )
    snapshot_id = await _snapshot_id(application, "one")
    source = tmp_path / "source.png"
    target = tmp_path / "target.png"
    _image(source)
    _image(target)
    await _set_images(application, product_id, snapshot_id, source, target)

    first = await http_client.post(f"/api/similarity/snapshots/{snapshot_id}/compare")
    repeat = await http_client.post(f"/api/similarity/snapshots/{snapshot_id}/compare")
    forced = await http_client.post(
        f"/api/similarity/snapshots/{snapshot_id}/compare",
        params={"force": "true"},
    )

    assert first.json()["results_created"] == 6
    assert repeat.json()["results_created"] == 0
    assert repeat.json()["skipped"] == 6
    assert forced.json()["results_updated"] == 6
    async with application.state.database.session() as session:
        count = await session.scalar(select(func.count()).select_from(SimilarityResult))
    assert count == 6


@pytest.mark.asyncio
async def test_image_failure_does_not_prevent_text_results(
    client: tuple[AsyncClient, FastAPI],
) -> None:
    http_client, application = client
    await _create_product(http_client)
    await _import(
        http_client,
        [_snapshot("one", captured_at="2026-07-24T08:00:00+00:00")],
    )
    snapshot_id = await _snapshot_id(application, "one")

    response = await http_client.post(f"/api/similarity/snapshots/{snapshot_id}/compare")

    assert response.status_code == 200
    assert response.json()["results_created"] == 6
    assert response.json()["failed"] == 3
    assert {error["code"] for error in response.json()["errors"]} == {"IMAGE_NOT_FOUND"}
    text_results = [
        item
        for item in response.json()["results"]
        if not item["comparison_type"].startswith("image_")
    ]
    assert len(text_results) == 3
    assert all(item["error_code"] is None for item in text_results)


@pytest.mark.asyncio
async def test_missing_text_does_not_prevent_image_results(
    client: tuple[AsyncClient, FastAPI],
    tmp_path: Path,
) -> None:
    http_client, application = client
    product_id = await _create_product(http_client)
    await _import(
        http_client,
        [
            _snapshot(
                "one",
                captured_at="2026-07-24T08:00:00+00:00",
                with_text=False,
            )
        ],
    )
    snapshot_id = await _snapshot_id(application, "one")
    source = tmp_path / "source.png"
    target = tmp_path / "target.png"
    _image(source)
    _image(target)
    await _set_images(application, product_id, snapshot_id, source, target)

    response = await http_client.post(f"/api/similarity/snapshots/{snapshot_id}/compare")

    assert response.status_code == 200
    assert response.json()["failed"] == 3
    image_results = [
        item for item in response.json()["results"] if item["comparison_type"].startswith("image_")
    ]
    assert len(image_results) == 3
    assert all(item["matched"] for item in image_results)


@pytest.mark.asyncio
async def test_product_batch_api_and_filtered_pagination(
    client: tuple[AsyncClient, FastAPI],
    tmp_path: Path,
) -> None:
    http_client, application = client
    product_id = await _create_product(http_client)
    await _import(
        http_client,
        [
            _snapshot("one", captured_at="2026-07-24T08:00:00+00:00"),
            _snapshot("two", captured_at="2026-07-24T08:01:00+00:00"),
        ],
    )
    source = tmp_path / "source.png"
    _image(source)
    for seller_id in ("one", "two"):
        snapshot_id = await _snapshot_id(application, seller_id)
        target = tmp_path / f"{seller_id}.png"
        _image(target)
        await _set_images(application, product_id, snapshot_id, source, target)

    compared = await http_client.post(f"/api/similarity/products/{product_id}/compare")
    filtered = await http_client.get(
        f"/api/similarity/products/{product_id}",
        params={"comparison_type": "image_phash", "offset": 0, "limit": 1},
    )

    assert compared.status_code == 200
    assert compared.json()["snapshots_processed"] == 2
    assert compared.json()["results_created"] == 12
    assert filtered.status_code == 200
    assert filtered.json()["total"] == 2
    assert len(filtered.json()["items"]) == 1
    assert filtered.json()["items"][0]["comparison_type"] == "image_phash"


@pytest.mark.asyncio
async def test_similarity_factors_are_consumed_by_detection(
    client: tuple[AsyncClient, FastAPI],
    tmp_path: Path,
) -> None:
    http_client, application = client
    product_id = await _create_product(http_client)
    await _import(
        http_client,
        [_snapshot("baseline", captured_at="2026-07-24T08:00:00+00:00")],
    )
    await _import(
        http_client,
        [_snapshot("candidate", captured_at="2026-07-24T09:00:00+00:00")],
    )
    snapshot_id = await _snapshot_id(application, "candidate")
    source = tmp_path / "source.png"
    target = tmp_path / "target.png"
    _image(source)
    _image(target)
    await _set_images(application, product_id, snapshot_id, source, target)
    compared = await http_client.post(f"/api/similarity/snapshots/{snapshot_id}/compare")
    assert compared.status_code == 200

    detection = await http_client.post(
        f"/api/products/{product_id}/detect",
        json={},
    )

    assert detection.status_code == 200
    async with application.state.database.session() as session:
        incidents = list((await session.scalars(select(Incident))).all())
    types = {incident.incident_type for incident in incidents}
    assert {
        IncidentType.IMAGE_SIMILARITY,
        IncidentType.TITLE_SIMILARITY,
        IncidentType.DESCRIPTION_SIMILARITY,
        IncidentType.BRAND_SIMILARITY,
    }.issubset(types)
    image_incident = next(
        event for event in incidents if event.incident_type is IncidentType.IMAGE_SIMILARITY
    )
    assert image_incident.risk_level.value != "critical"
    factor = image_incident.risk_factors_json["factors"][0]
    assert factor["evidence"]["algorithm"] == "phash"
    assert factor["evidence"]["algorithm_version"] == "1"
    assert factor["evidence"]["similarity_score"] == "1.000000"
    assert "已确认" not in image_incident.description


@pytest.mark.asyncio
async def test_whitelist_still_suppresses_unauthorized_while_similarity_alerts(
    client: tuple[AsyncClient, FastAPI],
    tmp_path: Path,
) -> None:
    http_client, application = client
    product_id = await _create_product(http_client)
    await _import(
        http_client,
        [_snapshot("baseline", captured_at="2026-07-24T08:00:00+00:00")],
    )
    await _import(
        http_client,
        [_snapshot("authorized", captured_at="2026-07-24T09:00:00+00:00")],
    )
    snapshot_id = await _snapshot_id(application, "authorized")
    source = tmp_path / "source.png"
    target = tmp_path / "target.png"
    _image(source)
    _image(target)
    await _set_images(application, product_id, snapshot_id, source, target)
    async with application.state.database.session() as session:
        seller = await session.scalar(
            select(Seller).where(Seller.external_seller_id == "authorized")
        )
        assert seller is not None
        session.add(
            AuthorizedSeller(
                seller_id=seller.id,
                brand="Acme",
                authorization_reference="contract",
                valid_from=datetime(2026, 1, 1, tzinfo=UTC),
                valid_until=datetime(2027, 1, 1, tzinfo=UTC),
            )
        )
    await http_client.post(f"/api/similarity/snapshots/{snapshot_id}/compare")

    await http_client.post(f"/api/products/{product_id}/detect", json={})

    async with application.state.database.session() as session:
        incidents = list((await session.scalars(select(Incident))).all())
    assert IncidentType.UNAUTHORIZED_SELLER not in {event.incident_type for event in incidents}
    image_event = next(
        event for event in incidents if event.incident_type is IncidentType.IMAGE_SIMILARITY
    )
    assert image_event.risk_score < application.state.settings.risk_score_image_similarity


@pytest.mark.asyncio
async def test_similarity_audit_log_contains_no_binary_or_internal_path(
    client: tuple[AsyncClient, FastAPI],
    tmp_path: Path,
) -> None:
    http_client, application = client
    product_id = await _create_product(http_client)
    await _import(
        http_client,
        [_snapshot("one", captured_at="2026-07-24T08:00:00+00:00")],
    )
    snapshot_id = await _snapshot_id(application, "one")
    source = tmp_path / "secret-source.png"
    target = tmp_path / "secret-target.png"
    _image(source)
    _image(target)
    await _set_images(application, product_id, snapshot_id, source, target)

    await http_client.post(f"/api/similarity/snapshots/{snapshot_id}/compare")

    async with application.state.database.session() as session:
        audits = list(
            (
                await session.scalars(select(AuditLog).where(AuditLog.action.like("%similarity%")))
            ).all()
        )
    assert {
        "manual_similarity",
        "similarity_started",
        "similarity_completed",
        "similarity_result_created",
    }.issubset({audit.action for audit in audits})
    serialized = repr([(audit.before_data, audit.after_data) for audit in audits])
    assert "secret-source.png" not in serialized
    assert "PNG" not in serialized


@pytest.mark.asyncio
async def test_concurrent_compare_requests_do_not_create_duplicate_results(
    client: tuple[AsyncClient, FastAPI],
    tmp_path: Path,
) -> None:
    http_client, application = client
    product_id = await _create_product(http_client)
    await _import(
        http_client,
        [_snapshot("one", captured_at="2026-07-24T08:00:00+00:00")],
    )
    snapshot_id = await _snapshot_id(application, "one")
    source = tmp_path / "source.png"
    target = tmp_path / "target.png"
    _image(source)
    _image(target)
    await _set_images(application, product_id, snapshot_id, source, target)

    responses = await asyncio.gather(
        http_client.post(f"/api/similarity/snapshots/{snapshot_id}/compare"),
        http_client.post(f"/api/similarity/snapshots/{snapshot_id}/compare"),
    )

    assert all(response.status_code == 200 for response in responses)
    async with application.state.database.session() as session:
        count = await session.scalar(select(func.count()).select_from(SimilarityResult))
    assert count == 6


@pytest.mark.asyncio
async def test_similarity_not_found_endpoints_are_structured(
    client: tuple[AsyncClient, FastAPI],
) -> None:
    http_client, _ = client

    compare_snapshot = await http_client.post("/api/similarity/snapshots/999/compare")
    get_snapshot = await http_client.get("/api/similarity/snapshots/999")
    compare_product = await http_client.post("/api/similarity/products/999/compare")
    get_product = await http_client.get("/api/similarity/products/999")

    assert {
        compare_snapshot.status_code,
        get_snapshot.status_code,
        compare_product.status_code,
        get_product.status_code,
    } == {404}
