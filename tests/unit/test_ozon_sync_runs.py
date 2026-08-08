"""Persistence and Mock synchronization tests for phase seven."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest

import app.models  # noqa: F401
from app.clients.ozon_client import OzonClient, OzonRequestContext
from app.clients.ozon_endpoints import create_mock_endpoint
from app.config import Settings
from app.constants import AppEnvironment, OzonSyncStatus, OzonSyncType
from app.database.base import Base
from app.database.session import DatabaseManager
from app.exceptions import OzonError
from app.models.ozon_sync_run import OzonSyncRun
from app.repositories.ozon_sync_run_repository import OzonSyncRunRepository
from app.schemas.ozon import OzonSyncRunRead
from app.services.ozon_mock_sync_service import OzonMockSyncService


def _settings() -> Settings:
    return Settings(
        _env_file=None,
        app_env=AppEnvironment.TESTING,
        debug=False,
        secret_key="phase-seven-test-secret",
        scheduler_enabled=False,
        ozon_api_enabled=True,
        ozon_read_only_mode=True,
        ozon_allow_real_network=False,
        ozon_http_max_retries=0,
        ozon_sync_page_size=10,
        ozon_sync_max_pages=5,
    )


def _run(
    *,
    sync_type: OzonSyncType,
    status: OzonSyncStatus,
    idempotency_key: str,
    request_id: str,
    active_lock_key: str | None = None,
) -> OzonSyncRun:
    now = datetime.now(UTC)
    return OzonSyncRun(
        sync_type=sync_type,
        status=status,
        dry_run=True,
        network_mode="mock",
        endpoint_name=f"list_{sync_type.value}",
        endpoint_version="mock-v1",
        endpoint_verified=False,
        started_at=now,
        finished_at=now if status is not OzonSyncStatus.RUNNING else None,
        pages_processed=1,
        records_received=1,
        records_created=0,
        records_updated=0,
        records_skipped=1,
        records_failed=0,
        error_summary_json=[],
        checkpoint_json={"contract_validation_only": True},
        request_id=request_id,
        triggered_by="pytest",
        idempotency_key=idempotency_key,
        request_fingerprint="a" * 64,
        active_lock_key=active_lock_key,
    )


@pytest.mark.asyncio
async def test_sync_run_repository_supports_history_lookup_and_running_lock(
    tmp_path: Path,
) -> None:
    manager = DatabaseManager(f"sqlite+aiosqlite:///{tmp_path / 'sync-runs.db'}")
    async with manager.engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)

    async with manager.session() as session:
        repository = OzonSyncRunRepository(session)
        completed = _run(
            sync_type=OzonSyncType.PRODUCTS,
            status=OzonSyncStatus.COMPLETED,
            idempotency_key="products-001",
            request_id="request-001",
        )
        running = _run(
            sync_type=OzonSyncType.PRICES,
            status=OzonSyncStatus.RUNNING,
            idempotency_key="prices-001",
            request_id="request-002",
            active_lock_key="mock:prices",
        )
        repository.add(completed)
        repository.add(running)
        await repository.flush()

        assert await repository.get(completed.id) is completed
        assert await repository.get(999_999) is None
        assert await repository.latest() is running
        assert (
            await repository.get_by_idempotency(
                OzonSyncType.PRODUCTS,
                "products-001",
            )
            is completed
        )
        assert (
            await repository.get_by_idempotency(
                OzonSyncType.PRODUCTS,
                "missing-key",
            )
            is None
        )
        assert await repository.get_running(OzonSyncType.PRICES) is running
        assert await repository.get_running(OzonSyncType.STOCKS) is None

        page = await repository.list(offset=0, limit=1)
        assert page == [running]
        second_page = await repository.list(offset=1, limit=1)
        assert second_page == [completed]

        read = OzonSyncRunRead.model_validate(completed)
        assert read.endpoint_verified is False
        assert read.network_mode == "mock"

    await manager.dispose()


@pytest.mark.asyncio
async def test_mock_product_sync_validates_records_persists_summary_and_replays(
    tmp_path: Path,
) -> None:
    manager = DatabaseManager(f"sqlite+aiosqlite:///{tmp_path / 'mock-sync.db'}")
    async with manager.engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)

    requests = 0

    def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal requests
        requests += 1
        return httpx.Response(
            200,
            json={
                "records": [
                    {
                        "id": 101,
                        "offerId": "offer-101",
                        "name": "Valid Mock product",
                        "price": "12.34",
                    },
                    {
                        "id": 102,
                        "offerId": "offer-102",
                        "price": "1.00",
                    },
                ],
                "has_next": False,
            },
        )

    client = OzonClient(_settings(), transport=httpx.MockTransport(handler))
    try:
        async with manager.session() as session:
            repository = OzonSyncRunRepository(session)
            service = OzonMockSyncService(client, repository)
            endpoint = create_mock_endpoint("list_products")
            context = OzonRequestContext("mock-sync-request", "mock-v1")

            summary = await service.run(
                OzonSyncType.PRODUCTS,
                endpoint,
                request_context=context,
                idempotency_key="products-sync-001",
                triggered_by="pytest",
                page_size=10,
                max_pages=2,
            )
            replay = await service.run(
                OzonSyncType.PRODUCTS,
                endpoint,
                request_context=context,
                idempotency_key="products-sync-001",
                triggered_by="pytest",
                page_size=10,
                max_pages=2,
            )

            stored = await repository.get(summary.sync_run_id)
            assert stored is not None
            assert summary.status is OzonSyncStatus.PARTIAL
            assert summary.pages_processed == 1
            assert summary.records_received == 2
            assert summary.records_skipped == 1
            assert summary.records_failed == 1
            assert summary.records_created == 0
            assert summary.records_updated == 0
            assert summary.errors == [
                {
                    "code": "OZON_RECORD_VALIDATION_FAILED",
                    "page": 1,
                    "record": 2,
                }
            ]
            assert stored.network_mode == "mock"
            assert stored.endpoint_verified is False
            assert stored.active_lock_key is None
            assert stored.finished_at is not None
            assert stored.checkpoint_json == {
                "last_cursor": None,
                "contract_validation_only": True,
            }
            assert len(stored.request_fingerprint) == 64
            assert replay.idempotent_replay is True
            assert replay.sync_run_id == summary.sync_run_id
    finally:
        await client.close()
        await manager.dispose()

    assert requests == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("sync_type", "operation_name", "record"),
    [
        (
            OzonSyncType.PRICES,
            "list_prices",
            {"offer_id": "offer-1", "current_price": "10.25"},
        ),
        (
            OzonSyncType.STOCKS,
            "list_stocks",
            {"offer_id": "offer-1", "stock": 5},
        ),
    ],
)
async def test_mock_price_and_stock_contract_validation_completes(
    tmp_path: Path,
    sync_type: OzonSyncType,
    operation_name: str,
    record: dict[str, object],
) -> None:
    manager = DatabaseManager(f"sqlite+aiosqlite:///{tmp_path / f'{sync_type.value}-sync.db'}")
    async with manager.engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    client = OzonClient(
        _settings(),
        transport=httpx.MockTransport(
            lambda _: httpx.Response(
                200,
                json={"records": [record], "has_next": False},
            )
        ),
    )
    try:
        async with manager.session() as session:
            service = OzonMockSyncService(
                client,
                OzonSyncRunRepository(session),
            )
            summary = await service.run(
                sync_type,
                create_mock_endpoint(operation_name),
                request_context=OzonRequestContext(
                    f"{sync_type.value}-request",
                    "mock-v1",
                ),
                idempotency_key=f"{sync_type.value}-sync-001",
                triggered_by="pytest",
                page_size=10,
                max_pages=1,
            )
            assert summary.status is OzonSyncStatus.COMPLETED
            assert summary.records_received == 1
            assert summary.records_skipped == 1
            assert summary.records_failed == 0
    finally:
        await client.close()
        await manager.dispose()


@pytest.mark.asyncio
async def test_mock_sync_records_client_failure_without_leaving_active_lock(
    tmp_path: Path,
) -> None:
    manager = DatabaseManager(f"sqlite+aiosqlite:///{tmp_path / 'failed-sync.db'}")
    async with manager.engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    client = OzonClient(
        _settings(),
        transport=httpx.MockTransport(lambda _: httpx.Response(200, content=b"invalid")),
    )
    try:
        async with manager.session() as session:
            repository = OzonSyncRunRepository(session)
            service = OzonMockSyncService(client, repository)
            with pytest.raises(OzonError) as raised:
                await service.run(
                    OzonSyncType.PRODUCTS,
                    create_mock_endpoint("list_products"),
                    request_context=OzonRequestContext("failed-request", "mock-v1"),
                    idempotency_key="failed-sync-001",
                    triggered_by="pytest",
                    page_size=10,
                    max_pages=1,
                )
            assert raised.value.code == "OZON_INVALID_RESPONSE"

            stored = await repository.latest()
            assert stored is not None
            assert stored.status is OzonSyncStatus.FAILED
            assert stored.error_summary_json == [{"code": "OZON_INVALID_RESPONSE"}]
            assert stored.active_lock_key is None
            assert stored.finished_at is not None
    finally:
        await client.close()
        await manager.dispose()


@pytest.mark.asyncio
async def test_mock_sync_rejects_unsafe_requests_and_concurrent_run(
    tmp_path: Path,
) -> None:
    manager = DatabaseManager(f"sqlite+aiosqlite:///{tmp_path / 'guards.db'}")
    async with manager.engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    client = OzonClient(
        _settings(),
        transport=httpx.MockTransport(lambda _: httpx.Response(200, json={"records": []})),
    )
    try:
        async with manager.session() as session:
            repository = OzonSyncRunRepository(session)
            service = OzonMockSyncService(client, repository)
            context = OzonRequestContext("guard-request", "mock-v1")
            product_endpoint = create_mock_endpoint("list_products")

            invalid_cases = [
                (
                    OzonSyncType.FULL,
                    product_endpoint,
                    "valid-key-001",
                    "pytest",
                    "OZON_BAD_REQUEST",
                ),
                (
                    OzonSyncType.PRODUCTS,
                    create_mock_endpoint("list_prices"),
                    "valid-key-002",
                    "pytest",
                    "OZON_CONFIGURATION_INVALID",
                ),
                (
                    OzonSyncType.PRODUCTS,
                    product_endpoint,
                    "short",
                    "pytest",
                    "OZON_BAD_REQUEST",
                ),
                (
                    OzonSyncType.PRODUCTS,
                    product_endpoint,
                    "valid-key-003",
                    " ",
                    "OZON_BAD_REQUEST",
                ),
            ]
            for (
                sync_type,
                endpoint,
                idempotency_key,
                actor,
                expected_code,
            ) in invalid_cases:
                with pytest.raises(OzonError) as raised:
                    await service.run(
                        sync_type,
                        endpoint,
                        request_context=context,
                        idempotency_key=idempotency_key,
                        triggered_by=actor,
                        page_size=10,
                        max_pages=1,
                    )
                assert raised.value.code == expected_code

            repository.add(
                _run(
                    sync_type=OzonSyncType.PRODUCTS,
                    status=OzonSyncStatus.RUNNING,
                    idempotency_key="existing-run-001",
                    request_id="existing-request",
                    active_lock_key="mock:products",
                )
            )
            await repository.flush()
            with pytest.raises(OzonError) as concurrent:
                await service.run(
                    OzonSyncType.PRODUCTS,
                    product_endpoint,
                    request_context=context,
                    idempotency_key="new-sync-key-001",
                    triggered_by="pytest",
                    page_size=10,
                    max_pages=1,
                )
            assert concurrent.value.code == "OZON_CONCURRENT_SYNC_REJECTED"
    finally:
        await client.close()
        await manager.dispose()
