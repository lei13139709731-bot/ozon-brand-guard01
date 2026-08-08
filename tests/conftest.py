"""Shared phase-one test fixtures."""

from collections.abc import AsyncIterator
from pathlib import Path

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr

import app.models  # noqa: F401
from app.config import Settings
from app.constants import AppEnvironment
from app.database.base import Base
from app.main import create_app


@pytest.fixture
def test_settings(tmp_path: Path) -> Settings:
    return Settings(
        app_env=AppEnvironment.TESTING,
        debug=False,
        secret_key="test-only-secret",
        database_url=f"sqlite+aiosqlite:///{tmp_path / 'test.db'}",
        scheduler_enabled=False,
        ozon_live_mode=False,
        repricing_dry_run=True,
        evidence_storage_path=tmp_path / "evidence",
        report_storage_path=tmp_path / "reports",
        upload_storage_path=tmp_path / "uploads",
        image_cache_path=tmp_path / "image-cache",
    )


@pytest.fixture
async def client(test_settings: Settings) -> AsyncIterator[tuple[AsyncClient, FastAPI]]:
    application = create_app(test_settings)
    async with application.router.lifespan_context(application):
        async with application.state.database.engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        transport = ASGITransport(app=application)
        async with AsyncClient(transport=transport, base_url="http://testserver") as http_client:
            yield http_client, application


@pytest.fixture
async def approval_client(
    test_settings: Settings,
) -> AsyncIterator[tuple[AsyncClient, FastAPI]]:
    settings = test_settings.model_copy(
        update={"admin_api_token": SecretStr("phase-six-admin-token")}
    )
    application = create_app(settings)
    async with application.router.lifespan_context(application):
        async with application.state.database.engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        transport = ASGITransport(app=application)
        async with AsyncClient(transport=transport, base_url="http://testserver") as http_client:
            yield http_client, application
