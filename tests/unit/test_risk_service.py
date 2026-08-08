"""Explainable risk scoring boundaries and safety caps."""

from decimal import Decimal

import pytest

from app.constants import RiskLevel
from app.services.risk_service import RiskFactor, RiskService


@pytest.mark.parametrize(
    ("score", "expected"),
    [
        (0, RiskLevel.LOW),
        (29, RiskLevel.LOW),
        (30, RiskLevel.MEDIUM),
        (59, RiskLevel.MEDIUM),
        (60, RiskLevel.HIGH),
        (79, RiskLevel.HIGH),
    ],
)
def test_risk_level_boundaries(score: int, expected: RiskLevel) -> None:
    assessment = RiskService.assess([RiskFactor("factor", score, {})])

    assert assessment.score == score
    assert assessment.level is expected


def test_critical_requires_three_independent_factors() -> None:
    two_factors = RiskService.assess(
        [
            RiskFactor("one", 50, {}),
            RiskFactor("two", 50, {}),
        ]
    )
    three_factors = RiskService.assess(
        [
            RiskFactor("one", 35, {}),
            RiskFactor("two", 30, {}),
            RiskFactor("three", 25, {}),
        ]
    )

    assert two_factors.score == 100
    assert two_factors.level is RiskLevel.HIGH
    assert three_factors.level is RiskLevel.CRITICAL


@pytest.mark.parametrize(
    "code",
    [
        "new_seller",
        "abnormal_low_price",
        "image_similarity",
        "title_similarity",
        "description_similarity",
    ],
)
def test_single_signal_cannot_be_high_or_critical(code: str) -> None:
    assessment = RiskService.assess([RiskFactor(code, 100, {})])

    assert assessment.score == 100
    assert assessment.level is RiskLevel.MEDIUM


def test_brand_similarity_alone_is_capped_at_low() -> None:
    assessment = RiskService.assess([RiskFactor("brand_similarity", 100, {})])

    assert assessment.score == 100
    assert assessment.level is RiskLevel.LOW


def test_score_is_clamped_and_confidence_reflects_data_quality() -> None:
    high = RiskService.assess(
        [
            RiskFactor("one", 90, {}),
            RiskFactor("two", 90, {}),
            RiskFactor("three", 90, {}),
        ],
        data_complete=False,
    )
    low = RiskService.assess([RiskFactor("discount", -500, {})])

    assert high.score == 100
    assert high.confidence == "low"
    assert low.score == 0


def test_risk_evidence_serializes_decimal_as_string() -> None:
    assessment = RiskService.assess(
        [
            RiskFactor(
                "abnormal_low_price",
                10,
                {"observed_price": Decimal("12.30"), "values": [Decimal("15.00")]},
            )
        ]
    )

    evidence = assessment.as_dict()["factors"][0]["evidence"]
    assert evidence == {"observed_price": "12.30", "values": ["15.00"]}


def test_authorization_factor_lowers_score_and_confidence() -> None:
    assessment = RiskService.assess(
        [
            RiskFactor("new_seller", 20, {}),
            RiskFactor("authorized_seller", -20, {}, independent=False),
        ]
    )

    assert assessment.score == 0
    assert assessment.level is RiskLevel.LOW
    assert assessment.confidence == "medium"
