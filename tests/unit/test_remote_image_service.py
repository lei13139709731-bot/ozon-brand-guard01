"""SSRF, bounded streaming, redirect, and private-cache security tests."""

from __future__ import annotations

import asyncio
import hashlib
import io
from collections.abc import Callable
from pathlib import Path
from unittest.mock import AsyncMock

import httpx
import pytest
from PIL import Image

from app.config import Settings
from app.exceptions import SimilarityProcessingError
from app.services.image_similarity_service import ImageSimilarityService
from app.services.remote_image_service import RemoteImageRuntime, RemoteImageService

Handler = Callable[[httpx.Request], httpx.Response]


def _png() -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (16, 16), (20, 120, 220)).save(buffer, format="PNG")
    return buffer.getvalue()


@pytest.fixture
async def remote_factory(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> object:
    clients: list[httpx.AsyncClient] = []

    def factory(
        handler: Handler,
        *,
        enabled: bool = True,
        verify_peer: bool = False,
        **overrides: object,
    ) -> RemoteImageService:
        settings = Settings(
            _env_file=None,
            remote_image_download_enabled=enabled,
            image_cache_path=tmp_path / "image-cache",
            **overrides,
        )
        client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        clients.append(client)
        runtime = RemoteImageRuntime(
            client,
            max_concurrency=settings.similarity_task_max_concurrency,
            verify_peer_address=verify_peer,
        )
        service = RemoteImageService(
            settings,
            runtime,
            ImageSimilarityService(settings),
        )
        monkeypatch.setattr(
            service,
            "_resolve_host",
            AsyncMock(return_value={"93.184.216.34"}),
        )
        return service

    yield factory
    for client in clients:
        await client.aclose()


@pytest.mark.asyncio
async def test_remote_download_is_disabled_by_default(
    tmp_path: Path,
) -> None:
    settings = Settings(_env_file=None, image_cache_path=tmp_path)
    client = httpx.AsyncClient(transport=httpx.MockTransport(lambda _: httpx.Response(200)))
    runtime = RemoteImageRuntime(client, max_concurrency=1, verify_peer_address=False)
    service = RemoteImageService(settings, runtime, ImageSimilarityService(settings))

    with pytest.raises(SimilarityProcessingError) as captured:
        await service.download("https://example.com/image.png")
    await client.aclose()

    assert captured.value.code == "REMOTE_DOWNLOAD_DISABLED"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "url",
    [
        "http://localhost/image.png",
        "http://localhost.localdomain/image.png",
        "http://127.0.0.1/image.png",
        "http://10.1.2.3/image.png",
        "http://172.16.1.2/image.png",
        "http://192.168.1.2/image.png",
        "http://169.254.169.254/latest/meta-data",
        "http://[::1]/image.png",
        "http://100.64.0.1/image.png",
        "http://224.0.0.1/image.png",
    ],
)
async def test_local_private_metadata_and_reserved_hosts_are_rejected(
    remote_factory: Callable[..., RemoteImageService],
    url: str,
) -> None:
    service = remote_factory(lambda _: httpx.Response(500))

    with pytest.raises(SimilarityProcessingError) as captured:
        await service.validate_url(url)

    assert captured.value.code in {"UNSAFE_URL_HOST", "UNSAFE_URL_IP"}


@pytest.mark.asyncio
@pytest.mark.parametrize("scheme", ["file", "ftp", "data", "gopher", "javascript", "smb"])
async def test_unsafe_url_schemes_are_rejected(
    remote_factory: Callable[..., RemoteImageService],
    scheme: str,
) -> None:
    service = remote_factory(lambda _: httpx.Response(500))

    with pytest.raises(SimilarityProcessingError) as captured:
        await service.validate_url(f"{scheme}://example.com/image.png")

    assert captured.value.code == "UNSAFE_URL_SCHEME"


