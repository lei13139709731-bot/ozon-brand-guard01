"""Shared phase-five database and image fixtures."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

from fastapi import FastAPI
from PIL import Image, ImageDraw

from app.constants import (
    ComparisonType,
    IncidentType,
    RiskLevel,
    SimilarityConfidence,
)
from app.models.incident import Incident
from app.models.product import Product
from app.models.seller import Seller
from app.models.seller_snapshot import SellerSnapshot
from app.models.similarity_result import SimilarityResult


@dataclass(frozen=True, slots=True)
class PhaseFiveSeed:
    incident_id: int
    product_id: int
    seller_id: int
    snapshot_id: int | None
    similarity_ids: tuple[int, ...]
    original_path: Path | None
    suspected_path: Path | None


def create_image(path: Path, *, alternate: bool = False) -> None:
    image = Image.new("RGB", (120, 80), (245, 245, 245))
    draw = ImageDraw.Draw(image)
    draw.rectangle((4, 4, 116, 28), fill=(210, 30, 45))
    draw.ellipse(
        (15 if not alternate else 55, 32, 70 if not alternate else 110, 75),
        fill=(30, 90, 210),
    )
    image.save(path, format="PNG")


async def seed_phase_five(
    application: FastAPI,
    tmp_path: Path,
    *,
    with_images: bool = True,
    with_snapshot: bool = True,
    with_similarities: bool = True,
    product_name: str = "Acme 商品 Смартфон X100",
    sku: str = "SKU-X100",
    offer_id: str | None = None,
) -> PhaseFiveSeed:
    original_path = tmp_path / "original.png" if with_images else None
    suspected_path = tmp_path / "suspected.png" if with_images else None
    if original_path is not None and suspected_path is not None:
        create_image(original_path)
        create_image(suspected_path)

    now = datetime(2026, 7, 24, 10, 0, tzinfo=UTC)
    async with application.state.database.session() as session:
        product = Product(
            offer_id=offer_id or f"phase-five-{uuid4().hex}",
            sku=sku,
            name=product_name,
            description="Owned X100 product description",
            brand="Acme",
            product_url="https://example.test/product?token=secret",
            primary_image_url="https://example.test/original.png?token=secret",
            original_image_path=str(original_path) if original_path is not None else None,
            current_price=Decimal("100.00"),
            minimum_price=Decimal("80.00"),
            currency="RUB",
            stock=10,
            monitoring_enabled=True,
        )
        seller = Seller(
            external_seller_id=f"seller-{uuid4().hex}",
            seller_name="Продавец 示例 Seller",
            seller_url="https://example.test/seller?token=secret",
            first_seen_at=now,
            last_seen_at=now,
        )
        session.add_all([product, seller])
        await session.flush()

        snapshot: SellerSnapshot | None = None
        if with_snapshot:
            snapshot = SellerSnapshot(
                product_id=product.id,
                seller_id=seller.id,
                import_batch_id=f"batch-{uuid4().hex}",
                observed_price=Decimal("91.50"),
                currency="RUB",
                stock_status="in_stock",
                offer_url="https://example.test/offer?token=secret",
                title="ACME 商品 Смартфон X100",
                description="Similar product description",
                brand="ACME",
                image_url="https://example.test/suspected.png?token=secret",
                local_image_path=(str(suspected_path) if suspected_path is not None else None),
                source="manual_authorized_export",
                source_reference="ticket-phase-five",
                captured_at=now,
                raw_payload={
                    "title": "ACME X100",
                    "api_key": "must-be-redacted",
                    "password": "must-be-redacted",
                },
            )
            session.add(snapshot)
            await session.flush()

        incident = Incident(
            product_id=product.id,
            seller_id=seller.id,
            incident_type=IncidentType.IMAGE_SIMILARITY,
            title="检测到较高的图片相似信号",
            description="相似度结果仅供人工核验, 不构成最终结论。",
            risk_score=65,
            risk_level=RiskLevel.HIGH,
            risk_factors_json={
                "score": 65,
                "level": "high",
                "confidence": "high",
                "factors": [
                    {
                        "code": "image_similarity",
                        "score": 35,
                        "reason": "感知哈希相似度超过阈值, 建议人工核验。",
                        "evidence": {"algorithm": "phash", "version": "1"},
                    },
                    {
                        "code": "title_similarity",
                        "score": 15,
                        "reason": "标准化标题相似度超过阈值。",
                        "evidence": {"algorithm": "title_composite", "version": "1"},
                    },
                ],
            },
            deduplication_key=uuid4().hex,
            occurrence_count=1,
            first_detected_at=now,
            last_detected_at=now,
        )
        session.add(incident)
        await session.flush()

        similarity_ids: list[int] = []
        if snapshot is not None and with_similarities:
            definitions = (
                (ComparisonType.IMAGE_PHASH, "phash", Decimal("0.968750")),
                (ComparisonType.TITLE_SIMILARITY, "title_composite", Decimal("0.930000")),
                (
                    ComparisonType.DESCRIPTION_SIMILARITY,
                    "description_composite",
                    Decimal("0.870000"),
                ),
                (ComparisonType.BRAND_SIMILARITY, "brand_composite", Decimal("1.000000")),
            )
            for comparison_type, algorithm, score in definitions:
                similarity = SimilarityResult(
                    product_id=product.id,
                    seller_snapshot_id=snapshot.id,
                    comparison_type=comparison_type,
                    source_reference=f"product:{product.id}",
                    target_reference=f"snapshot:{snapshot.id}",
                    algorithm=algorithm,
                    algorithm_version="1",
                    similarity_score=score,
                    threshold=Decimal("0.850000"),
                    matched=True,
                    confidence=SimilarityConfidence.HIGH,
                    source_hash="a" * 64,
                    target_hash="b" * 64,
                    normalized_source_text="acme x100 source",
                    normalized_target_text="acme x100 target",
                    metadata_json={"explainable": True},
                )
                session.add(similarity)
                await session.flush()
                similarity_ids.append(similarity.id)
            incident.risk_factors_json["factors"][0]["evidence"]["similarity_result_id"] = (
                similarity_ids[0]
            )

        return PhaseFiveSeed(
            incident_id=incident.id,
            product_id=product.id,
            seller_id=seller.id,
            snapshot_id=snapshot.id if snapshot is not None else None,
            similarity_ids=tuple(similarity_ids),
            original_path=original_path,
            suspected_path=suspected_path,
        )
