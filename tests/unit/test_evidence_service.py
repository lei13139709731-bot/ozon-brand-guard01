"""Immutable evidence storage, comparison rendering, and failure isolation."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path, PurePosixPath
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import AsyncClient
from PIL import Image
from sqlalchemy import func, select

from app.constants import AuditAction, EvidenceType
from app.exceptions import EvidenceProcessingError
from app.models.audit_log import AuditLog
from app.models.evidence import Evidence
from app.services.audit_service import AuditContext
from app.services.evidence_service import EvidenceService
from tests.helpers_phase_five import seed_phase_five


def _context() -> AuditContext:
    return AuditContext(actor="test", request_id="phase-five-test", ip_address="127.0.0.1")


def _stored_path(application: FastAPI, evidence: Evidence) -> Path:
    logical = PurePosixPath(evidence.file_path)
    root = (
        application.state.settings.evidence_storage_path
        if logical.parts[0] == "evidence"
        else application.state.settings.report_storage_path
    )
    return root / logical.name


def test_safe_url_removes_credentials_queries_and_invalid_ports() -> None:
    safe = EvidenceService._safe_url(
        "https://user:password@example.test/token=secret/path?api_key=value"
    )

    assert safe is not None
    assert "user" not in safe
    assert "password" not in safe
    assert "secret" not in safe
    assert "api_key" not in safe
    assert EvidenceService._safe_url("https://example.test:99999/path") is None


@pytest.mark.asyncio
async def test_collects_hashed_immutable_evidence_and_is_idempotent(
    client: tuple[AsyncClient, FastAPI],
    tmp_path: Path,
) -> None:
    _, application = client
    seed = await seed_phase_five(application, tmp_path)
    original_before = hashlib.sha256(seed.original_path.read_bytes()).hexdigest()  # type: ignore[union-attr]

    async with application.state.database.session() as session:
        service = EvidenceService(
            session,
            application.state.settings,
            audit_context=_context(),
        )
        first = await service.collect_incident_evidence(seed.incident_id)
        repeat = await service.collect_incident_evidence(seed.incident_id)
        forced = await service.collect_incident_evidence(seed.incident_id, force=True)
        after_force = await service.collect_incident_evidence(seed.incident_id)

        assert first.created == 6
        assert first.failed == 0
        assert repeat.created == 0
        assert repeat.skipped == 6
        assert forced.created == 6
        assert after_force.created == 0
        assert {item.id for item in after_force.evidence} == {item.id for item in forced.evidence}
        assert all(not Path(item.file_path).is_absolute() for item in first.evidence)
        assert all(".." not in PurePosixPath(item.file_path).parts for item in first.evidence)
        assert all(item.file_size > 0 and len(item.sha256) == 64 for item in first.evidence)
        assert all(_stored_path(application, item).is_file() for item in first.evidence)
        assert {item.evidence_type for item in first.evidence} == {
            EvidenceType.JSON_SNAPSHOT,
            EvidenceType.SIMILARITY_SUMMARY,
            EvidenceType.TEXT_COMPARISON,
            EvidenceType.ORIGINAL_IMAGE,
            EvidenceType.SUSPECTED_IMAGE,
            EvidenceType.COMPARISON_IMAGE,
        }
        count = await session.scalar(select(func.count()).select_from(Evidence))
        assert count == 12

    assert hashlib.sha256(seed.original_path.read_bytes()).hexdigest() == original_before  # type: ignore[union-attr]


@pytest.mark.asyncio
async def test_json_evidence_redacts_secrets_and_records_integrity(
    client: tuple[AsyncClient, FastAPI],
    tmp_path: Path,
) -> None:
    _, application = client
    seed = await seed_phase_five(application, tmp_path)

    async with application.state.database.session() as session:
        service = EvidenceService(
            session,
            application.state.settings,
            audit_context=_context(),
        )
        evidence, created = await service.save_json_evidence(
            incident_id=seed.incident_id,
            evidence_type=EvidenceType.DOCUMENT,
            data={"api_key": "secret-value", "nested": {"password": "hidden"}},
            artifact_key="test:redaction",
        )
        path = _stored_path(application, evidence)
        content = path.read_bytes()
        payload = json.loads(content)

        assert created is True
        assert payload["api_key"] == "[REDACTED]"
        assert payload["nested"]["password"] == "[REDACTED]"  # noqa: S105
        assert evidence.sha256 == hashlib.sha256(content).hexdigest()
        assert evidence.file_size == len(content)
        assert evidence.mime_type == "application/json"
        assert not evidence.file_path.startswith(str(tmp_path))


@pytest.mark.asyncio
async def test_missing_images_are_isolated_and_comparison_degrades_safely(
    client: tuple[AsyncClient, FastAPI],
    tmp_path: Path,
) -> None:
    _, application = client
    seed = await seed_phase_five(application, tmp_path, with_images=False)

    async with application.state.database.session() as session:
        result = await EvidenceService(
            session,
            application.state.settings,
            audit_context=_context(),
        ).collect_incident_evidence(seed.incident_id)

        assert result.created == 4
        assert result.failed == 2
        assert {item["code"] for item in result.errors} == {"EVIDENCE_SOURCE_MISSING"}
        comparison = next(
            item for item in result.evidence if item.evidence_type is EvidenceType.COMPARISON_IMAGE
        )
        assert comparison.metadata_json["missing_original_image"] is True
        assert comparison.metadata_json["missing_suspected_image"] is True
        with Image.open(_stored_path(application, comparison)) as image:
            assert image.format == "JPEG"
            assert image.width <= application.state.settings.evidence_image_max_width
            assert image.height <= application.state.settings.evidence_image_max_height


@pytest.mark.asyncio
async def test_missing_snapshot_does_not_abort_other_evidence(
    client: tuple[AsyncClient, FastAPI],
    tmp_path: Path,
) -> None:
    _, application = client
    seed = await seed_phase_five(
        application,
        tmp_path,
        with_snapshot=False,
        with_similarities=False,
    )

    async with application.state.database.session() as session:
        result = await EvidenceService(
            session,
            application.state.settings,
            audit_context=_context(),
        ).collect_incident_evidence(seed.incident_id)

        assert result.created == 4
        assert result.failed == 2
        assert any(item.evidence_type is EvidenceType.ORIGINAL_IMAGE for item in result.evidence)
        assert any(item.evidence_type is EvidenceType.COMPARISON_IMAGE for item in result.evidence)


@pytest.mark.asyncio
async def test_attach_similarity_and_text_evidence_are_linked(
    client: tuple[AsyncClient, FastAPI],
    tmp_path: Path,
) -> None:
    _, application = client
    seed = await seed_phase_five(application, tmp_path)

    async with application.state.database.session() as session:
        service = EvidenceService(
            session,
            application.state.settings,
            audit_context=_context(),
        )
        evidence, created = await service.attach_similarity_evidence(
            seed.similarity_ids[0],
            incident_id=seed.incident_id,
        )
        text, _ = await service.save_text_comparison(
            incident_id=seed.incident_id,
            text="Русский / English / 中文 X100",
            artifact_key="test:multilingual-text",
            seller_snapshot_id=seed.snapshot_id,
            similarity_result_id=seed.similarity_ids[1],
        )

        assert created is True
        assert evidence.similarity_result_id == seed.similarity_ids[0]
        assert evidence.seller_snapshot_id == seed.snapshot_id
        assert text.evidence_type is EvidenceType.TEXT_COMPARISON
        assert "中文" in await service.read_text(text, max_characters=4000)


def test_atomic_write_failure_cleans_temporary_file(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    target = tmp_path / ("a" * 32 + "-" + "b" * 16 + ".json")

    def fail_replace(_source: Any, _target: Any) -> None:
        raise OSError("simulated")

    monkeypatch.setattr("app.services.evidence_service.os.replace", fail_replace)
    with pytest.raises(EvidenceProcessingError) as captured:
        EvidenceService._atomic_write(target, b"content")

    assert captured.value.code == "EVIDENCE_SAVE_FAILED"
    assert list(tmp_path.glob(".evidence-*.tmp")) == []


@pytest.mark.asyncio
async def test_evidence_audit_contains_metadata_not_paths_or_binary(
    client: tuple[AsyncClient, FastAPI],
    tmp_path: Path,
) -> None:
    _, application = client
    seed = await seed_phase_five(application, tmp_path)

    async with application.state.database.session() as session:
        await EvidenceService(
            session,
            application.state.settings,
            audit_context=_context(),
        ).collect_incident_evidence(seed.incident_id)
        logs = list(
            (
                await session.scalars(
                    select(AuditLog).where(
                        AuditLog.action.in_(
                            {
                                AuditAction.EVIDENCE_CREATED.value,
                                AuditAction.EVIDENCE_COLLECTION_STARTED.value,
                                AuditAction.EVIDENCE_COLLECTION_COMPLETED.value,
                            }
                        )
                    )
                )
            ).all()
        )
        serialized = json.dumps(
            [{"before": item.before_data, "after": item.after_data} for item in logs],
            default=str,
        )

        assert logs
        assert str(tmp_path) not in serialized
        assert "PNG" not in serialized
