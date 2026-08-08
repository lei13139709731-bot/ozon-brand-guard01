"""HTTP liveness, readiness, and middleware tests."""

from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from app.api.health import expected_migration_head


def _current_migration(application: FastAPI) -> None:
    application.state.database.migration_revision = AsyncMock(
        return_value=expected_migration_head()
    )


@pytest.mark.asyncio
async def test_health_reports_safe_runtime_without_secrets(
    client: tuple[AsyncClient, FastAPI],
) -> None:
    http_client, application = client
    _current_migration(application)
    response = await http_client.get("/health", headers={"X-Request-ID": "known-request"})

    assert response.status_code == 200
    assert response.headers["X-Request-ID"] == "known-request"
    assert response.json() == {
        "status": "healthy",
        "application": "ozon-brand-guard",
        "environment": "testing",
        "database": "healthy",
        "migration": "current",
        "scheduler": "disabled",
        "admin_ui": "enabled",
        "ozon_api_enabled": False,
        "ozon_read_only": True,
        "real_network_allowed": False,
        "repricing_dry_run": True,
        "live_mode": False,
        "storage_status": "writable",
    }
    serialized = response.text.casefold()
    assert "api_key" not in serialized
    assert "secret_key" not in serialized
    assert "database_url" not in serialized


@pytest.mark.asyncio
async def test_liveness_does_not_depend_on_database(
    client: tuple[AsyncClient, FastAPI],
) -> None:
    http_client, application = client
    application.state.database.check_connection = AsyncMock(return_value=False)

    response = await http_client.get("/health/live")

    assert response.status_code == 200
    assert response.json() == {
        "status": "alive",
        "application": "ozon-brand-guard",
    }
    application.state.database.check_connection.assert_not_awaited()


@pytest.mark.asyncio
async def test_readiness_returns_503_when_database_is_unavailable(
    client: tuple[AsyncClient, FastAPI],
) -> None:
    http_client, application = client
    application.state.database.check_connection = AsyncMock(return_value=False)

    response = await http_client.get("/health/ready")

    assert response.status_code == 503
    assert response.json()["status"] == "not_ready"
    assert response.json()["database"] == "unhealthy"
    assert response.json()["migration"] == "unavailable"


@pytest.mark.asyncio
async def test_readiness_rejects_schema_drift_and_recovers(
    client: tuple[AsyncClient, FastAPI],
) -> None:
    http_client, application = client
    application.state.database.migration_revision = AsyncMock(
        side_effect=["old-revision", expected_migration_head()]
    )

    outdated = await http_client.get("/health/ready")
    recovered = await http_client.get("/health/ready")

    assert outdated.status_code == 503
    assert outdated.json()["migration"] == "outdated"
    assert recovered.status_code == 200
    assert recovered.json()["status"] == "ready"


@pytest.mark.asyncio
async def test_readiness_rejects_unwritable_storage(
    client: tuple[AsyncClient, FastAPI],
    tmp_path: Path,
) -> None:
    http_client, application = client
    _current_migration(application)
    blocked = tmp_path / "not-a-directory"
    blocked.write_text("blocked", encoding="utf-8")
    application.state.settings.evidence_storage_path = blocked

    response = await http_client.get("/health/ready")

    assert response.status_code == 503
    assert response.json()["storage_status"] == "unwritable"


@pytest.mark.asyncio
async def test_invalid_request_id_is_replaced(
    client: tuple[AsyncClient, FastAPI],
) -> None:
    http_client, _ = client
    response = await http_client.get("/health/live", headers={"X-Request-ID": "unsafe value\r\n"})

    generated = response.headers["X-Request-ID"]
    assert generated != "unsafe value\r\n"
    assert len(generated) == 32


@pytest.mark.asyncio
async def test_openapi_contains_phase_ten_health_and_repricing_routes(
    client: tuple[AsyncClient, FastAPI],
) -> None:
    http_client, _ = client
    document = (await http_client.get("/openapi.json")).json()

    assert "/health" in document["paths"]
    assert "/health/live" in document["paths"]
    assert "/health/ready" in document["paths"]
    assert "/api/products" in document["paths"]
    assert "/api/products/import" in document["paths"]
    assert "/api/imports/seller-snapshots/json" in document["paths"]
    assert "/api/repricing/apply/{product_id}" in document["paths"]
    assert "/api/repricing/simulate/{product_id}" in document["paths"]
    assert "/api/price-rules" in document["paths"]
