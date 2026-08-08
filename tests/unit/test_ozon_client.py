"""MockTransport-only tests for the bounded, read-only Ozon client."""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import replace
from decimal import Decimal
from typing import Any

import httpx
import pytest
from pydantic import SecretStr

from app.clients.ozon_client import OzonClient, OzonRequestContext
from app.clients.ozon_endpoints import (
    OZON_ENDPOINTS,
    OzonEndpointDefinition,
    create_mock_endpoint,
)
from app.config import Settings
from app.constants import AppEnvironment
from app.exceptions import OzonError


def _settings(**updates: object) -> Settings:
    settings = Settings(
        _env_file=None,
        app_env=AppEnvironment.TESTING,
        debug=False,
        secret_key="phase-seven-test-secret",
        scheduler_enabled=False,
        ozon_api_enabled=True,
        ozon_read_only_mode=True,
        ozon_allow_real_network=False,
        ozon_http_max_retries=2,
        ozon_http_retry_base_seconds=0,
        ozon_http_retry_max_seconds=1,
        ozon_sync_page_size=10,
        ozon_sync_max_pages=5,
    )
    return settings.model_copy(update=updates)


def _context(version: str = "mock-v1") -> OzonRequestContext:
    return OzonRequestContext(
        request_id="phase7-request",
        expected_endpoint_version=version,
    )


def _verified_non_mock_endpoint(**updates: Any) -> OzonEndpointDefinition:
    endpoint = OzonEndpointDefinition(
        operation_name="list_products",
        method="POST",
        path="/reviewed/read-only",
        api_version="reviewed-v1",
        access_type="seller_account_own_data",
        read_only=True,
        officially_verified=True,
        verified_at=None,
        documentation_reference="https://example.invalid/review-record",
        request_schema_version="1",
        response_schema_version="1",
    )
    return replace(endpoint, **updates)


async def _assert_request_error(
    settings: Settings,
    endpoint: OzonEndpointDefinition,
    expected_code: str,
    *,
    context: OzonRequestContext | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> None:
    client = OzonClient(settings, transport=transport)
    try:
        with pytest.raises(OzonError) as raised:
            await client.request(endpoint, {}, context or _context(endpoint.api_version))
        assert raised.value.code == expected_code
    finally:
        await client.close()


@pytest.mark.asyncio
async def test_mock_request_uses_only_injected_transport_and_safe_headers() -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json={"ok": True, "items": []})

    client = OzonClient(_settings(), transport=httpx.MockTransport(handler))
    try:
        result = await client.request(
            create_mock_endpoint("list_products"),
            {"cursor": "mock-only"},
            _context(),
        )
    finally:
        await client.close()

    assert result.status_code == 200
    assert result.attempt_count == 1
    assert result.data == {"ok": True, "items": []}
    assert result.elapsed_ms >= Decimal("0")
    assert isinstance(result.elapsed_ms, Decimal)
    assert len(requests) == 1
    assert requests[0].url == httpx.URL("https://api-seller.ozon.ru/mock/list-products")
    assert requests[0].headers["X-Request-ID"] == "phase7-request"
    assert "Authorization" not in requests[0].headers
    assert "Api-Key" not in requests[0].headers
    assert json.loads(requests[0].content) == {"cursor": "mock-only"}


@pytest.mark.asyncio
async def test_unverified_registry_endpoint_fails_before_transport() -> None:
    calls = 0

    def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(200, json={})

    await _assert_request_error(
        _settings(),
        OZON_ENDPOINTS["list_products"],
        "OZON_ENDPOINT_NOT_VERIFIED",
        context=_context("unverified"),
        transport=httpx.MockTransport(handler),
    )
    assert calls == 0


@pytest.mark.asyncio
async def test_unverified_price_update_marker_cannot_reach_transport() -> None:
    calls = 0

    def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(200, json={})

    await _assert_request_error(
        _settings(),
        OZON_ENDPOINTS["update_price"],
        "OZON_ENDPOINT_NOT_VERIFIED",
        context=_context("unverified"),
        transport=httpx.MockTransport(handler),
    )
    assert calls == 0


