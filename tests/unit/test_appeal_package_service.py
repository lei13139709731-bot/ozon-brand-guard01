"""Approved appeal package integrity, contents, and concurrent idempotency."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest
from fastapi import FastAPI
from httpx import AsyncClient
from sqlalchemy import func, select

from app.constants import EvidenceType
from app.exceptions import ApprovalError
from app.models.evidence import Evidence
from app.services.appeal_package_service import AppealPackageService
from app.services.approval_service import ApprovalService
from tests.helpers_phase_six import audit_context, prepare_phase_six
from tests.unit.test_approval_service import _input


@pytest.mark.asyncio
async def test_approved_package_contains_review_manifest_and_preserves_evidence(
    client: tuple[AsyncClient, FastAPI],
    tmp_path: Path,
) -> None:
    _, application = client
    seed = await prepare_phase_six(application, tmp_path)
    async with application.state.database.session() as session:
        before = int(
            await session.scalar(
                select(func.count())
                .select_from(Evidence)
                .where(Evidence.incident_id == seed.incident_id)
            )
            or 0
        )
        await ApprovalService(
            session,
            application.state.settings,
            audit_context=audit_context("package-reviewer"),
        ).approve_incident(
            seed.incident_id,
            _input(
                key="package-service-approval",
                actor="package-reviewer",
                notes="Human notes token=secret were checked against the evidence.",
            ),
        )

    async with application.state.database.session() as session:
        service = AppealPackageService(
            session,
            application.state.settings,
            audit_context=audit_context("package-reviewer"),
        )
        package, manifest, created = await service.generate(
            seed.incident_id,
            idempotency_key="package-service-generation",
        )
        repeated, repeated_manifest, repeated_created = await service.generate(
            seed.incident_id,
            idempotency_key="package-service-generation",
        )

        assert created is True
        assert repeated_created is False
        assert package.id == repeated.id
        assert repeated_manifest == manifest
        assert package.evidence_type is EvidenceType.APPROVED_APPEAL_PACKAGE
        assert manifest["human_approval"]["actor"] == "package-reviewer"
        assert manifest["submitted"] is False
        assert manifest["submission_instruction"] == "需由人工通过官方渠道提交"
        assert manifest["html_report"]["sha256"]
        assert manifest["evidence_manifest"]
        serialized = json.dumps(manifest, ensure_ascii=False)
        assert "secret" not in serialized
        assert str(tmp_path) not in serialized
        assert "file_path" not in serialized

    async with application.state.database.session() as session:
        after = int(
            await session.scalar(
                select(func.count())
                .select_from(Evidence)
                .where(Evidence.incident_id == seed.incident_id)
            )
            or 0
        )
        assert after == before + 1


@pytest.mark.asyncio
async def test_concurrent_package_generation_creates_one_artifact(
    client: tuple[AsyncClient, FastAPI],
    tmp_path: Path,
) -> None:
    _, application = client
    seed = await prepare_phase_six(application, tmp_path)
    async with application.state.database.session() as session:
        await ApprovalService(
            session,
            application.state.settings,
            audit_context=audit_context(),
        ).approve_incident(seed.incident_id, _input(key="concurrent-package-approval"))

    async def generate(actor: str) -> object:
        try:
            async with application.state.database.session() as session:
                return await AppealPackageService(
                    session,
                    application.state.settings,
                    audit_context=audit_context(actor),
                ).generate(
                    seed.incident_id,
                    idempotency_key="concurrent-package-generation",
                )
        except Exception as error:
            return error

    results = await asyncio.gather(generate("package-one"), generate("package-two"))
    successful = [item for item in results if isinstance(item, tuple)]
    assert successful

    async with application.state.database.session() as session:
        packages = list(
            (
                await session.scalars(
                    select(Evidence).where(
                        Evidence.incident_id == seed.incident_id,
                        Evidence.evidence_type == EvidenceType.APPROVED_APPEAL_PACKAGE,
                    )
                )
            ).all()
        )
        assert len(packages) == 1
        assert packages[0].artifact_key == (f"incident:{seed.incident_id}:approved-appeal-package")


@pytest.mark.asyncio
async def test_package_requires_a_reviewed_preliminary_draft(
    client: tuple[AsyncClient, FastAPI],
    tmp_path: Path,
) -> None:
    _, application = client
    seed = await prepare_phase_six(application, tmp_path, with_draft=False)
    async with application.state.database.session() as session:
        await ApprovalService(
            session,
            application.state.settings,
            audit_context=audit_context(),
        ).approve_incident(seed.incident_id, _input(key="package-without-draft-approval"))

    async with application.state.database.session() as session:
        with pytest.raises(ApprovalError) as captured:
            await AppealPackageService(
                session,
                application.state.settings,
                audit_context=audit_context(),
            ).generate(
                seed.incident_id,
                idempotency_key="package-without-draft",
            )
        assert captured.value.code == "APPEAL_DRAFT_REQUIRED"
        count = await session.scalar(
            select(func.count())
            .select_from(Evidence)
            .where(Evidence.evidence_type == EvidenceType.APPROVED_APPEAL_PACKAGE)
        )
        assert count == 0
