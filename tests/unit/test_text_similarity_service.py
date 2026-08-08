"""Unicode normalization and explainable text similarity tests."""

from decimal import Decimal

import pytest

from app.config import Settings
from app.constants import SimilarityConfidence
from app.services.text_similarity_service import TextSimilarityService


@pytest.fixture
def service() -> TextSimilarityService:
    return TextSimilarityService(Settings(_env_file=None))


@pytest.mark.parametrize(
    ("source", "target"),
    [
        ("Смартфон Ozon X-100 128 ГБ", "Смартфон Ozon X-100 128 ГБ"),
        ("Premium Product X100", "premium product x100"),
        ("Product   X100", "Product X100"),
        ("Product, X100!", "Product X100"),
        ("商品 X100 规格 128GB", "商品 X100 规格 128GB"),
        ("\uff21\uff23\uff2d\uff25 X100", "ACME X100"),
    ],
)
def test_equivalent_multilingual_text_is_highly_similar(
    service: TextSimilarityService,
    source: str,
    target: str,
) -> None:
    result = service.compare_title(source, target)

    assert result.similarity_score is not None
    assert result.similarity_score >= Decimal("0.85")
    assert result.matched is True


def test_model_numbers_are_preserved_and_different_models_reduce_score(
    service: TextSimilarityService,
) -> None:
    same = service.compare_title("Device X-100 128GB", "Device X100 128GB")
    different = service.compare_title("Device X-100 128GB", "Device Z900 64GB")

    assert "100" in same.normalized_source
    assert same.similarity_score is not None
    assert different.similarity_score is not None
    assert same.similarity_score > different.similarity_score


def test_storage_unit_spacing_is_normalized(service: TextSimilarityService) -> None:
    result = service.compare_title(
        "Acme Смартфон X100 128GB",
        "ACME смартфон X100 128 GB",
    )

    assert result.similarity_score == Decimal("1.000000")
    assert result.matched is True


def test_completely_different_text_is_low(service: TextSimilarityService) -> None:
    result = service.compare_description(
        "Красный смартфон с памятью 128 ГБ",  # noqa: RUF001
        "Wooden kitchen table with four chairs",
    )

    assert result.similarity_score is not None
    assert result.similarity_score < Decimal("0.40")
    assert result.matched is False


@pytest.mark.parametrize(
    ("source", "target"),
    [
        ("", ""),
        (None, "Product"),
        ("Product", None),
    ],
)
def test_missing_text_never_matches(
    service: TextSimilarityService,
    source: str | None,
    target: str | None,
) -> None:
    result = service.compare_title(source, target)

    assert result.similarity_score is None
    assert result.matched is False
    assert result.error_code == "TEXT_NOT_AVAILABLE"


def test_short_generic_term_has_low_confidence_and_no_match(
    service: TextSimilarityService,
) -> None:
    result = service.compare_title("new", "NEW")

    assert result.similarity_score == 1
    assert result.matched is False
    assert result.confidence is SimilarityConfidence.LOW


def test_unicode_normalization_is_stable(service: TextSimilarityService) -> None:
    composed = "Café Продукт"
    decomposed = "Cafe\u0301 Продукт"

    assert service.normalize(composed) == service.normalize(decomposed)
    assert service.compare_title(composed, decomposed).similarity_score == 1


def test_overlong_text_is_bounded_and_confidence_reduced() -> None:
    service = TextSimilarityService(Settings(_env_file=None, text_similarity_max_chars=100))

    result = service.compare_description("A" * 200, "A" * 200)

    assert len(result.normalized_source) == 100
    assert result.source_truncated is True
    assert result.target_truncated is True
    assert result.confidence is SimilarityConfidence.MEDIUM


def test_all_text_scores_are_bounded_and_explainable(
    service: TextSimilarityService,
) -> None:
    result = service.compare_title("Модель X100 128 GB", "Model X100 128 GB")

    assert result.similarity_score is not None
    assert 0 <= result.similarity_score <= 1
    assert set(result.algorithms) == {
        "sequence_matcher",
        "token_jaccard",
        "normalized_edit",
    }
    assert all(0 <= value <= 1 for value in result.algorithms.values())
    assert result.as_dict()["normalization"]["algorithm_version"] == "1"


def test_brand_similarity_is_explainable_but_not_a_legal_conclusion(
    service: TextSimilarityService,
) -> None:
    result = service.compare_brand("Acme", "ACME")

    assert result.matched is True
    assert result.threshold == Decimal("0.95")
    assert result.algorithm_version == "1"