@pytest.mark.asyncio
async def test_configuration_and_read_only_guards_fail_closed() -> None:
    mock = create_mock_endpoint("list_products")
    transport = httpx.MockTransport(lambda _: httpx.Response(200, json={}))

    await _assert_request_error(
        _settings(ozon_api_enabled=False),
        mock,
        "OZON_API_DISABLED",
        transport=transport,
    )
    await _assert_request_error(
        _settings(ozon_read_only_mode=False),
        mock,
        "OZON_READ_ONLY_REQUIRED",
        transport=transport,
    )
    await _assert_request_error(
        _settings(),
        replace(mock, read_only=False),
        "OZON_ENDPOINT_NOT_READ_ONLY",
        transport=transport,
    )
    await _assert_request_error(
        _settings(),
        replace(mock, method="PATCH"),
        "OZON_ENDPOINT_NOT_READ_ONLY",
        transport=transport,
    )
    await _assert_request_error(
        _settings(),
        mock,
        "OZON_CONFIGURATION_INVALID",
        context=_context("wrong-version"),
        transport=transport,
    )
    await _assert_request_error(
        _settings(),
        replace(mock, path="/mock/unsafe?query=yes"),
        "OZON_CONFIGURATION_INVALID",
        transport=transport,
    )
    await _assert_request_error(
        _settings(),
        mock,
        "OZON_BAD_REQUEST",
        context=OzonRequestContext("", "mock-v1"),
        transport=transport,
    )


@pytest.mark.asyncio
async def test_mock_endpoint_requires_injected_transport_and_mock_namespace() -> None:
    mock = create_mock_endpoint("list_products")
    await _assert_request_error(
        _settings(),
        mock,
        "OZON_REAL_NETWORK_DISABLED",
    )
    await _assert_request_error(
        _settings(),
        replace(mock, path="/outside-mock"),
        "OZON_REAL_NETWORK_DISABLED",
        transport=httpx.MockTransport(lambda _: httpx.Response(200, json={})),
    )

    network_transport = httpx.AsyncHTTPTransport()
    try:
        await _assert_request_error(
            _settings(),
            mock,
            "OZON_REAL_NETWORK_DISABLED",
            transport=network_transport,
        )
    finally:
        await network_transport.aclose()


@pytest.mark.asyncio
async def test_non_mock_endpoint_requires_credentials_network_and_verified_auth() -> None:
    endpoint = _verified_non_mock_endpoint()
    context = _context("reviewed-v1")
    transport = httpx.MockTransport(lambda _: httpx.Response(200, json={}))

    await _assert_request_error(
        _settings(),
        endpoint,
        "OZON_CREDENTIALS_MISSING",
        context=context,
        transport=transport,
    )
    fake_credentials = {
        "ozon_client_id": SecretStr("fake-client"),
        "ozon_api_key": SecretStr("fake-key"),
    }
    await _assert_request_error(
        _settings(**fake_credentials),
        endpoint,
        "OZON_REAL_NETWORK_DISABLED",
        context=context,
        transport=transport,
    )
    await _assert_request_error(
        _settings(ozon_allow_real_network=True, **fake_credentials),
        endpoint,
        "OZON_CONFIGURATION_INVALID",
        context=context,
        transport=transport,
    )


@pytest.mark.asyncio
async def test_closed_client_rejects_calls() -> None:
    client = OzonClient(
        _settings(),
        transport=httpx.MockTransport(lambda _: httpx.Response(200, json={})),
    )
    await client.close()
    await client.close()

    with pytest.raises(OzonError) as raised:
        await client.request(create_mock_endpoint("list_products"), {}, _context())
    assert raised.value.code == "OZON_CONFIGURATION_INVALID"


