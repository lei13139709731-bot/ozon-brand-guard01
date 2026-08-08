"""Human approval state machine, prerequisites, idempotency, and concurrency."""

from __future__ import annotations

import asyncio
from pathlib import Path, PurePosixPath

import pytest
from fastapi import FastAPI
from httpx import AsyncClient
from sqlalchemy import func, select

from app.constants import EvidenceType, IncidentStatus, ReviewAction, RiskLevel
from app.exceptions import ApprovalError
from app.models.authorized_seller import AuthorizedSeller
from app.models.evidence import Evidence
from app.models.incident import Incident
from app.models.incident_review import IncidentReview
from app.repositories.incident_review_repository import IncidentReviewRepository
from app.services.approval_service import ApprovalResult, ApprovalService, TransitionInput
from tests.helpers_phase_five import seed_phase_five
from tests.helpers_phase_six import audit_context, prepare_phase_six


def _relaxed_settings(application: FastAPI):
    return application.state.settings.model_copy(
        update={
            "approval_require_evidence": False,
            "approval_require_html_report": False,
            "approval_require_risk_factors": False,
        }
    )


def _input(
    *,
    key: str,
    expected_version: int = 1,
    actor: str = "human-reviewer",
    notes: str | None = "Manual verification notes are complete.",
    reason: str | None = "manual_review",
    extra_confirmation: bool = False,
) -> TransitionInput:
    return TransitionInput(
        actor=actor,
        actor_type="test_human",
        notes=notes,
        idempotency_key=key,
        expected_version=expected_version,
        expected_status=None,
        reason=reason,
        extra_confirmation=extra_confirmation,
    )


