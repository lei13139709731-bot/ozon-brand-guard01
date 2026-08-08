"""Seller snapshot CSV/JSON import integration tests."""

from decimal import Decimal

import pytest
from fastapi import FastAPI
from httpx import AsyncClient
from sqlalchemy import func, select

from app.models.audit_log import AuditLog
from app.models.seller import Seller
from app.models.seller_snapshot import SellerSnapshot


async def _create_product(http_client: AsyncClient) -> int:
    response = await http_client.post(
        "/api/products",
        json={
            "offer_id": "offer-snapshot",
            "sku": "sku-snapshot",
            "name": "Snapshot product",
            "current_price": "100.00",
            "minimum_price": "80.00",
        },
    )
    assert response.status_code == 201
    return int(response.json()["id"])


def _csv_header() -> str:
    return (
        "offer_id,sku,seller_external_id,seller_name,seller_url,price,currency,"
        "stock_status,offer_url,title,description,brand,image_url,captured_at,"
        "source,source_reference\n"
    )


@pytest.mark.asyncio
async def test_snapshot_csv_partial_import_persists_raw_payload_and_audit(
    client: tuple[AsyncClient, FastAPI],
) -> None:
    http_client, application = client
    product_id = await _create_product(http_client)
    content = _csv_header() + (
        "offer-snapshot,sku-snapshot,seller-1,Valid Seller,,90.50,RUB,in_stock,,"
        "Title,Description,Brand,,2026-07-23T08:00:00+00:00,manual,ticket-1\n"
        "offer-snapshot,sku-snapshot,seller-2,=FORMULA(),,91.00,RUB,in_stock,,"
        "Title,Description,Brand,,2026-07-23T08:01:00+00:00,manual,ticket-2\n"
        "offer-snapshot,sku-snapshot,seller-3,Bad Date,,92.00,RUB,in_stock,,"
        "Title,Description,Brand,,not-a-date,manual,ticket-3\n"
    )

    response = await http_client.post(
        "/api/imports/seller-snapshots/csv",
        files={"upload": ("seller_snapshots.csv", content, "text/csv")},
    )

    assert response.status_code == 200
    assert response.json()["success_count"] == 1
    assert response.json()["failure_count"] == 2
    assert {error["field"] for error in response.json()["errors"]} == {
        "captured_at",
        "seller_name",
    }

    snapshots_response = await http_client.get(f"/api/products/{product_id}/snapshots")
    assert snapshots_response.status_code == 200
    assert snapshots_response.json()[0]["seller_external_id"] == "seller-1"
    assert snapshots_response.json()[0]["observed_price"] == "90.50"
    assert snapshots_response.json()[0]["raw_payload"]["price"] == "90.50"

    async with application.state.database.session() as session:
        snapshot = await session.scalar(select(SellerSnapshot))
        audits = list((await session.scalars(select(AuditLog))).all())

    assert snapshot is not None
    assert isinstance(snapshot.observed_price, Decimal)
    assert snapshot.raw_payload["source_reference"] == "ticket-1"
    assert any(audit.action == "seller_snapshots_imported" for audit in audits)


@pytest.mark.asyncio
async def test_snapshot_json_import_uses_decimal_and_merges_seller(
    client: tuple[AsyncClient, FastAPI],
) -> None:
    http_client, application = client
    product_id = await _create_product(http_client)
    payload = {
        "snapshots": [
            {
                "offer_id": "offer-snapshot",
                "sku": "sku-snapshot",
                "seller_external_id": "seller-json",
                "seller_name": "JSON Seller",
                "price": 88.75,
                "currency": "RUB",
                "captured_at": "2026-07-23T09:00:00+00:00",
                "source": "authorized_json",
                "source_reference": "ticket-json-1",
            },
            {
                "offer_id": "offer-snapshot",
                "sku": "sku-snapshot",
                "seller_external_id": "seller-json",
                "seller_name": "JSON Seller Updated",
                "price": "89.25",
                "currency": "RUB",
                "captured_at": "2026-07-23T09:05:00+00:00",
                "source": "authorized_json",
                "source_reference": "ticket-json-2",
            },
        ]
    }

    response = await http_client.post(
        "/api/imports/seller-snapshots/json",
        json=payload,
    )

    assert response.status_code == 200
    assert response.json() == {"success_count": 2, "failure_count": 0, "errors": []}
    snapshots = await http_client.get(f"/api/products/{product_id}/snapshots")
    assert len(snapshots.json()) == 2

    async with application.state.database.session() as session:
        seller_count = await session.scalar(select(func.count()).select_from(Seller))
        stored = list((await session.scalars(select(SellerSnapshot))).all())

    assert seller_count == 1
    assert all(isinstance(snapshot.observed_price, Decimal) for snapshot in stored)
    assert stored[0].raw_payload["price"] == "88.75"


@pytest.mark.asyncio
async def test_snapshot_json_reports_missing_field_invalid_amount_and_date(
    client: tuple[AsyncClient, FastAPI],
) -> None:
    http_client, _ = client
    await _create_product(http_client)
    payload = [
        {
            "offer_id": "offer-snapshot",
            "seller_external_id": "missing-name",
            "price": "10.00",
            "captured_at": "2026-07-23T09:00:00+00:00",
            "source": "manual",
            "source_reference": "one",
        },
        {
            "offer_id": "offer-snapshot",
            "seller_external_id": "bad-money",
            "seller_name": "Bad money",
            "price": "not-money",
            "captured_at": "2026-07-23T09:00:00+00:00",
            "source": "manual",
            "source_reference": "two",
        },
        {
            "offer_id": "offer-snapshot",
            "seller_external_id": "bad-date",
            "seller_name": "Bad date",
            "price": "10.00",
            "captured_at": "2026-07-23 09:00:00",
            "source": "manual",
            "source_reference": "three",
        },
    ]

    response = await http_client.post("/api/imports/seller-snapshots/json", json=payload)

    assert response.status_code == 200
    assert response.json()["success_count"] == 0
    assert response.json()["failure_count"] == 3
    assert {error["field"] for error in response.json()["errors"]} == {
        "captured_at",
        "price",
        "seller_name",
    }


@pytest.mark.asyncio
async def test_snapshot_import_rejects_unknown_product_and_wrong_content_type(
    client: tuple[AsyncClient, FastAPI],
) -> None:
    http_client, _ = client
    payload = [
        {
            "offer_id": "unknown-offer",
            "seller_external_id": "seller-unknown",
            "seller_name": "Seller",
            "price": "10.00",
            "captured_at": "2026-07-23T09:00:00+00:00",
            "source": "manual",
            "source_reference": "ticket",
        }
    ]

    unknown = await http_client.post("/api/imports/seller-snapshots/json", json=payload)
    wrong_type = await http_client.post(
        "/api/imports/seller-snapshots/json",
        content=b"[]",
        headers={"content-type": "text/plain"},
    )

    assert unknown.status_code == 200
    assert unknown.json()["failure_count"] == 1
    assert "Unknown offer_id" in unknown.json()["errors"][0]["message"]
    assert wrong_type.status_code == 422
    assert wrong_type.json()["error"]["code"] == "unsafe_upload"


@pytest.mark.asyncio
async def test_snapshot_json_body_size_is_limited(
    client: tuple[AsyncClient, FastAPI],
) -> None:
    http_client, application = client
    application.state.settings.max_json_body_bytes = 1024

    response = await http_client.post(
        "/api/imports/seller-snapshots/json",
        content=b"[" + (b" " * 1024) + b"]",
        headers={"content-type": "application/json"},
    )

    assert response.status_code == 422
    assert "exceeds" in response.json()["error"]["message"]
