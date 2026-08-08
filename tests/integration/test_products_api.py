"""Product CRUD and CSV import integration tests."""

from decimal import Decimal

import pytest
from fastapi import FastAPI
from httpx import AsyncClient
from pydantic import SecretStr
from sqlalchemy import select

from app.models.audit_log import AuditLog
from app.models.product import Product


def _product_payload(*, offer_id: str = "offer-1") -> dict[str, object]:
    return {
        "offer_id": offer_id,
        "sku": f"sku-{offer_id}",
        "name": "Owned product",
        "current_price": "1250.55",
        "minimum_price": "1000.00",
        "currency": "RUB",
        "stock": 5,
    }


@pytest.mark.asyncio
async def test_create_list_get_and_update_product(
    client: tuple[AsyncClient, FastAPI],
) -> None:
    http_client, _ = client

    created = await http_client.post("/api/products", json=_product_payload())
    assert created.status_code == 201
    product_id = created.json()["id"]
    assert created.json()["current_price"] == "1250.55"

    listed = await http_client.get("/api/products")
    fetched = await http_client.get(f"/api/products/{product_id}")
    updated = await http_client.patch(
        f"/api/products/{product_id}",
        json={"name": "Updated product", "minimum_price": "1100.00"},
    )

    assert len(listed.json()) == 1
    assert fetched.json()["offer_id"] == "offer-1"
    assert updated.status_code == 200
    assert updated.json()["name"] == "Updated product"
    assert updated.json()["minimum_price"] == "1100.00"

    archived = await http_client.delete(f"/api/products/{product_id}")
    assert archived.status_code == 200
    assert archived.json()["is_active"] is False
    assert archived.json()["monitoring_enabled"] is False
    assert archived.json()["repricing_enabled"] is False


@pytest.mark.asyncio
async def test_duplicate_offer_id_returns_conflict(
    client: tuple[AsyncClient, FastAPI],
) -> None:
    http_client, _ = client
    assert (await http_client.post("/api/products", json=_product_payload())).status_code == 201

    duplicate = await http_client.post("/api/products", json=_product_payload())

    assert duplicate.status_code == 409
    assert duplicate.json()["error"]["code"] == "conflict"


@pytest.mark.asyncio
async def test_negative_minimum_price_is_rejected(
    client: tuple[AsyncClient, FastAPI],
) -> None:
    http_client, _ = client
    payload = _product_payload()
    payload["minimum_price"] = "-0.01"

    response = await http_client.post("/api/products", json=payload)

    assert response.status_code == 422


@pytest.mark.asyncio
async def test_required_product_fields_cannot_be_patched_to_null(
    client: tuple[AsyncClient, FastAPI],
) -> None:
    http_client, _ = client
    created = await http_client.post("/api/products", json=_product_payload())

    response = await http_client.patch(
        f"/api/products/{created.json()['id']}",
        json={"current_price": None},
    )

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "validation_error"


@pytest.mark.asyncio
async def test_product_csv_partial_import_reports_errors_and_audits(
    client: tuple[AsyncClient, FastAPI],
) -> None:
    http_client, application = client
    content = (
        "offer_id,sku,name,current_price,minimum_price,currency,stock\n"
        "offer-csv-1,sku-csv-1,Valid product,20.50,10.00,RUB,3\n"
        "offer-csv-2,sku-csv-2,=DANGEROUS(),30.00,10.00,RUB,2\n"
        "offer-csv-3,sku-csv-3,Bad money,not-money,10.00,RUB,2\n"
    )

    response = await http_client.post(
        "/api/products/import",
        files={"upload": ("products.csv", content, "text/csv")},
    )

    assert response.status_code == 200
    assert response.json()["success_count"] == 1
    assert response.json()["failure_count"] == 2
    messages = {error["message"] for error in response.json()["errors"]}
    assert "CSV formula-like values are not allowed" in messages
    assert "Invalid decimal amount" in messages

    async with application.state.database.session() as session:
        product = await session.scalar(select(Product).where(Product.offer_id == "offer-csv-1"))
        audits = list((await session.scalars(select(AuditLog))).all())

    assert product is not None
    assert isinstance(product.current_price, Decimal)
    assert product.current_price == Decimal("20.50")
    assert any(audit.action == "product_imported" for audit in audits)
    assert any(audit.action == "product_created" for audit in audits)


@pytest.mark.asyncio
async def test_product_csv_missing_required_header_is_reported(
    client: tuple[AsyncClient, FastAPI],
) -> None:
    http_client, _ = client
    content = "offer_id,sku,name\noffer-1,sku-1,Missing price\n"

    response = await http_client.post(
        "/api/products/import",
        files={"upload": ("products.csv", content, "text/csv")},
    )

    assert response.status_code == 200
    assert response.json()["success_count"] == 0
    assert response.json()["failure_count"] == 1
    assert response.json()["errors"][0]["field"] == "current_price"


@pytest.mark.asyncio
async def test_configured_admin_token_protects_writes(
    client: tuple[AsyncClient, FastAPI],
) -> None:
    http_client, application = client
    application.state.settings.admin_api_token = SecretStr("configured-admin-token")

    denied = await http_client.post("/api/products", json=_product_payload())
    allowed = await http_client.post(
        "/api/products",
        json=_product_payload(),
        headers={"X-Admin-Token": "configured-admin-token"},
    )

    assert denied.status_code == 403
    assert denied.json()["error"]["code"] == "forbidden"
    assert allowed.status_code == 201