async def _perform(
    service: ApprovalService,
    incident_id: int,
    action: ReviewAction,
    transition: TransitionInput,
) -> ApprovalResult:
    methods = {
        ReviewAction.START_INVESTIGATION: service.start_investigation,
        ReviewAction.APPROVE: service.approve_incident,
        ReviewAction.REJECT: service.reject_incident,
        ReviewAction.IGNORE: service.ignore_incident,
        ReviewAction.RESOLVE: service.resolve_incident,
        ReviewAction.REOPEN: service.reopen_incident,
    }
    return await methods[action](incident_id, transition)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("initial", "action", "target"),
    [
        (
            IncidentStatus.PENDING_REVIEW,
            ReviewAction.START_INVESTIGATION,
            IncidentStatus.INVESTIGATING,
        ),
        (IncidentStatus.PENDING_REVIEW, ReviewAction.APPROVE, IncidentStatus.APPROVED),
        (IncidentStatus.PENDING_REVIEW, ReviewAction.REJECT, IncidentStatus.REJECTED),
        (IncidentStatus.PENDING_REVIEW, ReviewAction.IGNORE, IncidentStatus.IGNORED),
        (IncidentStatus.INVESTIGATING, ReviewAction.APPROVE, IncidentStatus.APPROVED),
        (IncidentStatus.INVESTIGATING, ReviewAction.REJECT, IncidentStatus.REJECTED),
        (IncidentStatus.APPROVED, ReviewAction.RESOLVE, IncidentStatus.RESOLVED),
        (IncidentStatus.REJECTED, ReviewAction.REOPEN, IncidentStatus.REOPENED),
        (IncidentStatus.IGNORED, ReviewAction.REOPEN, IncidentStatus.REOPENED),
        (IncidentStatus.RESOLVED, ReviewAction.REOPEN, IncidentStatus.REOPENED),
        (IncidentStatus.REOPENED, ReviewAction.START_INVESTIGATION, IncidentStatus.INVESTIGATING),
        (IncidentStatus.REOPENED, ReviewAction.APPROVE, IncidentStatus.APPROVED),
        (IncidentStatus.REOPENED, ReviewAction.REJECT, IncidentStatus.REJECTED),
        (IncidentStatus.REOPENED, ReviewAction.IGNORE, IncidentStatus.IGNORED),
    ],
)
async def test_allowed_transitions_create_append_only_history(
    client: tuple[AsyncClient, FastAPI],
    tmp_path: Path,
    initial: IncidentStatus,
    action: ReviewAction,
    target: IncidentStatus,
) -> None:
    _, application = client
    seed = await seed_phase_five(
        application,
        tmp_path,
        with_images=False,
        with_snapshot=False,
        with_similarities=False,
    )
    async with application.state.database.session() as session:
        incident = await session.get(Incident, seed.incident_id)
        assert incident is not None
        incident.status = initial

    async with application.state.database.session() as session:
        result = await _perform(
            ApprovalService(
                session,
                _relaxed_settings(application),
                audit_context=audit_context(),
            ),
            seed.incident_id,
            action,
            _input(key=f"transition-{initial.value}-{action.value}"),
        )

        assert result.previous_status is initial
        assert result.current_status is target
        assert result.version == 2

    async with application.state.database.session() as session:
        incident = await session.get(Incident, seed.incident_id)
        reviews = await IncidentReviewRepository(session).list_for_incident(seed.incident_id)
        assert incident is not None
        assert incident.status is target
        assert incident.version == 2
        assert len(reviews) == 1
        assert reviews[0].previous_status is initial
        assert reviews[0].new_status is target


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "initial",
    [
        IncidentStatus.REJECTED,
        IncidentStatus.IGNORED,
        IncidentStatus.RESOLVED,
    ],
)
async def test_closed_incident_cannot_be_approved_without_reopen(
    client: tuple[AsyncClient, FastAPI],
    tmp_path: Path,
    initial: IncidentStatus,
) -> None:
    _, application = client
    seed = await seed_phase_five(application, tmp_path, with_images=False)
    async with application.state.database.session() as session:
        incident = await session.get(Incident, seed.incident_id)
        assert incident is not None
        incident.status = initial

    async with application.state.database.session() as session:
        with pytest.raises(ApprovalError) as captured:
            await ApprovalService(
                session,
                _relaxed_settings(application),
                audit_context=audit_context(),
            ).approve_incident(seed.incident_id, _input(key=f"invalid-{initial.value}"))

        assert captured.value.code == "INVALID_STATUS_TRANSITION"

    async with application.state.database.session() as session:
        incident = await session.get(Incident, seed.incident_id)
        count = await session.scalar(
            select(func.count())
            .select_from(IncidentReview)
            .where(IncidentReview.incident_id == seed.incident_id)
        )
        assert incident is not None
        assert incident.status is initial
        assert count == 0


@pytest.mark.asyncio
async def test_reopen_preserves_original_human_conclusion(
    client: tuple[AsyncClient, FastAPI],
    tmp_path: Path,
) -> None:
    _, application = client
    seed = await seed_phase_five(application, tmp_path, with_images=False)
    settings = _relaxed_settings(application)

    async with application.state.database.session() as session:
        await ApprovalService(
            session,
            settings,
            audit_context=audit_context("reviewer-one"),
        ).reject_incident(seed.incident_id, _input(key="reject-history"))
    async with application.state.database.session() as session:
        await ApprovalService(
            session,
            settings,
            audit_context=audit_context("reviewer-two"),
        ).reopen_incident(
            seed.incident_id,
            _input(key="reopen-history", expected_version=2),
        )

    async with application.state.database.session() as session:
        reviews = await IncidentReviewRepository(session).list_for_incident(seed.incident_id)
        assert [item.action for item in reviews] == [ReviewAction.REJECT, ReviewAction.REOPEN]
        assert reviews[0].notes == "Manual verification notes are complete."
        assert reviews[0].new_status is IncidentStatus.REJECTED
        assert reviews[1].previous_status is IncidentStatus.REJECTED


