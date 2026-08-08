"""Shared phase-six preparation helpers."""

from __future__ import annotations

import asyncio
from pathlib import Path

from fastapi import FastAPI

from app.constants import RiskLevel
from app.models.incident import Incident
from app.services.appeal_draft_service import AppealDraftService
from app.services.audit_service import AuditContext
from app.services.evidence_service import EvidenceService
from app.services.report_service import ReportService
from tests.helpers_phase_five import PhaseFiveSeed, seed_phase_five

APPROVAL_HEADERS = {
    "X-Admin-Token": "phase-six-admin-token",
    "X-Request-ID": "phase-six-request",
}


def audit_context(actor: str = "test-reviewer") -> AuditContext:
    return AuditContext(
        actor=actor,
        request_id="phase-six-test",
        ip_address="127.0.0.1",
    )


async def prepare_phase_six(
    application: FastAPI,
    tmp_path: Path,
    *,
    with_evidence: bool = True,
    with_report: bool = True,
    with_draft: bool = True,
    risk_level: RiskLevel | None = None,
) -> PhaseFiveSeed:
    await asyncio.to_thread(tmp_path.mkdir, parents=True, exist_ok=True)
    seed = await seed_phase_five(application, tmp_path)
    async with application.state.database.session() as session:
        if risk_level is not None:
            incident = await session.get(Incident, seed.incident_id)
            assert incident is not None
            incident.risk_level = risk_level
        evidence = EvidenceService(
            session,
            application.state.settings,
            audit_context=audit_context(),
        )
        if with_evidence:
            await evidence.collect_incident_evidence(seed.incident_id)
        if with_report:
            await ReportService(
                session,
                application.state.settings,
                audit_context=audit_context(),
            ).generate_report(seed.incident_id, include_pdf=False)
        if with_draft:
            await AppealDraftService(
                session,
                application.state.settings,
                audit_context=audit_context(),
            ).generate(seed.incident_id)
    return seed
