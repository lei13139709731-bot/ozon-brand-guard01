"""Chinese local admin UI integration and safety tests."""

from __future__ import annotations

import re
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from decimal import Decimal

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr
from sqlalchemy import select

from app.admin.security import hash_admin_password
from app.constants import IncidentStatus, IncidentType, RiskLevel
from app.database.base import Base
from app.main import create_app
from app.models.audit_log import AuditLog
from app.models.incident import Incident
from app.models.product import Product
from app.models.seller import Seller
from app.models.seller_snapshot import SellerSnapshot

_PASSWORD = "phase-nine-password"  # noqa: S105 - test-only fixture credential
_TOKEN_PATTERN = re.compile(r'name="(?:csrf_token|login_csrf_token)" value="([^"]+)"')


@pytest.fixture
async def admin_client(test_settings) -> AsyncIterator[tuple[AsyncClient, FastAPI]]:
    settings = test_settings.model_copy(
        update={
            "secret_key": SecretStr("phase-nine-test-signing-secret"),
            "admin_password_hash": SecretStr(
                hash_admin_password(
                    _PASSWORD,
                    iterations=100_000,
                    salt=b"phase-nine-salt!",
                )
            ),
            "admin_login_rate_limit": 2,
            "admin_login_rate_window_seconds": 300,
        }
    )
    application = create_app(settings)
    async with application.router.lifespan_context(application):
        async with application.state.database.engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        transport = ASGITransport(app=application)
        async with AsyncClient(
            transport=transport,
            base_url="http://testserver",
            follow_redirects=False,
        ) as http_client:
            yield http_client, application


def _token(response_text: str) -> str:
    match = _TOKEN_PATTERN.search(response_text)
    assert match is not None
    return match.group(1)


async def _login(client: AsyncClient) -> str:
    page = await client.get("/admin/login")
    assert page.status_code == 200
    response = await client.post(
        "/admin/login",
        data={
            "username": "admin",
            "password": _PASSWORD,
            "csrf_token": _token(page.text),
        },
    )
    assert response.status_code == 303
    assert response.headers["location"] == "/admin"
    dashboard = await client.get("/admin")
    assert dashboard.status_code == 200
    return _token(dashboard.text)


async def _create_product(client: AsyncClient, csrf: str) -> int:
    response = await client.post(
        "/admin/products",
        data={
            "csrf_token": csrf,
            "offer_id": "admin-offer",
            "sku": "admin-sku",
            "name": "<script>alert(1)</script> 后台商品",
            "brand": "本地品牌",
            "current_price": "100.00",
            "minimum_price": "50.00",
            "currency": "RUB",
            "stock": "10",
            "monitoring_enabled": "on",
        },
    )
    assert response.status_code == 303
    return int(response.headers["location"].rsplit("/", 1)[1])


async def _seed_incident(application: FastAPI, product_id: int) -> int:
    now = datetime.now(UTC)
    async with application.state.database.session() as session:
        seller = Seller(
            external_seller_id="admin-seller",
            seller_name="测试卖家",
            first_seen_at=now,
            last_seen_at=now,
        )
        session.add(seller)
        await session.flush()
        session.add(
            SellerSnapshot(
                product_id=product_id,
                seller_id=seller.id,
                observed_price=Decimal("80.00"),
                currency="RUB",
                source="manual_import",
                source_reference="admin-test",
                captured_at=now,
                raw_payload={"authorized_test": True},
            )
        )
        incident = Incident(
            product_id=product_id,
            seller_id=seller.id,
            incident_type=IncidentType.ABNORMAL_LOW_PRICE,
            title="待人工审核的价格风险",
            description="本地测试事件, 不构成侵权结论。",
            risk_score=75,
            risk_level=RiskLevel.HIGH,
            status=IncidentStatus.PENDING_REVIEW,
            risk_factors_json={"factors": [{"reason": "测试风险信号"}]},
            first_detected_at=now,
            last_detected_at=now,
        )
        session.add(incident)
        await session.flush()
        return incident.id


