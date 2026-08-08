"""Perceptual hash stability and hostile image input tests."""

from __future__ import annotations

import hashlib
import io
from decimal import Decimal
from pathlib import Path

import pytest
from PIL import Image, ImageDraw

from app.config import Settings
from app.exceptions import SimilarityProcessingError
from app.services.image_similarity_service import ImageSimilarityService


def _pattern_image(*, reverse: bool = False, alpha: bool = False) -> Image.Image:
    mode = "RGBA" if alpha else "RGB"
    background = (245, 245, 245, 0 if alpha else 255)
    image = Image.new(mode, (96, 64), background)
    draw = ImageDraw.Draw(image)
    if reverse:
        draw.rectangle((0, 0, 30, 63), fill=(20, 30, 200, 255))
        draw.ellipse((50, 8, 94, 52), fill=(220, 30, 40, 255))
    else:
        draw.rectangle((0, 0, 95, 18), fill=(220, 30, 40, 255))
        draw.ellipse((8, 24, 48, 62), fill=(20, 30, 200, 255))
    draw.line((5, 5, 90, 55), fill=(30, 180, 70, 255), width=4)
    return image


def _encode(image: Image.Image, image_format: str = "PNG", **options: object) -> bytes:
    buffer = io.BytesIO()
    image.save(buffer, format=image_format, **options)
    return buffer.getvalue()


@pytest.fixture
def service() -> ImageSimilarityService:
    return ImageSimilarityService(Settings(_env_file=None))


@pytest.mark.parametrize("algorithm", ["phash", "dhash", "ahash"])
def test_identical_image_hashes_are_maximally_similar(
    service: ImageSimilarityService,
    algorithm: str,
) -> None:
    content = _encode(_pattern_image())

    result = service.compare_image_bytes(content, content, algorithms=(algorithm,))

    assert result.algorithms[algorithm].score == 1
    assert result.algorithms[algorithm].distance == 0
    assert result.matched is True


def test_compression_resize_and_small_color_change_remain_similar(
    service: ImageSimilarityService,
) -> None:
    original = _pattern_image()
    png = _encode(original)
    jpeg = _encode(original, "JPEG", quality=72)
    resized = _encode(original.resize((48, 32)).resize((96, 64)))
    tinted = original.copy()
    overlay = Image.new("RGB", tinted.size, (8, 8, 8))
    tinted = Image.blend(tinted, overlay, 0.04)

    compressed = service.compare_image_bytes(png, jpeg)
    scaled = service.compare_image_bytes(png, resized)
    recolored = service.compare_image_bytes(png, _encode(tinted))

    assert compressed.algorithms["phash"].score >= service.settings.image_phash_threshold
    assert scaled.algorithms["phash"].score >= service.settings.image_phash_threshold
    assert recolored.algorithms["phash"].score >= service.settings.image_phash_threshold


def test_structurally_different_images_have_lower_similarity(
    service: ImageSimilarityService,
) -> None:
    source = _encode(_pattern_image())
    target = _encode(_pattern_image(reverse=True))

    result = service.compare_image_bytes(source, target)

    assert result.algorithms["phash"].score < Decimal("0.90")


def test_transparent_png_is_safely_composited(service: ImageSimilarityService) -> None:
    transparent = _encode(_pattern_image(alpha=True))

    result = service.compare_image_bytes(transparent, transparent)

    assert result.similarity_score == 1
    assert result.source.format == "PNG"


def test_exif_orientation_is_applied(service: ImageSimilarityService) -> None:
    original = _pattern_image()
    stored = original.rotate(90, expand=True)
    exif = Image.Exif()
    exif[274] = 6

    result = service.compare_image_bytes(
        _encode(original, "JPEG", quality=95),
        _encode(stored, "JPEG", quality=95, exif=exif),
    )

    assert result.algorithms["phash"].score >= Decimal("0.90")


@pytest.mark.parametrize(
    ("content", "error_code"),
    [
        (b"not an image", "IMAGE_INVALID_FORMAT"),
        (_encode(Image.new("RGB", (10, 10)), "PNG")[:-20], "IMAGE_CORRUPTED"),
        (_encode(Image.new("RGB", (10, 10)), "BMP"), "IMAGE_UNSUPPORTED_TYPE"),
    ],
)
def test_invalid_corrupted_and_unsupported_images_are_rejected(
    service: ImageSimilarityService,
    content: bytes,
    error_code: str,
) -> None:
    with pytest.raises(SimilarityProcessingError) as captured:
        service.compare_image_bytes(content, content)

    assert captured.value.code == error_code


def test_forged_extension_is_rejected(
    service: ImageSimilarityService,
    tmp_path: Path,
) -> None:
    source = tmp_path / "forged.jpg"
    target = tmp_path / "target.png"
    source.write_bytes(_encode(_pattern_image(), "PNG"))
    target.write_bytes(_encode(_pattern_image(), "PNG"))

    with pytest.raises(SimilarityProcessingError) as captured:
        service.compare_local_images(source, target)

    assert captured.value.code == "IMAGE_INVALID_FORMAT"


def test_byte_and_pixel_limits_are_enforced() -> None:
    byte_limited = ImageSimilarityService(Settings(_env_file=None, remote_image_max_bytes=1024))
    pixel_limited = ImageSimilarityService(Settings(_env_file=None, remote_image_max_pixels=100))
    content = _encode(Image.new("RGB", (20, 20)))

    with pytest.raises(SimilarityProcessingError, match="byte limit") as bytes_error:
        byte_limited.compare_image_bytes(b"x" * 1025, b"x" * 1025)
    with pytest.raises(SimilarityProcessingError, match="pixel limit") as pixels_error:
        pixel_limited.compare_image_bytes(content, content)

    assert bytes_error.value.code == "IMAGE_TOO_LARGE"
    assert pixels_error.value.code == "IMAGE_TOO_MANY_PIXELS"


def test_scores_are_bounded_stable_and_source_files_are_unchanged(
    service: ImageSimilarityService,
    tmp_path: Path,
) -> None:
    source = tmp_path / "source.png"
    target = tmp_path / "target.png"
    source.write_bytes(_encode(_pattern_image()))
    target.write_bytes(_encode(_pattern_image(reverse=True)))
    before = hashlib.sha256(source.read_bytes()).hexdigest()

    first = service.compare_local_images(source, target)
    second = service.compare_local_images(source, target)

    assert first.as_dict() == second.as_dict()
    assert all(0 <= item.score <= 1 for item in first.algorithms.values())
    assert hashlib.sha256(source.read_bytes()).hexdigest() == before


def test_missing_file_and_invalid_algorithm_are_structured(
    service: ImageSimilarityService,
    tmp_path: Path,
) -> None:
    content = _encode(_pattern_image())
    with pytest.raises(SimilarityProcessingError) as missing:
        service.compare_local_images(tmp_path / "missing.png", tmp_path / "missing.png")
    with pytest.raises(SimilarityProcessingError) as algorithm:
        service.compare_image_bytes(content, content, algorithms=("random",))

    assert missing.value.code == "IMAGE_NOT_FOUND"
    assert algorithm.value.code == "COMPARISON_FAILED"
