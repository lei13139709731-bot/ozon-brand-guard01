"""Strict Ozon read-contract tests, including Decimal and bounded metadata."""

from datetime import UTC, datetime
from decimal import Decimal
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from app.constants import OzonSyncStatus, OzonSyncType
from app.schemas.ozon import (
    OzonConfigurationStatus,
    OzonConfigurationValidationRequest,
    OzonConfigurationValidationResult,
    OzonEndpointStatus,
    OzonPageResult,
    OzonPriceRecord,
    OzonProductRecord,
    OzonRequestResult,
    OzonStockRecord,
    OzonSyncRequest,
    OzonSyncRunPage,
    OzonSyncRunRead,
    OzonSyncSummary,
)


def test_product_record_maps_aliases_normalizes_values_and_keeps_unknowns() -> None:
    record = OzonProductRecord.model_validate(
        {
            "id": 123,
            "offerId": " offer-1 ",
            "sku": 456,
            "name": "Owned product",
            "brand": "Brand",
            "price": "1250.55",
            "currency": "rub",
            "updatedAt": "2026-07-29T08:30:00+03:00",
            "future_field": {"safe": True},
        }
    )

    assert record.external_product_id == "123"
    assert record.offer_id == "offer-1"
    assert record.sku == "456"
    assert record.current_price == Decimal("1250.55")
    assert isinstance(record.current_price, Decimal)
    assert record.currency == "RUB"
    assert record.updated_at == datetime(2026, 7, 29, 5, 30, tzinfo=UTC)
    assert record.raw_metadata == {"future_field": {"safe": True}}


@pytest.mark.parametrize("identifier", [True, 1.5, "", "   "])
def test_product_record_rejects_unstable_identifiers(identifier: object) -> None:
    with pytest.raises(ValidationError):
        OzonProductRecord.model_validate(
            {
                "external_product_id": identifier,
                "offer_id": "offer",
                "name": "Product",
            }
        )


def test_product_and_price_records_reject_float_money() -> None:
    with pytest.raises(ValidationError, match="binary floating point"):
        OzonProductRecord(
            external_product_id="1",
            offer_id="offer",
            name="Product",
            current_price=1.25,
        )
    with pytest.raises(ValidationError, match="binary floating point"):
        OzonPriceRecord(offer_id="offer", current_price=1.25)


def test_price_record_requires_identifier_and_normalizes_naive_time() -> None:
    with pytest.raises(ValidationError, match="identifier"):
        OzonPriceRecord(current_price="10.00")

    record = OzonPriceRecord(
        product_id=12,
        current_price="10.00",
        currency="usd",
        updated_at="2026-07-29T10:00:00",
    )
    assert record.external_product_id == "12"
    assert record.current_price == Decimal("10.00")
    assert record.currency == "USD"
    assert record.updated_at == datetime(2026, 7, 29, 10, 0, tzinfo=UTC)


def test_stock_record_maps_aliases_and_requires_identifier() -> None:
    record = OzonStockRecord.model_validate(
        {
            "offerId": "offer-1",
            "quantity": 4,
            "updatedAt": "2026-07-29T10:00:00Z",
            "warehouse_hint": "mock",
        }
    )
    assert record.offer_id == "offer-1"
    assert record.stock == 4
    assert record.raw_metadata == {"warehouse_hint": "mock"}

    with pytest.raises(ValidationError, match="identifier"):
        OzonStockRecord(stock=1)
    with pytest.raises(ValidationError):
        OzonStockRecord(offer_id="offer", stock=1.0)


def test_unknown_metadata_is_bounded_and_handles_recursive_values() -> None:
    oversized = OzonProductRecord.model_validate(
        {
            "id": "1",
            "offer_id": "offer",
            "name": "Product",
            "unknown": "x" * (20 * 1024),
        }
    )
    assert oversized.raw_metadata["truncated"] is True
    assert oversized.raw_metadata["original_size"] > 16 * 1024

    recursive: dict[str, object] = {}
    recursive["self"] = recursive
    non_json = OzonProductRecord.model_validate(
        {
            "id": "1",
            "offer_id": "offer",
            "name": "Product",
            "unknown": recursive,
        }
    )
    assert non_json.raw_metadata == {
        "truncated": True,
        "reason": "non_json_metadata",
    }