@pytest.mark.asyncio
async def test_admin_authentication_headers_csrf_logout_and_audit(
    admin_client: tuple[AsyncClient, FastAPI],
) -> None:
    client, application = admin_client
    redirect = await client.get("/admin")
    assert redirect.status_code == 303
    assert redirect.headers["location"] == "/admin/login"

    login_page = await client.get("/admin/login")
    assert login_page.status_code == 200
    assert "管理员登录" in login_page.text
    assert "Content-Security-Policy" in login_page.headers
    assert login_page.headers["X-Frame-Options"] == "DENY"
    assert "httponly" in login_page.headers["set-cookie"].casefold()
    assert _PASSWORD not in login_page.text

    bad_csrf = await client.post(
        "/admin/login",
        data={"username": "admin", "password": _PASSWORD, "csrf_token": "bad"},
    )
    assert bad_csrf.status_code == 403
    assert "csrf_validation_failed" in bad_csrf.text

    page = await client.get("/admin/login")
    validation = await client.post(
        "/admin/login",
        data={
            "username": "x" * 129,
            "password": "must-not-appear-in-html",
            "csrf_token": _token(page.text),
        },
    )
    assert validation.status_code == 422
    assert "must-not-appear-in-html" not in validation.text
    assert "请求 ID" in validation.text

    page = await client.get("/admin/login")
    wrong = await client.post(
        "/admin/login",
        data={
            "username": "admin",
            "password": "wrong",
            "csrf_token": _token(page.text),
        },
    )
    assert wrong.status_code == 401
    csrf = await _login(client)

    missing_csrf = await client.post("/admin/logout", data={})
    assert missing_csrf.status_code == 403
    logout = await client.post("/admin/logout", data={"csrf_token": csrf})
    assert logout.status_code == 303
    assert logout.headers["location"] == "/admin/login"
    assert (await client.get("/admin")).status_code == 303

    async with application.state.database.session() as session:
        actions = set((await session.scalars(select(AuditLog.action))).all())
        assert {
            "admin_login_failed",
            "admin_login_succeeded",
            "admin_logout",
        } <= actions


@pytest.mark.asyncio
async def test_login_rate_limit_and_tampered_session(
    admin_client: tuple[AsyncClient, FastAPI],
) -> None:
    client, _ = admin_client
    for _attempt in range(2):
        page = await client.get("/admin/login")
        response = await client.post(
            "/admin/login",
            data={
                "username": "admin",
                "password": "wrong",
                "csrf_token": _token(page.text),
            },
        )
        assert response.status_code == 401
    page = await client.get("/admin/login")
    limited = await client.post(
        "/admin/login",
        data={
            "username": "admin",
            "password": _PASSWORD,
            "csrf_token": _token(page.text),
        },
    )
    assert limited.status_code == 429

    client.cookies.set("ozon_guard_session", "tampered", path="/admin")
    rejected = await client.get("/admin")
    assert rejected.status_code == 303


