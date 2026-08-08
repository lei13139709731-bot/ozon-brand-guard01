"""Phase-five incident evidence, report, draft, audit, and path-safety APIs."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi import FastAPI
from httpx import AsyncClient
from sqlalchemy import select

from app.constants import AuditAction
from app.models.audit_log import AuditLog
from tests.helpers_phase_five import seed_phase_five


@pytest.mark.asyncio
async def test_collect_and_list_evidence_api_returns_only_safe_metadata(
    client: tuple[AsyncClient, FastAPI],
    tmp_path: Path,
) -> None:
    http_client, application = client
    seed = await seed_phase_five(application, tmp_path)

    collected = await http_client.post(
        f"/api/incidents/{seed.incident_id}/collect-evidence",
    )
    listed = await http_client.get(f"/api/incidents/{seed.incident_id}/evidence")
    repeated = await http_client.post(
        f"/api/incidents/{seed.incident_id}/collect-evidence",
    )

    assert collected.status_code == 200
    assert collected.json()["created"] == 6
    assert collected.json()["failed"] == 0
    assert listed.status_code == 200
    assert len(listed.json()) == 6
    assert repeated.json()["created"] == 0
    assert repeated.json()["skipped"] == 6
    serialized = json.dumps(listed.json(), ensure_ascii=False)
    assert "file_path" not in serialized
    assert "original_url" not in serialized
    assert str(tmp_path) not in serialized
    assert all(item["resource_id"].startswith("evidence:") for item in listed.json())


@pytest.mark.asyncio
async def test_report_and_appeal_draft_api_round_trip(
    client: tuple[AsyncClient, FastAPI],
    tmp_path: Path,
) -> None:
    http_client, application = client
    seed = await seed_phase_five(application, tmp_path)
    await http_client.post(f"/api/incidents/{seed.incident_id}/collect-evidence")

    generated_report = await http_client.post(
        f"/api/incidents/{seed.incident_id}/generate-report",
        json={"include_pdf": False},
    )
    fetched_report = await http_client.get(f"/api/incidents/{seed.incident_id}/report")
    generated_draft = await http_client.post(
        f"/api/incidents/{seed.incident_id}/generate-appeal-draft",
    )
    fetched_draft = await http_client.get(f"/api/incidents/{seed.incident_id}/appeal-draft")

    assert generated_report.status_code == 200
    assert generated_report.json()["html"]["evidence_type"] == "html_report"
    assert generated_report.json()["pdf"] is None
    assert fetched_report.status_code == 200
    assert fetched_report.json()["html"]["id"] == generated_report.json()["html"]["id"]
    assert generated_draft.status_code == 200
    assert generated_draft.json()["submitted"] is False
    assert "系统不会自动提交" in generated_draft.json()["draft"]
    assert fetched_draft.status_code == 200
    assert fetched_draft.json()["evidence"]["id"] == generated_draft.json()["evidence"]["id"]
    serialized = json.dumps(
        {
            "report": generated_report.json(),
            "draft": generated_draft.json(),
        },
        ensure_ascii=False,
    )
    assert "file_path" not in serialized
    assert str(tmp_path) not in serialized


@pytest.mark.asyncio
async def test_force_regenerates_without_overwriting_history(
    client: tuple[AsyncClient, FastAPI],
    tmp_path: Path,
) -> None:
    http_client, application = client
    seed = await seed_phase_five(application, tmp_path)

    first = await http_client.post(
        f"/api/incidents/{seed.incident_id}/generate-report",
        json={"include_pdf": False},
    )
    forced = await http_client.post(
        f"/api/incidents/{seed.incident_id}/generate-report",
        params={"force": True},
        json={"include_pdf": False},
    )

    assert first.status_code == 200
    assert forced.status_code == 200
    assert first.json()["html"]["id"] != forced.json()["html"]["id"]
    first_name = next(application.state.settings.report_storage_path.iterdir()).name
    assert first_name
    assert len(list(application.state.settings.report_storage_path.glob("*.html"))) == 2


@pytest.mark.asyncio
async def test_unknown_incident_and_missing_artifacts_return_safe_statuses(
    client: tuple[AsyncClient, FastAPI],
) -> None:
    http_client, _ = client

    responses = [
        await http_client.get("/api/incidents/999/evidence"),
        await http_client.post("/api/incidents/999/collect-evidence"),
        await http_client.post(
            "/api/incidents/999/generate-report",
            json={"include_pdf": False},
        ),
        await http_client.get("/api/incidents/999/report"),
        await http_client.post("/api/incidents/999/generate-appeal-draft"),
        await http_client.get("/api/incidents/999/appeal-draft"),
    ]

    assert all(response.status_code == 404 for response in responses)
    assert all("Traceback" not in response.text for response in responses)


@pytest.mark.asyncio
async def test_every_manual_generation_api_creates_audit_logs(
    client: tuple[AsyncClient, FastAPI],
    tmp_path: Path,
) -> None:
    http_client, application = client
    seed = await seed_phase_five(application, tmp_path)

    await http_client.post(f"/api/incidents/{seed.incident_id}/collect-evidence")
    await http_client.post(
        f"/api/incidents/{seed.incident_id}/generate-report",
        json={"include_pdf": False},
    )
    await http_client.post(f"/api/incidents/{seed.incident_id}/generate-appeal-draft")

    async with application.state.database.session() as session:
        actions = set(
            (
                await session.scalars(
                    select(AuditLog.action).where(
                        AuditLog.entity_type == "incident",
                        AuditLog.entity_id == str(seed.incident_id),
                    )
                )
            ).all()
        )

    assert {
        AuditAction.MANUAL_EVIDENCE_COLLECTION.value,
        AuditAction.MANUAL_REPORT_GENERATION.value,
        AuditAction.MANUAL_APPEAL_DRAFT.value,
        AuditAction.EVIDENCE_COLLECTION_STARTED.value,
        AuditAction.EVIDENCE_COLLECTION_COMPLETED.value,
    }.issubset(actions)
