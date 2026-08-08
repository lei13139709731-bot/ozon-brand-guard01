"""Endpoint registry tests keep every unverified Ozon contract fail-closed."""

from datetime import UTC, datetime

import pytest

from app.clients.ozon_endpoints import (
    OZON_ENDPOINTS,
    OzonEndpointDefinition,
    create_mock_endpoint,
)


def test_official_registry_contains_only_unverified_markers() -> None:
    assert set(OZON_ENDPOINTS) == {
        "list_products",
        "get_product_info",
        "list_prices",
        "list_stocks",
        "update_price",
    }
    for operation, endpoint in OZON_ENDPOINTS.items():
        assert endpoint.operation_name == operation
        assert endpoint.method == "UNVERIFIED"
        assert endpoint.path.startswith("TODO_VERIFY_WITH_OFFICIAL_DOCS:")
        assert endpoint.read_only is (operation != "update_price")
        assert endpoint.officially_verified is False
        assert endpoint.verified_at is None
        assert endpoint.documentation_reference == "https://docs.ozon.ru/api/seller/en/"
        assert endpoint.api_version == "unverified"


def test_mock_endpoint_is_local_read_only_and_not_officially_verified() -> None:
    endpoint = create_mock_endpoint("list_products")

    assert endpoint == OzonEndpointDefinition(
        operation_name="list_products",
        method="POST",
        path="/mock/list-products",
        api_version="mock-v1",
        access_type="mock",
        read_only=True,
        officially_verified=False,
        verified_at=None,
        documentation_reference="mock://local-contract",
        request_schema_version="mock-v1",
        response_schema_version="mock-v1",
    )


def test_mock_endpoint_accepts_only_mock_namespace() -> None:
    endpoint = create_mock_endpoint(
        "list_products",
        path="/mock/custom-products",
        api_version="mock-v2",
    )
    assert endpoint.path == "/mock/custom-products"
    assert endpoint.api_version == "mock-v2"

    with pytest.raises(ValueError, match="under /mock/"):
        create_mock_endpoint("list_products", path="/v1/product/list")


def test_endpoint_definition_preserves_explicit_verification_metadata() -> None:
    verified_at = datetime(2026, 7, 29, tzinfo=UTC)
    endpoint = OzonEndpointDefinition(
        operation_name="example",
        method="GET",
        path="/example",
        api_version="reviewed",
        access_type="seller_account_own_data",
        read_only=True,
        officially_verified=True,
        verified_at=verified_at,
        documentation_reference="https://example.invalid/reference",
        request_schema_version="1",
        response_schema_version="1",
    )

    assert endpoint.verified_at is verified_at
    assert endpoint.officially_verified is True