@pytest.mark.asyncio
async def test_product_crud_imports_xss_and_upload_guards(
    admin_client: tuple[AsyncClient, FastAPI],
) -> None:
    client, application = admin_client
    csrf = await _login(client)
    product_id = await _create_product(client, csrf)

    detail = await client.get(f"/admin/products/{product_id}")
    assert detail.status_code == 200
    assert "<script>alert(1)</script>" not in detail.text
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in detail.text
    assert "当前价格" in detail.text
    assert "只读" in detail.text

    updated = await client.post(
        f"/admin/products/{product_id}",
        data={
            "csrf_token": csrf,
            "offer_id": "admin-offer",
            "sku": "admin-sku",
            "name": "后台商品已更新",
            "brand": "本地品牌",
            "minimum_price": "55.00",
            "currency": "RUB",
            "stock": "8",
        },
    )
    assert updated.status_code == 303
    toggled = await client.post(
        f"/admin/products/{product_id}/monitoring",
        data={"csrf_token": csrf, "enabled": "false"},
    )
    assert toggled.status_code == 303

    products_csv = (
        b"offer_id,sku,name,current_price,currency\n"
        b"imported-offer,imported-sku,Imported,20.00,RUB\n"
    )
    imported = await client.post(
        "/admin/imports/products",
        data={"csrf_token": csrf},
        files={"upload": ("products.csv", products_csv, "text/csv")},
    )
    assert imported.status_code == 200
    assert "成功" in imported.text

    snapshots_csv = (
        b"offer_id,seller_external_id,seller_name,price,captured_at,"
        b"source,source_reference\n"
        b"admin-offer,seller-csv,Seller CSV,88.00,"
        b"2026-01-01T00:00:00+00:00,manual,csv-test\n"
    )
    snapshot_result = await client.post(
        "/admin/imports/seller-snapshots/csv",
        data={"csrf_token": csrf},
        files={"upload": ("snapshots.csv", snapshots_csv, "text/csv")},
    )
    assert snapshot_result.status_code == 200
    snapshots_json = (
        b'[{"offer_id":"admin-offer","seller_external_id":"seller-json",'
        b'"seller_name":"Seller JSON","price":"89.00",'
        b'"captured_at":"2026-01-01T00:00:00+00:00",'
        b'"source":"manual","source_reference":"json-test"}]'
    )
    json_result = await client.post(
        "/admin/imports/seller-snapshots/json",
        data={"csrf_token": csrf},
        files={"upload": ("snapshots.json", snapshots_json, "application/json")},
    )
    assert json_result.status_code == 200

    traversal = await client.post(
        "/admin/imports/products",
        data={"csrf_token": csrf},
        files={"upload": ("../products.csv", products_csv, "text/csv")},
    )
    assert traversal.status_code == 422
    wrong_mime = await client.post(
        "/admin/imports/products",
        data={"csrf_token": csrf},
        files={"upload": ("products.csv", products_csv, "application/pdf")},
    )
    assert wrong_mime.status_code == 422
    formula = await client.post(
        "/admin/imports/products",
        data={"csrf_token": csrf},
        files={
            "upload": (
                "formula.csv",
                b"offer_id,sku,name,current_price\nformula,sku,=2+2,1.00\n",
                "text/csv",
            )
        },
    )
    assert formula.status_code == 200
    assert "formula" in formula.text.casefold()
    too_large_settings = application.state.settings.max_upload_bytes
    oversized = await client.post(
        "/admin/imports/products",
        data={"csrf_token": csrf},
        files={
            "upload": (
                "large.csv",
                b"x" * (too_large_settings + 1),
                "text/csv",
            )
        },
    )
    assert oversized.status_code == 422
    page_two = await client.get("/admin/products?page=2&page_size=1")
    assert page_two.status_code == 200


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("path", "expected"),
    [
        ("/admin", "控制台"),
        ("/admin/products", "商品管理"),
        ("/admin/products/new", "新增商品"),
        ("/admin/imports", "人工导入"),
        ("/admin/incidents", "风险事件"),
        ("/admin/evidence", "证据中心"),
        ("/admin/reports", "报告与申诉材料"),
        ("/admin/reviews", "人工审核记录"),
        ("/admin/costs", "成本与最低价"),
        ("/admin/price-rules", "调价规则"),
        ("/admin/repricing", "Dry-run 调价模拟"),
        ("/admin/ozon", "Ozon 只读状态"),
        ("/admin/audit-logs", "审计日志"),
    ],
)
async def test_all_admin_pages_are_authenticated_and_render_chinese(
    admin_client: tuple[AsyncClient, FastAPI],
    path: str,
    expected: str,
) -> None:
    client, _ = admin_client
    await _login(client)
    response = await client.get(path)

    assert response.status_code == 200
    assert expected in response.text
    assert "真实网络" in response.text
    assert "关闭" in response.text
    assert "Dry-run" in response.text
    assert response.headers["X-Content-Type-Options"] == "nosniff"