@pytest.mark.asyncio
async def test_approve_returns_all_missing_requirements_without_state_change(
    client: tuple[AsyncClient, FastAPI],
    tmp_path: Path,
) -> None:
    _, application = client
    seed = await seed_phase_five(application, tmp_path, with_images=False)
    async with application.state.database.session() as session:
        incident = await session.get(Incident, seed.incident_id)
        assert incident is not None
        incident.risk_level = RiskLevel.CRITICAL
        incident.risk_factors_json = {}

    transition = TransitionInput(
        actor="",
        actor_type="test_human",
        notes=None,
        idempotency_key=None,
        expected_version=None,
        expected_status=None,
        extra_confirmation=False,
    )
    async with application.state.database.session() as session:
        with pytest.raises(ApprovalError) as captured:
            await ApprovalService(
                session,
                application.state.settings,
                audit_context=audit_context(),
            ).approve_incident(seed.incident_id, transition)

        assert captured.value.code == "APPROVAL_REQUIREMENTS_NOT_MET"
        missing = set(captured.value.details["missing_requirements"])  # type: ignore[index]
        assert {
            "ACTOR_REQUIRED",
            "NOTES_REQUIRED",
            "IDEMPOTENCY_KEY_REQUIRED",
            "CONCURRENT_MODIFICATION",
            "RISK_FACTORS_REQUIRED",
            "EVIDENCE_REQUIRED",
            "REPORT_REQUIRED",
            "CRITICAL_CONFIRMATION_REQUIRED",
        }.issubset(missing)

    async with application.state.database.session() as session:
        incident = await session.get(Incident, seed.incident_id)
        assert incident is not None
        assert incident.status is IncidentStatus.PENDING_REVIEW
        assert incident.version == 1
        assert await session.scalar(select(func.count()).select_from(IncidentReview)) == 0


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("overrides", "expected_code"),
    [
        ({"actor": ""}, "ACTOR_REQUIRED"),
        ({"notes": None}, "NOTES_REQUIRED"),
        ({"notes": "short"}, "NOTES_TOO_SHORT"),
        ({"idempotency_key": None}, "IDEMPOTENCY_KEY_REQUIRED"),
        ({"expected_version": None, "expected_status": None}, "CONCURRENT_MODIFICATION"),
    ],
)
async def test_common_human_and_concurrency_requirements_are_enforced(
    client: tuple[AsyncClient, FastAPI],
    tmp_path: Path,
    overrides: dict[str, object],
    expected_code: str,
) -> None:
    _, application = client
    seed = await seed_phase_five(application, tmp_path, with_images=False)
    values: dict[str, object] = {
        "actor": "human-reviewer",
        "actor_type": "test_human",
        "notes": "Long enough manual notes.",
        "idempotency_key": "common-requirement",
        "expected_version": 1,
        "expected_status": None,
        "reason": "manual_review",
    }
    values.update(overrides)
    transition = TransitionInput(**values)  # type: ignore[arg-type]

    async with application.state.database.session() as session:
        with pytest.raises(ApprovalError) as captured:
            await ApprovalService(
                session,
                _relaxed_settings(application),
                audit_context=audit_context(),
            ).approve_incident(seed.incident_id, transition)

        assert captured.value.code == expected_code


@pytest.mark.asyncio
async def test_approval_checks_evidence_report_risk_hash_and_critical_confirmation(
    client: tuple[AsyncClient, FastAPI],
    tmp_path: Path,
) -> None:
    _, application = client
    seed = await prepare_phase_six(
        application,
        tmp_path,
        risk_level=RiskLevel.CRITICAL,
    )

    async with application.state.database.session() as session:
        with pytest.raises(ApprovalError) as captured:
            await ApprovalService(
                session,
                application.state.settings,
                audit_context=audit_context(),
            ).approve_incident(
                seed.incident_id,
                _input(key="critical-no-confirmation"),
            )
        assert captured.value.code == "CRITICAL_CONFIRMATION_REQUIRED"

    async with application.state.database.session() as session:
        result = await ApprovalService(
            session,
            application.state.settings,
            audit_context=audit_context(),
        ).approve_incident(
            seed.incident_id,
            _input(key="critical-confirmed", extra_confirmation=True),
        )
        assert result.current_status is IncidentStatus.APPROVED