@pytest.mark.asyncio
async def test_retry_uses_bounded_retry_after_and_emits_safe_events() -> None:
    responses = iter(
        [
            httpx.Response(429, headers={"Retry-After": "999"}),
            httpx.Response(503),
            httpx.Response(200, json={"ok": True}),
        ]
    )
    sleeps: list[float] = []
    events: list[tuple[str, dict[str, Any]]] = []
    context_events: list[tuple[str, dict[str, Any]]] = []

    async def sleep(delay: float) -> None:
        sleeps.append(delay)

    async def event_sink(event: str, details: dict[str, Any]) -> None:
        events.append((event, details))

    async def context_sink(event: str, details: dict[str, Any]) -> None:
        context_events.append((event, details))

    client = OzonClient(
        _settings(),
        transport=httpx.MockTransport(lambda _: next(responses)),
        sleep=sleep,
        random_value=lambda: 0,
        event_sink=event_sink,
    )
    try:
        result = await client.request(
            create_mock_endpoint("list_products"),
            {},
            OzonRequestContext("retry-request", "mock-v1", context_sink),
        )
    finally:
        await client.close()

    assert result.attempt_count == 3
    assert sleeps == [1.0, 0.0]
    assert [event for event, _ in events] == ["rate_limited", "retry", "retry"]
    assert context_events == events
    assert all("fake-key" not in str(details) for _, details in events)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("exception_factory", "expected_code"),
    [
        (
            lambda request: httpx.ConnectTimeout("timeout", request=request),
            "OZON_REQUEST_TIMEOUT",
        ),
        (
            lambda request: httpx.ConnectError("offline", request=request),
            "OZON_CONNECTION_ERROR",
        ),
    ],
)
async def test_transport_failures_stop_after_bounded_retries(
    exception_factory: Callable[[httpx.Request], httpx.TransportError],
    expected_code: str,
) -> None:
    attempts = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        raise exception_factory(request)

    async def no_sleep(_delay: float) -> None:
        return None

    client = OzonClient(
        _settings(),
        transport=httpx.MockTransport(handler),
        sleep=no_sleep,
    )
    try:
        with pytest.raises(OzonError) as raised:
            await client.request(create_mock_endpoint("list_products"), {}, _context())
    finally:
        await client.close()

    assert raised.value.code == expected_code
    assert raised.value.details == {"attempts": 3}
    assert attempts == 3


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("status", "expected_code"),
    [
        (400, "OZON_BAD_REQUEST"),
        (404, "OZON_BAD_REQUEST"),
        (401, "OZON_UNAUTHORIZED"),
        (403, "OZON_FORBIDDEN"),
        (418, "OZON_INVALID_RESPONSE"),
    ],
)
async def test_non_retryable_status_mapping(status: int, expected_code: str) -> None:
    await _assert_request_error(
        _settings(),
        create_mock_endpoint("list_products"),
        expected_code,
        transport=httpx.MockTransport(lambda _: httpx.Response(status)),
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("status", "expected_code"),
    [
        (429, "OZON_RATE_LIMITED"),
        (500, "OZON_RETRY_EXHAUSTED"),
        (502, "OZON_RETRY_EXHAUSTED"),
        (503, "OZON_RETRY_EXHAUSTED"),
        (504, "OZON_RETRY_EXHAUSTED"),
    ],
)
async def test_retryable_status_exhaustion(status: int, expected_code: str) -> None:
    async def no_sleep(_delay: float) -> None:
        return None

    await _assert_request_error(
        _settings(),
        create_mock_endpoint("list_products"),
        expected_code,
        transport=httpx.MockTransport(lambda _: httpx.Response(status)),
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("response", "expected_code"),
    [
        (httpx.Response(200, content=b"not-json"), "OZON_INVALID_RESPONSE"),
        (httpx.Response(200, json=[1, 2]), "OZON_INVALID_RESPONSE"),
        (
            httpx.Response(200, content=b'{"large":"' + b"x" * 2048 + b'"}'),
            "OZON_RESPONSE_TOO_LARGE",
        ),
    ],
)
async def test_invalid_or_oversized_responses_are_rejected(
    response: httpx.Response,
    expected_code: str,
) -> None:
    await _assert_request_error(
        _settings(ozon_http_max_response_bytes=1024),
        create_mock_endpoint("list_products"),
        expected_code,
        transport=httpx.MockTransport(lambda _: response),
    )


@pytest.mark.asyncio
async def test_deep_response_and_invalid_payloads_are_rejected() -> None:
    deep: dict[str, Any] = {}
    cursor = deep
    for _ in range(6):
        child: dict[str, Any] = {}
        cursor["child"] = child
        cursor = child

    await _assert_request_error(
        _settings(ozon_http_max_json_depth=4),
        create_mock_endpoint("list_products"),
        "OZON_INVALID_RESPONSE",
        transport=httpx.MockTransport(lambda _: httpx.Response(200, json=deep)),
    )

    calls = 0

    def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(200, json={})

    client = OzonClient(
        _settings(ozon_http_max_json_depth=4),
        transport=httpx.MockTransport(handler),
    )
    try:
        with pytest.raises(OzonError) as depth_error:
            await client.request(
                create_mock_endpoint("list_products"),
                deep,
                _context(),
            )
        assert depth_error.value.code == "OZON_BAD_REQUEST"

        with pytest.raises(OzonError) as size_error:
            await client.request(
                create_mock_endpoint("list_products"),
                {"large": "x" * (1024 * 1024)},
                _context(),
            )
        assert size_error.value.code == "OZON_BAD_REQUEST"

        recursive: dict[str, Any] = {}
        recursive["self"] = recursive
        with pytest.raises(OzonError) as json_error:
            await client.request(
                create_mock_endpoint("list_products"),
                recursive,
                _context(),
            )
        assert json_error.value.code == "OZON_BAD_REQUEST"
    finally:
        await client.close()

    assert calls == 0


@pytest.mark.asyncio
async def test_mock_pagination_follows_cursors_and_wrapper_methods() -> None:
    requests: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        requests.append(payload)
        if "cursor" not in payload:
            return httpx.Response(
                200,
                json={
                    "records": [{"id": "1"}],
                    "next_cursor": "next-1",
                    "has_next": True,
                },
            )
        return httpx.Response(
            200,
            json={"records": [{"id": "2"}], "has_next": False},
        )

    endpoint = create_mock_endpoint("list_products")
    client = OzonClient(_settings(), transport=httpx.MockTransport(handler))
    try:
        result = await client.list_products(
            endpoint=endpoint,
            request_context=_context(),
            page_size=2,
            max_pages=3,
        )
        info = await client.get_product_info(
            "product-1",
            endpoint=create_mock_endpoint("get_product_info"),
            request_context=_context(),
        )
    finally:
        await client.close()

    assert len(result.pages) == 2
    assert result.errors == ()
    assert requests[:2] == [
        {"limit": 2},
        {"limit": 2, "cursor": "next-1"},
    ]
    assert info.data["records"] == [{"id": "1"}]