@pytest.mark.asyncio
async def test_credentials_and_nonstandard_ports_are_rejected(
    remote_factory: Callable[..., RemoteImageService],
) -> None:
    service = remote_factory(lambda _: httpx.Response(500))

    with pytest.raises(SimilarityProcessingError) as credentials:
        await service.validate_url("https://user:password@example.com/image.png")
    with pytest.raises(SimilarityProcessingError) as port:
        await service.validate_url("https://example.com:8443/image.png")

    assert credentials.value.code == "UNSAFE_URL_HOST"
    assert port.value.code == "UNSAFE_URL_HOST"


@pytest.mark.asyncio
async def test_domain_resolving_to_private_ip_is_rejected(
    remote_factory: Callable[..., RemoteImageService],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service = remote_factory(lambda _: httpx.Response(500))
    monkeypatch.setattr(
        service,
        "_resolve_host",
        AsyncMock(return_value={"93.184.216.34", "10.0.0.2"}),
    )

    with pytest.raises(SimilarityProcessingError) as captured:
        await service.validate_url("https://example.com/image.png")

    assert captured.value.code == "UNSAFE_URL_IP"


@pytest.mark.asyncio
async def test_redirect_to_private_ip_and_https_downgrade_are_rejected(
    remote_factory: Callable[..., RemoteImageService],
) -> None:
    private = remote_factory(
        lambda request: httpx.Response(
            302,
            headers={"location": "http://127.0.0.1/private.png"},
            request=request,
        )
    )
    downgrade = remote_factory(
        lambda request: httpx.Response(
            302,
            headers={"location": "http://example.com/image.png"},
            request=request,
        )
    )

    with pytest.raises(SimilarityProcessingError) as private_error:
        await private.download("https://example.com/start.png")
    with pytest.raises(SimilarityProcessingError) as downgrade_error:
        await downgrade.download("https://example.com/start.png")

    assert private_error.value.code == "UNSAFE_REDIRECT"
    assert downgrade_error.value.code == "UNSAFE_REDIRECT"


@pytest.mark.asyncio
async def test_redirect_limit_is_enforced(
    remote_factory: Callable[..., RemoteImageService],
) -> None:
    service = remote_factory(
        lambda request: httpx.Response(
            302,
            headers={"location": "/next.png"},
            request=request,
        ),
        remote_image_max_redirects=1,
    )

    with pytest.raises(SimilarityProcessingError) as captured:
        await service.download("https://example.com/start.png")

    assert captured.value.code == "UNSAFE_REDIRECT"


@pytest.mark.asyncio
@pytest.mark.parametrize("content_length", ["2048", "-1", "invalid"])
async def test_content_length_is_validated(
    remote_factory: Callable[..., RemoteImageService],
    content_length: str,
) -> None:
    service = remote_factory(
        lambda request: httpx.Response(
            200,
            headers={
                "content-type": "image/png",
                "content-length": content_length,
            },
            content=_png(),
            request=request,
        ),
        remote_image_max_bytes=1024,
    )

    with pytest.raises(SimilarityProcessingError) as captured:
        await service.download("https://example.com/image.png")

    assert captured.value.code == "DOWNLOAD_SIZE_EXCEEDED"


@pytest.mark.asyncio
async def test_streaming_body_limit_is_enforced_without_content_length(
    remote_factory: Callable[..., RemoteImageService],
) -> None:
    service = remote_factory(
        lambda request: httpx.Response(
            200,
            headers={"content-type": "image/png"},
            content=b"x" * 1025,
            request=request,
        ),
        remote_image_max_bytes=1024,
    )

    with pytest.raises(SimilarityProcessingError) as captured:
        await service.download("https://example.com/image.png")

    assert captured.value.code == "DOWNLOAD_SIZE_EXCEEDED"


@pytest.mark.asyncio
@pytest.mark.parametrize("content_type", ["text/html", "application/json", "image/gif"])
async def test_non_image_and_disallowed_content_types_are_rejected(
    remote_factory: Callable[..., RemoteImageService],
    content_type: str,
) -> None:
    service = remote_factory(
        lambda request: httpx.Response(
            200,
            headers={"content-type": content_type},
            content=b"<html>not an image</html>",
            request=request,
        )
    )

    with pytest.raises(SimilarityProcessingError) as captured:
        await service.download("https://example.com/image.png")

    assert captured.value.code == "CONTENT_TYPE_NOT_ALLOWED"


@pytest.mark.asyncio
async def test_corrupted_image_response_is_rejected(
    remote_factory: Callable[..., RemoteImageService],
) -> None:
    service = remote_factory(
        lambda request: httpx.Response(
            200,
            headers={"content-type": "image/png"},
            content=b"not really png",
            request=request,
        )
    )

    with pytest.raises(SimilarityProcessingError) as captured:
        await service.download("https://example.com/image.png")

    assert captured.value.code == "IMAGE_INVALID_FORMAT"


@pytest.mark.asyncio
async def test_timeout_and_unsuccessful_status_are_structured(
    remote_factory: Callable[..., RemoteImageService],
) -> None:
    def timeout_handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timeout", request=request)

    timeout_service = remote_factory(timeout_handler)
    status_service = remote_factory(lambda request: httpx.Response(404, request=request))

    with pytest.raises(SimilarityProcessingError) as timeout:
        await timeout_service.download("https://example.com/image.png")
    with pytest.raises(SimilarityProcessingError) as status:
        await status_service.download("https://example.com/image.png")

    assert timeout.value.code == "DOWNLOAD_TIMEOUT"
    assert status.value.code == "DOWNLOAD_FAILED"


@pytest.mark.asyncio
async def test_cache_deduplicates_sequential_and_concurrent_downloads(
    remote_factory: Callable[..., RemoteImageService],
) -> None:
    calls = 0

    async def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        await asyncio.sleep(0.01)
        return httpx.Response(
            200,
            headers={"content-type": "image/png"},
            content=_png(),
            request=request,
        )

    service = remote_factory(handler)
    first, second = await asyncio.gather(
        service.download("https://example.com/image.png"),
        service.download("https://example.com/image.png"),
    )
    third = await service.download("https://example.com/image.png")

    assert calls == 1
    assert first.path == second.path == third.path
    assert first.sha256 == second.sha256 == third.sha256
    assert first.path.parent == service.settings.image_cache_path.resolve()
    assert second.cache_hit is True
    assert third.cache_hit is True


@pytest.mark.asyncio
async def test_tampered_cache_is_revalidated_and_replaced(
    remote_factory: Callable[..., RemoteImageService],
) -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(
            200,
            headers={"content-type": "image/png"},
            content=_png(),
            request=request,
        )

    service = remote_factory(handler)
    first = await service.download("https://example.com/image.png")
    first.path.write_bytes(b"x" * first.size_bytes)

    second = await service.download("https://example.com/image.png")

    assert calls == 2
    assert second.cache_hit is False
    assert hashlib.sha256(second.path.read_bytes()).hexdigest() == second.sha256


@pytest.mark.asyncio
async def test_peer_address_must_be_verifiable(
    remote_factory: Callable[..., RemoteImageService],
) -> None:
    service = remote_factory(
        lambda request: httpx.Response(
            200,
            headers={"content-type": "image/png"},
            content=_png(),
            request=request,
        ),
        verify_peer=True,
    )

    with pytest.raises(SimilarityProcessingError) as captured:
        await service.download("https://example.com/image.png")

    assert captured.value.code == "UNSAFE_URL_IP"


def test_atomic_write_cleans_temporary_file_on_failure(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    target = tmp_path / ("a" * 64 + ".png")

    def fail_replace(_source: object, _target: object) -> None:
        raise OSError("simulated")

    monkeypatch.setattr("app.services.remote_image_service.os.replace", fail_replace)
    with pytest.raises(OSError, match="simulated"):
        RemoteImageService._atomic_write(target, b"content")

    assert list(tmp_path.glob(".tmp-*.part")) == []
