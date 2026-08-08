"""Integration coverage for the unfrozen portable runtime contract."""

from __future__ import annotations

import os
import sqlite3
from collections.abc import Iterator
from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient

from app.config import get_settings
from app.main import create_app
from portable import launcher

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def portable_runtime(tmp_path: Path) -> Iterator[launcher.PortableRuntime]:
    original_environment = dict(os.environ)
    original_directory = Path.cwd()
    try:
        os.environ.update(
            {
                "OZON_PORTABLE_PORT": "18003",
                "OZON_ALLOW_REAL_NETWORK": "true",
                "OZON_READ_ONLY_MODE": "false",
                "OZON_LIVE_MODE": "true",
                "REPRICING_DRY_RUN": "false",
                "REMOTE_IMAGE_DOWNLOAD_ENABLED": "true",
            }
        )
        yield launcher.prepare_runtime(
            data_root=tmp_path,
            resource_root=ROOT,
            password_provider=lambda: "PortableTest#2026",
        )
    finally:
        os.chdir(original_directory)
        os.environ.clear()
        os.environ.update(original_environment)
        get_settings.cache_clear()


@pytest.mark.asyncio
async def test_portable_runtime_health_admin_sqlite_and_repricing_fail_closed(
    portable_runtime: launcher.PortableRuntime,
) -> None:
    settings = get_settings()
    application = create_app(settings)
    async with application.router.lifespan_context(application):
        transport = ASGITransport(app=application)
        async with AsyncClient(transport=transport, base_url="http://testserver") as client:
            health = await client.get("/health")
            assert health.status_code == 200
            health_body = health.json()
            assert health_body["database"] == "healthy"
            assert health_body["migration"] == "current"
            assert health_body["real_network_allowed"] is False
            assert health_body["ozon_read_only"] is True
            assert health_body["live_mode"] is False
            assert health_body["repricing_dry_run"] is True

            admin = await client.get("/admin/login")
            assert admin.status_code == 200
            assert "管理员登录" in admin.text

            product = await client.post(
                "/api/products",
                headers={"X-Admin-Token": portable_runtime.secrets.admin_api_token},
                json={
                    "offer_id": "portable-integration",
                    "sku": "portable-integration",
                    "name": "Portable integration product",
                    "current_price": "100.00",
                    "minimum_price": "80.00",
                    "currency": "RUB",
                    "stock": 1,
                    "monitoring_enabled": True,
                    "repricing_enabled": True,
                },
            )
            assert product.status_code == 201
            apply_response = await client.post(
                f"/api/repricing/apply/{product.json()['id']}",
                headers={"X-Admin-Token": portable_runtime.secrets.admin_api_token},
                json={"idempotency_key": "portable-integration-apply"},
            )
            assert apply_response.status_code == 403
            assert apply_response.json()["error"]["code"] == "LIVE_REPRICING_NOT_AVAILABLE"

    with sqlite3.connect(portable_runtime.paths.database) as connection:
        applied_count = connection.execute(
            "SELECT COUNT(*) FROM price_changes WHERE applied_price IS NOT NULL"
        ).fetchone()
    assert applied_count == (0,)
