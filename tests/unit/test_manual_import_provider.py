"""Manual provider validation without any external network access."""

import asyncio
from decimal import Decimal
from pathlib import Path

import pytest

from app.exceptions import UnsafeUploadError
from app.providers.manual_import import ManualImportProvider


def test_csv_formula_injection_is_rejected() -> None:
    content = b"offer_id,sku,name,current_price\noffer-1,sku-1,@SUM(1+1),10.00\n"

    result = ManualImportProvider().import_products_csv(content)

    assert result.rows == []
    assert result.failed_row_count == 1
    assert result.errors[0].field == "name"


def test_json_numeric_amount_is_parsed_as_decimal() -> None:
    content = (
        b'[{"offer_id":"offer","seller_external_id":"seller","seller_name":"Seller",'
        b'"price":12.34,"captured_at":"2026-07-23T08:00:00Z",'
        b'"source":"manual","source_reference":"ticket"}]'
    )

    result = ManualImportProvider().import_snapshots_json(content)

    assert result.errors == []
    assert result.rows[0].value.price == Decimal("12.34")
    assert result.rows[0].raw_payload["price"] == "12.34"


def test_invalid_json_is_reported() -> None:
    result = ManualImportProvider().import_snapshots_json(b"{invalid")

    assert result.failed_row_count == 1
    assert "Invalid UTF-8 JSON" in result.errors[0].message


def test_manual_provider_never_fetches_external_data() -> None:
    with pytest.raises(UnsafeUploadError, match="cannot fetch external data"):
        asyncio.run(ManualImportProvider().fetch_product_snapshot("https://example.invalid"))


def test_validate_payload_accepts_safe_data_and_rejects_formula() -> None:
    provider = ManualImportProvider()
    payload = {
        "offer_id": "offer",
        "seller_external_id": "seller",
        "seller_name": "Seller",
        "price": "10.00",
        "captured_at": "2026-07-23T08:00:00Z",
        "source": "manual",
        "source_reference": "ticket",
    }

    assert provider.provider_name == "manual_import"
    assert provider.validate_payload(payload).price == Decimal("10.00")
    payload["seller_name"] = "=FORMULA()"
    with pytest.raises(UnsafeUploadError, match="Formula-like"):
        provider.validate_payload(payload)


@pytest.mark.parametrize(
    ("content", "message"),
    [
        (b"{}", "snapshots list"),
        (b"[1]", "must be an object"),
        (b"\xff", "Invalid UTF-8 JSON"),
    ],
)
def test_json_container_errors_are_reported(content: bytes, message: str) -> None:
    result = ManualImportProvider().import_snapshots_json(content)

    assert result.failed_row_count == 1
    assert message in result.errors[0].message


@pytest.mark.parametrize(
    ("content", "message"),
    [
        (b"\xff", "UTF-8"),
        (b"", "header"),
        (b"offer_id,sku,name\none,sku,name\n", "columns"),
        (
            b"offer_id,sku,name,current_price\none,sku,name,10.00,extra\n",
            "more values",
        ),
    ],
)
def test_csv_structure_errors_are_reported(content: bytes, message: str) -> None:
    result = ManualImportProvider().import_products_csv(content)

    assert result.failed_row_count == 1
    assert message in result.errors[0].message


def test_repository_examples_pass_provider_validation() -> None:
    provider = ManualImportProvider()

    products = provider.import_products_csv(Path("examples/products.csv").read_bytes())
    snapshots_csv = provider.import_snapshots_csv(
        Path("examples/seller_snapshots.csv").read_bytes()
    )
    snapshots_json = provider.import_snapshots_json(
        Path("examples/seller_snapshots.json").read_bytes()
    )

    assert len(products.rows) == 2
    assert products.errors == []
    assert len(snapshots_csv.rows) == 2
    assert snapshots_csv.errors == []
    assert len(snapshots_json.rows) == 1
    assert snapshots_json.errors == []