@pytest.mark.asyncio
async def test_incident_review_evidence_report_and_appeal_are_service_backed(
    admin_client: tuple[AsyncClient, FastAPI],
) -> None:
    client, application = admin_client
    csrf = await _login(client)
    product_id = await _create_product(client, csrf)
    incident_id = await _seed_incident(application, product_id)

    listing = await client.get("/admin/incidents?risk_level=high")
    assert listing.status_code == 200
    assert "待人工审核的价格风险" in listing.text
    detail = await client.get(f"/admin/incidents/{incident_id}")
    assert detail.status_code == 200
    assert "自动投诉" in detail.text

    investigated = await client.post(
        f"/admin/incidents/{incident_id}/review/investigate",
        data={
            "csrf_token": csrf,
            "notes": "管理员开始进行人工调查和复核",
            "idempotency_key": "admin-investigate-001",
            "expected_version": "1",
            "expected_status": "pending_review",
        },
    )
    assert investigated.status_code == 303
    collected = await client.post(
        f"/admin/incidents/{incident_id}/evidence/collect",
        data={"csrf_token": csrf},
    )
    assert collected.status_code == 303
    report = await client.post(
        f"/admin/incidents/{incident_id}/reports/generate",
        data={"csrf_token": csrf},
    )
    assert report.status_code == 303
    draft = await client.post(
        f"/admin/incidents/{incident_id}/appeal-draft/generate",
        data={"csrf_token": csrf},
    )
    assert draft.status_code == 303
    stale = await client.post(
        f"/admin/incidents/{incident_id}/review/approve",
        data={
            "csrf_token": csrf,
            "notes": "使用过期页面提交的审核不应覆盖较新的状态",
            "idempotency_key": "admin-stale-001",
            "expected_version": "1",
            "expected_status": "pending_review",
        },
    )
    assert stale.status_code == 409
    assert "Traceback" not in stale.text
    approved = await client.post(
        f"/admin/incidents/{incident_id}/review/approve",
        data={
            "csrf_token": csrf,
            "notes": "证据与报告均已由管理员人工复核",
            "idempotency_key": "admin-approve-001",
            "expected_version": "2",
            "expected_status": "investigating",
        },
    )
    assert approved.status_code == 303
    package = await client.post(
        f"/admin/incidents/{incident_id}/appeal-package/generate",
        data={
            "csrf_token": csrf,
            "idempotency_key": "admin-package-001",
        },
    )
    assert package.status_code == 303
    evidence = await client.get("/admin/evidence")
    reports = await client.get("/admin/reports")
    reviews = await client.get("/admin/reviews")
    assert "sha-256" in evidence.text.casefold()
    assert "appeal" in reports.text.casefold()
    assert "approve" in reviews.text.casefold()
    async with application.state.database.session() as session:
        evidence_id = await session.scalar(
            select(AuditLog.entity_id)
            .where(AuditLog.action == "evidence_created")
            .order_by(AuditLog.id)
            .limit(1)
        )
    assert evidence_id is not None
    content = await client.get(f"/admin/evidence/{evidence_id}/content")
    assert content.status_code == 200
    assert content.headers["Cache-Control"] == "no-store"
    assert "storage" not in content.headers["Content-Disposition"]
    missing = await client.get("/admin/evidence/999999/content")
    assert missing.status_code == 404
    assert "Traceback" not in missing.text