@pytest.mark.asyncio
async def test_tampered_evidence_blocks_approval(
    client: tuple[AsyncClient, FastAPI],
    tmp_path: Path,
) -> None:
    _, application = client
    seed = await prepare_phase_six(application, tmp_path)
    async with application.state.database.session() as session:
        evidence = await session.scalar(
            select(Evidence)
            .where(
                Evidence.incident_id == seed.incident_id,
                Evidence.evidence_type == EvidenceType.JSON_SNAPSHOT,
            )
            .limit(1)
        )
        assert evidence is not None
        logical = PurePosixPath(evidence.file_path)
        root = application.state.settings.evidence_storage_path
        (root / logical.name).write_bytes(b"tampered")

    async with application.state.database.session() as session:
        with pytest.raises(ApprovalError) as captured:
            await ApprovalService(
                session,
                application.state.settings,
                audit_context=audit_context(),
            ).approve_incident(seed.incident_id, _input(key="tampered-evidence"))
        assert captured.value.code == "EVIDENCE_HASH_INVALID"

    async with application.state.database.session() as session:
        incident = await session.get(Incident, seed.incident_id)
        assert incident is not None
        assert incident.status is IncidentStatus.PENDING_REVIEW


@pytest.mark.asyncio
async def test_authorized_seller_requires_explicit_human_justification(
    client: tuple[AsyncClient, FastAPI],
    tmp_path: Path,
) -> None:
    _, application = client
    seed = await prepare_phase_six(application, tmp_path)
    async with application.state.database.session() as session:
        session.add(
            AuthorizedSeller(
                seller_id=seed.seller_id,
                brand="Acme",
                authorization_reference="phase-six-human-check",
                is_active=True,
            )
        )

    async with application.state.database.session() as session:
        with pytest.raises(ApprovalError) as captured:
            await ApprovalService(
                session,
                application.state.settings,
                audit_context=audit_context(),
            ).approve_incident(seed.incident_id, _input(key="authorized-without-note"))
        assert captured.value.code == "AUTHORIZED_SELLER_REQUIRES_JUSTIFICATION"

    async with application.state.database.session() as session:
        result = await ApprovalService(
            session,
            application.state.settings,
            audit_context=audit_context(),
        ).approve_incident(
            seed.incident_id,
            _input(
                key="authorized-with-note",
                notes="Human verified the whitelist authorization record and supporting scope.",
            ),
        )
        assert result.current_status is IncidentStatus.APPROVED
        assert "AUTHORIZED_SELLER_REQUIRES_HUMAN_JUSTIFICATION" in result.warnings


@pytest.mark.asyncio
async def test_idempotent_replay_and_conflicting_payload(
    client: tuple[AsyncClient, FastAPI],
    tmp_path: Path,
) -> None:
    _, application = client
    seed = await seed_phase_five(application, tmp_path, with_images=False)
    settings = _relaxed_settings(application)
    transition = _input(key="same-approval-key")

    async with application.state.database.session() as session:
        first = await ApprovalService(
            session,
            settings,
            audit_context=audit_context(),
        ).approve_incident(seed.incident_id, transition)
    async with application.state.database.session() as session:
        replay = await ApprovalService(
            session,
            settings,
            audit_context=audit_context(),
        ).approve_incident(seed.incident_id, transition)
        with pytest.raises(ApprovalError) as conflict:
            await ApprovalService(
                session,
                settings,
                audit_context=audit_context(),
            ).approve_incident(
                seed.incident_id,
                _input(key="same-approval-key", notes="Different human findings."),
            )

        assert replay.review_id == first.review_id
        assert replay.warnings == ("idempotent_replay",)
        assert conflict.value.code == "IDEMPOTENCY_CONFLICT"

    async with application.state.database.session() as session:
        assert await session.scalar(select(func.count()).select_from(IncidentReview)) == 1


