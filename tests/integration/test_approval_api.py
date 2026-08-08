"""Authenticated approval workflow, timeline, and approved package APIs."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi import FastAPI
from httpx import AsyncClient
from sqlalchemy import select

from app.constants import AuditAction, IncidentStatus
from app.models.audit_log import AuditLog
from app.models.incident import Incident
from tests.helpers_phase_five import seed_phase_five
from tests.helpers_phase_six import APPROVAL_HEADERS, prepare_phase_six


def _payload(
    key: str,
    *,
    version: int = 1,
    **extra: object,
) -> dict[str, object]:
    return {
        "notes": "Human reviewer verified the available records.",
        "idempotency_key": key,
        "expected_version": version,
        **extra,
    }


@pytest.mark.asyncio
async def test_approval_authentication_is_fail_closed_and_actor_comes_from_token(
    approval_client: tuple[AsyncClient, FastAPI],
    tmp_path: Path,
) -> None:
    http_client, application = approval_client
    seed = await seed_phase_five(application, tmp_path, with_images=False)
    body = _payload("auth-test", actor="untrusted-client")

    missing = await http_client.post(f"/api/incidents/{seed.incident_id}/investigate", json=body)
    query_token = await http_client.post(
        f"/api/incidents/{seed.incident_id}/investigate?X-Admin-Token=phase-six-admin-token",
        json=body,
    )
    forbidden = await http_client.post(
        f"/api/incidents/{seed.incident_id}/investigate",
        json=body,
        headers={"X-Admin-Token": "wrong-token"},
    )
    allowed = await http_client.post(
        f"/api/incidents/{seed.incident_id}/investigate",
        json=body,
        headers=APPROVAL_HEADERS,
    )

    assert missing.status_code == 401
    assert missing.json()["error"]["code"] == "APPROVAL_UNAUTHORIZED"
    assert query_token.status_code == 401
    assert forbidden.status_code == 403
    assert forbidden.json()["error"]["code"] == "APPROVAL_FORBIDDEN"
    assert allowed.status_code == 200
    assert allowed.json()["actor"] == "shared-admin"
    serialized = json.dumps(
        [missing.json(), query_token.json(), forbidden.json(), allowed.json()],
        ensure_ascii=False,
    )
    assert "phase-six-admin-token" not in serialized
    assert "wrong-token" not in serialized
    assert "untrusted-client" not in serialized

    async with application.state.database.session() as session:
        actions = set(
            (
                await session.scalars(
                    select(AuditLog.action).where(AuditLog.entity_id == str(seed.incident_id))
                )
            ).all()
        )
        assert AuditAction.APPROVAL_PERMISSION_DENIED.value in actions
        assert AuditAction.INVESTIGATION_STARTED.value in actions


@pytest.mark.asyncio
async def test_all_review_action_apis_and_timeline(
    approval_client: tuple[AsyncClient, FastAPI],
    tmp_path: Path,
) -> None:
    http_client, application = approval_client

    investigate_seed = await seed_phase_five(
        application,
        tmp_path / "investigate",
        with_images=False,
    )
    investigate = await http_client.post(
        f"/api/incidents/{investigate_seed.incident_id}/investigate",
        json=_payload("api-investigate"),
        headers=APPROVAL_HEADERS,
    )
    reject = await http_client.post(
        f"/api/incidents/{investigate_seed.incident_id}/reject",
        json=_payload("api-reject", version=2, reason="false_positive"),
        headers=APPROVAL_HEADERS,
    )
    reopen = await http_client.post(
        f"/api/incidents/{investigate_seed.incident_id}/reopen",
        json=_payload("api-reopen", version=3, reason="new_evidence"),
        headers=APPROVAL_HEADERS,
    )

    ignore_seed = await seed_phase_five(application, tmp_path / "ignore", with_images=False)
    ignored = await http_client.post(
        f"/api/incidents/{ignore_seed.incident_id}/ignore",
        json=_payload("api-ignore", reason="low_value_signal"),
        headers=APPROVAL_HEADERS,
    )

    resolve_seed = await seed_phase_five(application, tmp_path / "resolve", with_images=False)
    await http_client.post(
        f"/api/incidents/{resolve_seed.incident_id}/investigate",
        json=_payload("api-resolve-investigate"),
        headers=APPROVAL_HEADERS,
    )
    resolved = await http_client.post(
        f"/api/incidents/{resolve_seed.incident_id}/resolve",
        json=_payload("api-resolve", version=2, resolution="manual_review_complete"),
        headers=APPROVAL_HEADERS,
    )
    timeline = await http_client.get(
        f"/api/incidents/{investigate_seed.incident_id}/reviews",
        headers=APPROVAL_HEADERS,
    )

    assert investigate.status_code == 200
    assert investigate.json()["current_status"] == "investigating"
    assert reject.status_code == 200
    assert reject.json()["current_status"] == "rejected"
    assert reopen.status_code == 200
    assert reopen.json()["current_status"] == "reopened"
    assert ignored.status_code == 200
    assert ignored.json()["current_status"] == "ignored"
    assert resolved.status_code == 200
    assert resolved.json()["current_status"] == "resolved"
    assert timeline.status_code == 200
    assert [item["action"] for item in timeline.json()] == [
        "start_investigation",
        "reject",
        "reopen",
    ]
    assert all(
        "request_fingerprint" not in item["decision_metadata_json"] for item in timeline.json()
    )
    async with application.state.database.session() as session:
        actions = set((await session.scalars(select(AuditLog.action))).all())
        assert {
            AuditAction.INVESTIGATION_STARTED.value,
            AuditAction.INCIDENT_REJECTED.value,
            AuditAction.INCIDENT_REOPENED.value,
            AuditAction.INCIDENT_IGNORED.value,
            AuditAction.INCIDENT_RESOLVED.value,
        }.issubset(actions)


@pytest.mark.asyncio
async def test_approve_api_prerequisites_idempotency_and_conflict(
    approval_client: tuple[AsyncClient, FastAPI],
    tmp_path: Path,
) -> None:
    http_client, application = approval_client
    incomplete = await seed_phase_five(application, tmp_path / "incomplete", with_images=False)
    blocked = await http_client.post(
        f"/api/incidents/{incomplete.incident_id}/approve",
        json=_payload("blocked-approve"),
        headers=APPROVAL_HEADERS,
    )
    assert blocked.status_code == 422
    assert set(blocked.json()["error"]["details"]["missing_requirements"]) >= {
        "EVIDENCE_REQUIRED",
        "REPORT_REQUIRED",
    }

    seed = await prepare_phase_six(application, tmp_path / "complete")
    payload = _payload("successful-approve")
    approved = await http_client.post(
        f"/api/incidents/{seed.incident_id}/approve",
        json=payload,
        headers=APPROVAL_HEADERS,
    )
    replay = await http_client.post(
        f"/api/incidents/{seed.incident_id}/approve",
        json=payload,
        headers=APPROVAL_HEADERS,
    )
    conflict = await http_client.post(
        f"/api/incidents/{seed.incident_id}/approve",
        json={
            **payload,
            "notes": "Different human assessment and evidence interpretation.",
        },
        headers=APPROVAL_HEADERS,
    )
    stale = await http_client.post(
        f"/api/incidents/{seed.incident_id}/resolve",
        json=_payload("stale-version", version=1, resolution="completed"),
        headers=APPROVAL_HEADERS,
    )

    assert approved.status_code == 200
    assert approved.json()["current_status"] == "approved"
    assert replay.status_code == 200
    assert replay.json()["review_id"] == approved.json()["review_id"]
    assert replay.json()["warnings"] == ["idempotent_replay"]
    assert conflict.status_code == 409
    assert conflict.json()["error"]["code"] == "IDEMPOTENCY_CONFLICT"
    assert stale.status_code == 409
    assert stale.json()["error"]["code"] == "CONCURRENT_MODIFICATION"


@pytest.mark.asyncio
async def test_approved_appeal_package_api_is_local_safe_and_idempotent(
    approval_client: tuple[AsyncClient, FastAPI],
    tmp_path: Path,
) -> None:
    http_client, application = approval_client
    pending = await prepare_phase_six(application, tmp_path / "pending")
    blocked = await http_client.post(
        f"/api/incidents/{pending.incident_id}/generate-approved-appeal-package",
        json={"idempotency_key": "pending-package"},
        headers=APPROVAL_HEADERS,
    )
    assert blocked.status_code == 409
    assert blocked.json()["error"]["code"] == "APPEAL_PACKAGE_REQUIRES_APPROVAL"

    approved = await http_client.post(
        f"/api/incidents/{pending.incident_id}/approve",
        json=_payload("package-approval"),
        headers=APPROVAL_HEADERS,
    )
    assert approved.status_code == 200
    generated = await http_client.post(
        f"/api/incidents/{pending.incident_id}/generate-approved-appeal-package",
        json={"idempotency_key": "package-generation"},
        headers=APPROVAL_HEADERS,
    )
    repeated = await http_client.post(
        f"/api/incidents/{pending.incident_id}/generate-approved-appeal-package",
        json={"idempotency_key": "package-generation"},
        headers=APPROVAL_HEADERS,
    )
    fetched = await http_client.get(
        f"/api/incidents/{pending.incident_id}/approved-appeal-package",
        headers=APPROVAL_HEADERS,
    )

    assert generated.status_code == 200
    assert repeated.status_code == 200
    assert fetched.status_code == 200
    assert generated.json()["evidence"]["id"] == repeated.json()["evidence"]["id"]
    assert fetched.json()["evidence"]["id"] == generated.json()["evidence"]["id"]
    manifest = generated.json()["manifest"]
    assert manifest["package_type"] == "approved_appeal_package"
    assert manifest["submitted"] is False
    assert manifest["human_approval"]["review_id"] == approved.json()["review_id"]
    assert manifest["approved_appeal_draft"]["source_type"] == "preliminary_appeal_draft"
    assert manifest["approved_appeal_draft"]["approved_copy"] is True
    assert manifest["evidence_manifest"]
    assert all(len(item["sha256"]) == 64 for item in manifest["evidence_manifest"])
    serialized = json.dumps(generated.json(), ensure_ascii=False)
    assert str(tmp_path) not in serialized
    assert "file_path" not in serialized
    assert "phase-six-admin-token" not in serialized
    assert "token=secret" not in serialized
    assert generated.json()["submitted"] is False


@pytest.mark.asyncio
async def test_unknown_incident_and_illegal_transition_are_safe(
    approval_client: tuple[AsyncClient, FastAPI],
    tmp_path: Path,
) -> None:
    http_client, application = approval_client
    missing = await http_client.post(
        "/api/incidents/999999/approve",
        json=_payload("missing-incident"),
        headers=APPROVAL_HEADERS,
    )
    seed = await seed_phase_five(application, tmp_path, with_images=False)
    async with application.state.database.session() as session:
        incident = await session.get(Incident, seed.incident_id)
        assert incident is not None
        incident.status = IncidentStatus.REJECTED
    illegal = await http_client.post(
        f"/api/incidents/{seed.incident_id}/approve",
        json=_payload("illegal-transition"),
        headers=APPROVAL_HEADERS,
    )

    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "INCIDENT_NOT_FOUND"
    assert illegal.status_code == 409
    assert illegal.json()["error"]["code"] == "INVALID_STATUS_TRANSITION"
    serialized = json.dumps([missing.json(), illegal.json()])
    assert "Traceback" not in serialized
    assert str(tmp_path) not in serialized
