"""Autoescaped reports, PDF degradation, and neutral draft generation."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi import FastAPI
from httpx import AsyncClient
from sqlalchemy import func, select

from app.config import Settings
from app.constants import EvidenceType
from app.exceptions import EvidenceProcessingError
from app.models.evidence import Evidence
from app.services.appeal_draft_service import AppealDraftService
from app.services.audit_service import AuditContext
from app.services.evidence_service import EvidenceService
from app.services.report_service import ReportService
from tests.helpers_phase_five import seed_phase_five

_FORBIDDEN = {"已确认侵权", "已确认盗图", "假货证据", "非法卖家", "犯罪行为"}


def _context() -> AuditContext:
    return AuditContext(actor="test", request_id="report-test", ip_address="127.0.0.1")


@pytest.mark.asyncio
async def test_html_report_contains_required_safe_sections_and_is_idempotent(
    client: tuple[AsyncClient, FastAPI],
    tmp_path: Path,
) -> None:
    _, application = client
    seed = await seed_phase_five(
        application,
        tmp_path,
        product_name="<script>alert(1)</script> Acme X100",
        sku="token=sku-secret",
        offer_id="api_key=offer-secret",
    )

    async with application.state.database.session() as session:
        evidence_service = EvidenceService(
            session,
            application.state.settings,
            audit_context=_context(),
        )
        await evidence_service.collect_incident_evidence(seed.incident_id)
        service = ReportService(
            session,
            application.state.settings,
            audit_context=_context(),
        )
        first = await service.generate_report(
            seed.incident_id,
            include_pdf=False,
        )
        repeat = await service.generate_report(
            seed.incident_id,
            include_pdf=False,
        )
        forced = await service.generate_report(
            seed.incident_id,
            include_pdf=False,
            force=True,
        )
        html = await evidence_service.read_text(first.html, max_characters=100_000)

        assert first.html.evidence_type is EvidenceType.HTML_REPORT
        assert first.html.id == repeat.html.id
        assert forced.html.id != first.html.id
        assert "风险分数" in html
        assert "风险因素" in html
        assert "SHA-256" in html
        assert "不构成最终侵权认定" in html
        assert "0.968750" in html
        assert "&lt;script&gt;" in html
        assert "<script>" not in html
        assert "secret" not in html
        assert not Path(first.html.file_path).is_absolute()


@pytest.mark.asyncio
async def test_report_handles_empty_evidence_and_missing_optional_fields(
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
        service = ReportService(
            session,
            application.state.settings,
            audit_context=_context(),
        )
        result = await service.generate_report(seed.incident_id, include_pdf=False)
        html = await service.evidence.read_text(result.html, max_characters=100_000)

        assert "当前事件没有可关联的卖家快照" in html
        assert "当前没有相似度结果" in html
        assert result.errors == []


@pytest.mark.asyncio
async def test_missing_template_returns_structured_error(
    client: tuple[AsyncClient, FastAPI],
    tmp_path: Path,
) -> None:
    _, application = client
    seed = await seed_phase_five(application, tmp_path)
    settings = Settings(
        _env_file=None,
        app_env="testing",
        database_url=application.state.settings.database_url,
        scheduler_enabled=False,
        evidence_storage_path=tmp_path / "evidence",
        report_storage_path=tmp_path / "reports",
        report_default_template="missing.html",
    )

    async with application.state.database.session() as session:
        with pytest.raises(EvidenceProcessingError) as captured:
            await ReportService(
                session,
                settings,
                audit_context=_context(),
            ).generate_report(seed.incident_id, include_pdf=False)

    assert captured.value.code == "REPORT_TEMPLATE_MISSING"


@pytest.mark.asyncio
async def test_pdf_success_records_only_valid_pdf(
    client: tuple[AsyncClient, FastAPI],
    tmp_path: Path,
) -> None:
    _, application = client
    seed = await seed_phase_five(application, tmp_path)

    async with application.state.database.session() as session:
        service = ReportService(
            session,
            application.state.settings,
            audit_context=_context(),
        )
        result = await service.generate_report(seed.incident_id, include_pdf=True)

        assert result.pdf is not None
        assert result.pdf.mime_type == "application/pdf"
        assert result.errors == []
        logical_name = Path(result.pdf.file_path).name
        content = (application.state.settings.report_storage_path / logical_name).read_bytes()
        assert content.startswith(b"%PDF-")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("failure", "expected_code"),
    [
        (ModuleNotFoundError("reportlab unavailable"), "PDF_EXPORT_UNAVAILABLE"),
        (RuntimeError("render failed"), "PDF_EXPORT_FAILED"),
    ],
)
async def test_pdf_failure_keeps_html_and_never_fakes_success(
    client: tuple[AsyncClient, FastAPI],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    failure: Exception,
    expected_code: str,
) -> None:
    _, application = client
    seed = await seed_phase_five(application, tmp_path)
    service: ReportService

    async with application.state.database.session() as session:
        service = ReportService(
            session,
            application.state.settings,
            audit_context=_context(),
        )

        def fail_pdf(_context: dict[str, object]) -> bytes:
            raise failure

        monkeypatch.setattr(service, "_render_pdf", fail_pdf)
        result = await service.generate_report(seed.incident_id, include_pdf=True)
        pdf_count = await session.scalar(
            select(func.count())
            .select_from(Evidence)
            .where(Evidence.evidence_type == EvidenceType.PDF_REPORT)
        )

        assert result.html.evidence_type is EvidenceType.HTML_REPORT
        assert result.pdf is None
        assert result.errors[0]["code"] == expected_code
        assert pdf_count == 0


@pytest.mark.asyncio
async def test_appeal_draft_is_neutral_local_only_and_persisted(
    client: tuple[AsyncClient, FastAPI],
    tmp_path: Path,
) -> None:
    _, application = client
    seed = await seed_phase_five(
        application,
        tmp_path,
        product_name="Acme 已确认侵权 X100",
        sku="token=draft-secret",
        offer_id="api_key=draft-secret",
    )

    async with application.state.database.session() as session:
        service = AppealDraftService(
            session,
            application.state.settings,
            audit_context=_context(),
        )
        first, draft = await service.generate(seed.incident_id)
        repeat, repeat_draft = await service.generate(seed.incident_id)
        forced, _ = await service.generate(seed.incident_id, force=True)

        assert first.evidence_type is EvidenceType.APPEAL_DRAFT
        assert first.id == repeat.id
        assert forced.id != first.id
        assert draft == repeat_draft
        assert "Acme" in draft
        assert "Продавец" in draft
        assert "申请平台" in draft
        assert "系统不会自动提交" in draft
        assert "draft-secret" not in draft
        assert not any(phrase in draft for phrase in _FORBIDDEN)
        assert first.metadata_json["draft_only"] is True
        assert first.metadata_json["submitted"] is False
        assert not hasattr(service, "submit")