@pytest.mark.asyncio
async def test_expected_status_can_guard_transition_and_detect_stale_request(
    client: tuple[AsyncClient, FastAPI],
    tmp_path: Path,
) -> None:
    _, application = client
    seed = await seed_phase_five(application, tmp_path, with_images=False)
    settings = _relaxed_settings(application)
    status_guarded = TransitionInput(
        actor="human-reviewer",
        actor_type="test_human",
        notes="Manual status guard verification.",
        idempotency_key="expected-status-success",
        expected_version=None,
        expected_status=IncidentStatus.PENDING_REVIEW,
        reason="manual_review",
    )
    async with application.state.database.session() as session:
        result = await ApprovalService(
            session,
            settings,
            audit_context=audit_context(),
        ).start_investigation(seed.incident_id, status_guarded)
        assert result.current_status is IncidentStatus.INVESTIGATING

    async with application.state.database.session() as session:
        with pytest.raises(ApprovalError) as captured:
            await ApprovalService(
                session,
                settings,
                audit_context=audit_context(),
            ).reject_incident(
                seed.incident_id,
                TransitionInput(
                    actor="human-reviewer",
                    actor_type="test_human",
                    notes="Manual stale status verification.",
                    idempotency_key="expected-status-stale",
                    expected_version=None,
                    expected_status=IncidentStatus.PENDING_REVIEW,
                    reason="false_positive",
                ),
            )
        assert captured.value.code == "CONCURRENT_MODIFICATION"


@pytest.mark.asyncio
async def test_concurrent_approve_and_approve_vs_reject_allow_one_winner(
    client: tuple[AsyncClient, FastAPI],
    tmp_path: Path,
) -> None:
    _, application = client
    settings = _relaxed_settings(application)

    async def run_pair(incident_id: int, second_action: ReviewAction) -> list[object]:
        async def attempt(action: ReviewAction, key: str) -> ApprovalResult:
            async with application.state.database.session() as session:
                return await _perform(
                    ApprovalService(
                        session,
                        settings,
                        audit_context=audit_context(key),
                    ),
                    incident_id,
                    action,
                    _input(key=key),
                )

        return list(
            await asyncio.gather(
                attempt(ReviewAction.APPROVE, f"approve-{incident_id}"),
                attempt(second_action, f"second-{incident_id}"),
                return_exceptions=True,
            )
        )

    first_seed = await seed_phase_five(application, tmp_path / "first", with_images=False)
    first_results = await run_pair(first_seed.incident_id, ReviewAction.APPROVE)
    assert sum(isinstance(item, ApprovalResult) for item in first_results) == 1

    second_seed = await seed_phase_five(application, tmp_path / "second", with_images=False)
    second_results = await run_pair(second_seed.incident_id, ReviewAction.REJECT)
    assert sum(isinstance(item, ApprovalResult) for item in second_results) == 1

    async with application.state.database.session() as session:
        for incident_id in (first_seed.incident_id, second_seed.incident_id):
            count = await session.scalar(
                select(func.count())
                .select_from(IncidentReview)
                .where(IncidentReview.incident_id == incident_id)
            )
            assert count == 1


@pytest.mark.asyncio
async def test_failed_review_insert_rolls_back_status_atomically(
    client: tuple[AsyncClient, FastAPI],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _, application = client
    seed = await seed_phase_five(application, tmp_path, with_images=False)

    async def fail_add(
        _repository: IncidentReviewRepository,
        _review: IncidentReview,
    ) -> IncidentReview:
        raise RuntimeError("simulated review failure")

    monkeypatch.setattr(IncidentReviewRepository, "add", fail_add)
    async with application.state.database.session() as session:
        with pytest.raises(ApprovalError) as captured:
            await ApprovalService(
                session,
                _relaxed_settings(application),
                audit_context=audit_context(),
            ).approve_incident(seed.incident_id, _input(key="atomic-failure"))
        assert captured.value.code == "APPROVAL_TRANSACTION_FAILED"

    async with application.state.database.session() as session:
        incident = await session.get(Incident, seed.incident_id)
        assert incident is not None
        assert incident.status is IncidentStatus.PENDING_REVIEW
        assert incident.version == 1
        assert await session.scalar(select(func.count()).select_from(IncidentReview)) == 0