def test_explicit_raw_metadata_is_preserved() -> None:
    record = OzonProductRecord.model_validate(
        {
            "id": "1",
            "offer_id": "offer",
            "name": "Product",
            "raw_metadata": {"source": "mock"},
            "ignored": "value",
        }
    )
    assert record.raw_metadata == {"source": "mock"}


def test_page_contract_maps_aliases_and_enforces_record_bound() -> None:
    page = OzonPageResult.model_validate(
        {
            "items": [{"id": "1"}],
            "nextCursor": "cursor-2",
            "hasNext": True,
            "trace": "mock",
        }
    )
    assert page.records == [{"id": "1"}]
    assert page.next_cursor == "cursor-2"
    assert page.has_next is True
    assert page.raw_metadata == {"trace": "mock"}

    with pytest.raises(ValidationError, match="1000"):
        OzonPageResult(records=[{}] * 1001)


def test_sync_request_is_dry_run_and_bounded() -> None:
    request = OzonSyncRequest(
        expected_endpoint_version="mock-v1",
        idempotency_key="request-123",
    )
    assert request.dry_run is True
    assert request.max_pages is None
    assert request.page_size is None

    for values in (
        {"max_pages": 0},
        {"page_size": 1001},
        {"idempotency_key": "short"},
        {"idempotency_key": "invalid key"},
    ):
        payload = {
            "expected_endpoint_version": "mock-v1",
            "idempotency_key": "request-123",
            **values,
        }
        with pytest.raises(ValidationError):
            OzonSyncRequest.model_validate(payload)


def test_phase_seven_status_and_read_models_serialize() -> None:
    summary = OzonSyncSummary(
        sync_run_id=7,
        sync_type=OzonSyncType.PRODUCTS,
        status=OzonSyncStatus.COMPLETED,
        dry_run=True,
        pages_processed=1,
        records_received=2,
        records_created=0,
        records_updated=0,
        records_skipped=2,
        records_failed=0,
        errors=[],
    )
    endpoint = OzonEndpointStatus(
        operation_name="list_products",
        api_version="unverified",
        read_only=True,
        officially_verified=False,
        verified_at=None,
        documentation_reference="https://docs.ozon.ru/api/seller/en/",
    )
    status = OzonConfigurationStatus(
        api_enabled=False,
        available=False,
        credentials_configured=False,
        client_id_masked=None,
        read_only_mode=True,
        real_network_allowed=False,
        sync_enabled=False,
        scheduler_enabled=False,
        endpoint_verification=[endpoint],
        latest_sync=summary,
    )
    validation_request = OzonConfigurationValidationRequest()
    validation_result = OzonConfigurationValidationResult(
        valid=False,
        network_checked=False,
        failures=["endpoints_unverified"],
    )
    request_result = OzonRequestResult(
        operation_name="list_products",
        request_id="request-1",
        status_code=200,
        attempt_count=1,
        response_bytes=2,
        elapsed_ms=Decimal("1.25"),
        data={},
    )

    assert status.latest_sync == summary
    assert validation_request.network_check is False
    assert validation_result.failures == ["endpoints_unverified"]
    assert request_result.elapsed_ms == Decimal("1.25")

    now = datetime.now(UTC)
    source = SimpleNamespace(
        id=7,
        sync_type=OzonSyncType.PRODUCTS,
        status=OzonSyncStatus.COMPLETED,
        dry_run=True,
        network_mode="mock",
        endpoint_name="list_products",
        endpoint_version="mock-v1",
        endpoint_verified=False,
        started_at=now,
        finished_at=now,
        pages_processed=1,
        records_received=2,
        records_created=0,
        records_updated=0,
        records_skipped=2,
        records_failed=0,
        error_summary_json=[],
        checkpoint_json={"contract_validation_only": True},
        request_id="request-1",
        triggered_by="test",
        created_at=now,
        updated_at=now,
    )
    run_read = OzonSyncRunRead.model_validate(source)
    page = OzonSyncRunPage(items=[run_read], offset=0, limit=10)
    assert page.items[0].network_mode == "mock"