@pytest.mark.asyncio
async def test_cost_rule_repricing_and_mock_sync_remain_local_dry_run(
    admin_client: tuple[AsyncClient, FastAPI],
) -> None:
    client, application = admin_client
    csrf = await _login(client)
    product_id = await _create_product(client, csrf)
    async with application.state.database.session() as session:
        product = await session.get(Product, product_id)
        assert product is not None
        product.repricing_enabled = True

    costs = await client.post(
        f"/admin/products/{product_id}/costs",
        data={
            "csrf_token": csrf,
            "purchase_cost": "10.00",
            "logistics_cost": "2.00",
            "commission_cost": "3.00",
            "advertising_cost": "1.00",
            "return_reserve": "1.00",
            "tax_cost": "2.00",
            "minimum_profit": "5.00",
            "currency": "RUB",
        },
    )
    assert costs.status_code == 303
    calculated = await client.post(
        f"/admin/products/{product_id}/minimum-price/calculate",
        data={"csrf_token": csrf},
    )
    assert calculated.status_code == 303
    created = await client.post(
        "/admin/price-rules",
        data={
            "csrf_token": csrf,
            "product_id": str(product_id),
            "strategy": "fixed",
            "minimum_price": "50.00",
            "target_price": "95.00",
            "maximum_single_change_percent": "10.00",
            "maximum_daily_changes": "3",
            "cooldown_minutes": "0",
            "undercut_amount": "1.00",
        },
    )
    assert created.status_code == 303
    rule_id = int(created.headers["location"].rsplit("/", 1)[1])
    updated = await client.post(
        f"/admin/price-rules/{rule_id}",
        data={
            "csrf_token": csrf,
            "strategy": "fixed",
            "minimum_price": "50.00",
            "target_price": "94.00",
            "maximum_single_change_percent": "10.00",
            "maximum_daily_changes": "3",
            "cooldown_minutes": "0",
            "undercut_amount": "1.00",
            "expected_version": "1",
        },
    )
    assert updated.status_code == 303
    enabled = await client.post(
        f"/admin/price-rules/{rule_id}/enable",
        data={"csrf_token": csrf, "expected_version": "2"},
    )
    assert enabled.status_code == 303
    invalid_simulation = await client.post(
        f"/admin/repricing/simulate/{product_id}",
        data={"csrf_token": csrf, "manual_price": "not-a-decimal"},
    )
    assert invalid_simulation.status_code == 422
    assert "Traceback" not in invalid_simulation.text
    simulated = await client.post(
        f"/admin/repricing/simulate/{product_id}",
        data={"csrf_token": csrf},
    )
    assert simulated.status_code == 303
    batch = await client.post(
        "/admin/repricing/simulate-batch",
        data={"csrf_token": csrf, "product_ids": str(product_id)},
    )
    assert batch.status_code == 303
    disabled = await client.post(
        f"/admin/price-rules/{rule_id}/disable",
        data={"csrf_token": csrf, "expected_version": "3"},
    )
    assert disabled.status_code == 303

    validated = await client.post(
        "/admin/ozon/validate",
        data={"csrf_token": csrf},
    )
    assert validated.status_code == 303
    for sync_type in ("products", "prices", "stocks"):
        mock = await client.post(
            "/admin/ozon/mock-sync",
            data={"csrf_token": csrf, "sync_type": sync_type},
        )
        assert mock.status_code == 303
    invalid_mock = await client.post(
        "/admin/ozon/mock-sync",
        data={"csrf_token": csrf, "sync_type": "full"},
    )
    assert invalid_mock.status_code == 422
    ozon_page = await client.get("/admin/ozon")
    assert "mock" in ozon_page.text.casefold()
    assert "officially_verified" not in ozon_page.text
    assert "False" in ozon_page.text

    async with application.state.database.session() as session:
        product = await session.get(Product, product_id)
        assert product is not None
        assert product.current_price == Decimal("100.00")
        audits = list((await session.scalars(select(AuditLog))).all())
        assert any(item.action == "repricing_simulation_completed" for item in audits)
        assert all(
            "phase-nine-password" not in str(item.before_data) + str(item.after_data)
            for item in audits
        )


@pytest.mark.asyncio
async def test_admin_disabled_is_not_exposed(test_settings) -> None:
    application = create_app(test_settings.model_copy(update={"admin_ui_enabled": False}))
    async with application.router.lifespan_context(application):
        transport = ASGITransport(app=application)
        async with AsyncClient(
            transport=transport,
            base_url="http://testserver",
        ) as client:
            assert (await client.get("/admin")).status_code == 404
