"""Upload size, path, extension, MIME, and body limits."""

from io import BytesIO

import pytest
from starlette.datastructures import Headers, UploadFile

from app.exceptions import UnsafeUploadError
from app.utils.files import read_csv_upload


@pytest.mark.asyncio
async def test_upload_rejects_path_traversal_filename() -> None:
    upload = UploadFile(
        BytesIO(b"header\nvalue\n"),
        filename="../products.csv",
        headers=Headers({"content-type": "text/csv"}),
    )

    with pytest.raises(UnsafeUploadError, match="Path components"):
        await read_csv_upload(upload, max_bytes=1024)


@pytest.mark.asyncio
async def test_upload_rejects_oversized_content() -> None:
    upload = UploadFile(
        BytesIO(b"x" * 1025),
        filename="products.csv",
        headers=Headers({"content-type": "text/csv"}),
    )

    with pytest.raises(UnsafeUploadError, match="exceeds"):
        await read_csv_upload(upload, max_bytes=1024)


@pytest.mark.asyncio
async def test_upload_rejects_extension_and_mime() -> None:
    wrong_extension = UploadFile(
        BytesIO(b"data"),
        filename="payload.py",
        headers=Headers({"content-type": "text/csv"}),
    )
    wrong_mime = UploadFile(
        BytesIO(b"data"),
        filename="payload.csv",
        headers=Headers({"content-type": "application/x-executable"}),
    )

    with pytest.raises(UnsafeUploadError, match=r"Only \.csv"):
        await read_csv_upload(wrong_extension, max_bytes=1024)
    with pytest.raises(UnsafeUploadError, match="Unsupported CSV"):
        await read_csv_upload(wrong_mime, max_bytes=1024)


@pytest.mark.asyncio
async def test_upload_rejects_missing_filename_and_empty_content() -> None:
    missing_name = UploadFile(
        BytesIO(b"data"),
        filename=None,
        headers=Headers({"content-type": "text/csv"}),
    )
    empty = UploadFile(
        BytesIO(b""),
        filename="empty.csv",
        headers=Headers({"content-type": "text/csv"}),
    )

    with pytest.raises(UnsafeUploadError, match="filename is required"):
        await read_csv_upload(missing_name, max_bytes=1024)
    with pytest.raises(UnsafeUploadError, match="empty"):
        await read_csv_upload(empty, max_bytes=1024)