@pytest.mark.asyncio
async def test_pagination_reports_duplicate_cursor_page_and_limit_conditions() -> None:
    events: list[str] = []

    async def event_sink(event: str, _details: dict[str, Any]) -> None:
        events.append(event)

    duplicate_client = OzonClient(
        _settings(),
        transport=httpx.MockTransport(
            lambda _: httpx.Response(
                200,
                json={"records": [{"id": "same"}], "next_cursor": "same"},
            )
        ),
        event_sink=event_sink,
    )
    try:
        duplicate = await duplicate_client.list_prices(
            endpoint=create_mock_endpoint("list_prices"),
            request_context=_context(),
            page_size=2,
            max_pages=3,
        )
    finally:
        await duplicate_client.close()
    assert duplicate.errors[0]["reason"] == "duplicate_page"

    page_number = 0

    def unique_handler(_request: httpx.Request) -> httpx.Response:
        nonlocal page_number
        page_number += 1
        return httpx.Response(
            200,
            json={
                "records": [{"id": str(page_number)}],
                "next_cursor": f"cursor-{page_number}",
                "has_next": True,
            },
        )

    limit_client = OzonClient(
        _settings(),
        transport=httpx.MockTransport(unique_handler),
        event_sink=event_sink,
    )
    try:
        limited = await limit_client.list_stocks(
            endpoint=create_mock_endpoint("list_stocks"),
            request_context=_context(),
            page_size=2,
            max_pages=2,
        )
    finally:
        await limit_client.close()
    assert limited.errors == ({"code": "OZON_PAGINATION_LIMIT_REACHED", "page": 2},)
    assert "pagination_limit" in events


@pytest.mark.asyncio
async def test_pagination_rejects_bad_limits_contracts_and_product_ids() -> None:
    endpoint = create_mock_endpoint("list_products")
    client = OzonClient(
        _settings(),
        transport=httpx.MockTransport(lambda _: httpx.Response(200, json={"records": []})),
    )
    try:
        for page_size, max_pages in ((0, 1), (101, 1), (1, 0), (1, 6)):
            with pytest.raises(OzonError) as raised:
                await client.paginate(
                    endpoint,
                    payload=None,
                    page_size=page_size,
                    max_pages=max_pages,
                    request_context=_context(),
                )
            assert raised.value.code == "OZON_BAD_REQUEST"

        with pytest.raises(OzonError) as official:
            await client.paginate(
                OZON_ENDPOINTS["list_products"],
                payload=None,
                page_size=1,
                max_pages=1,
                request_context=_context("unverified"),
            )
        assert official.value.code == "OZON_ENDPOINT_NOT_VERIFIED"

        for product_id in ("", "x" * 129):
            with pytest.raises(OzonError) as bad_id:
                await client.get_product_info(product_id, request_context=_context())
            assert bad_id.value.code == "OZON_BAD_REQUEST"
    finally:
        await client.close()


@pytest.mark.asyncio
async def test_pagination_first_invalid_page_fails_and_later_invalid_page_is_partial() -> None:
    first_client = OzonClient(
        _settings(),
        transport=httpx.MockTransport(lambda _: httpx.Response(200, json={"wrong": []})),
    )
    try:
        with pytest.raises(OzonError) as first_error:
            await first_client.list_products(
                endpoint=create_mock_endpoint("list_products"),
                request_context=_context(),
                page_size=2,
                max_pages=2,
            )
        assert first_error.value.code == "OZON_INVALID_RESPONSE"
    finally:
        await first_client.close()

    responses = iter(
        [
            httpx.Response(
                200,
                json={"records": [{"id": "1"}], "next_cursor": "next", "has_next": True},
            ),
            httpx.Response(200, json={"wrong": []}),
        ]
    )
    later_client = OzonClient(
        _settings(),
        transport=httpx.MockTransport(lambda _: next(responses)),
    )
    try:
        partial = await later_client.list_products(
            endpoint=create_mock_endpoint("list_products"),
            request_context=_context(),
            page_size=2,
            max_pages=2,
        )
    finally:
        await later_client.close()
    assert len(partial.pages) == 1
    assert partial.errors == ({"code": "OZON_INVALID_RESPONSE", "page": 2},)
