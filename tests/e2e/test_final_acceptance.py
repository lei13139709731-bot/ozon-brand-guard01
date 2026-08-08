"""Live final acceptance flow for an explicitly disposable local deployment."""

from __future__ import annotations

import json
import os
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4

import httpx
import pytest

BASE_URL = os.getenv("PHASE10_E2E_BASE_URL", "")
ADMIN_TOKEN = os.getenv("PHASE10_E2E_ADMIN_API_TOKEN", "")
ADMIN_PASSWORD = os.getenv("PHASE10_E2E_ADMIN_PASSWORD", "")
ALLOW_MUTATION = os.getenv("PHASE10_E2E_ALLOW_MUTATION", "")
RESTORE_VERIFIED = os.getenv("PHASE10_RESTORE_VERIFIED", "")
BACKUP_MANIFEST = os.getenv("PHASE10_BACKUP_MANIFEST", "")
_TOKEN_PATTERN = re.compile(r'name="(?:csrf_token|login_csrf_token)" value="([^"]+)"')

pytestmark = [
    pytest.mark.e2e,
    pytest.mark.skipif(
        not all(
            (
                BASE_URL,
                ADMIN_TOKEN,
                ADMIN_PASSWORD,
                ALLOW_MUTATION == "YES_ON_DISPOSABLE_DATABASE",
                RESTORE_VERIFIED == "YES",
                BACKUP_MANIFEST,
            )
        ),
        reason=(
            "PHASE10_E2E_*、备份清单或恢复确认变量未全部设置。"
            "需要本机 Docker/PostgreSQL 专用部署。最终 E2E 未执行"
        ),
    ),
]


def _require_local_target() -> None:
    parsed = urlsplit(BASE_URL)
    if parsed.scheme not in {"http", "https"}:
        pytest.fail("E2E 地址必须使用 HTTP 或 HTTPS")
    if parsed.hostname not in {"127.0.0.1", "localhost", "::1"}:
        pytest.fail("E2E 仅允许访问本机部署")


def _expect(response: httpx.Response, status_code: int) -> dict[str, object]:
    assert response.status_code == status_code, response.text[:500]
    return response.json()


def _csrf(html: str) -> str:
    match = _TOKEN_PATTERN.search(html)
    assert match is not None
    return match.group(1)


def _snapshot_csv(
    *,
    offer_id: str,
    seller_id: str,
    captured_at: datetime,
    price: str,
) -> bytes:
    header = (
        "offer_id,sku,seller_external_id,seller_name,seller_url,price,currency,"
        "stock_status,offer_url,title,description,brand,image_url,captured_at,"
        "source,source_reference\n"
    )
    row = (
        f"{offer_id},phase10-sku,{seller_id},Phase 10 Seller,,{price},RUB,"
        f"in_stock,,Phase 10 Product,Local acceptance snapshot,Phase10,,"
        f"{captured_at.isoformat()},manual_acceptance,phase10-{uuid4().hex}\n"
    )
    return (header + row).encode()


def _verify_backup_manifest() -> None:
    path = Path(BACKUP_MANIFEST).resolve()
    assert path.is_file()
    manifest = json.loads(path.read_text(encoding="utf-8-sig"))
    assert isinstance(manifest, list)
    assert {item["file"].rsplit(".", 1)[-1] for item in manifest} == {"dump", "zip"}
    assert all(item["bytes"] > 0 and len(item["sha256"]) == 64 for item in manifest)


def test_final_local_postgresql_acceptance_flow() -> None:
    _require_local_target()
    _verify_backup_manifest()
    headers = {"X-Admin-Token": ADMIN_TOKEN}
    suffix = uuid4().hex[:12]
    offer_id = f"phase10-{suffix}"
    now = datetime.now(UTC).replace(microsecond=0)

    with httpx.Client(base_url=BASE_URL, timeout=20, follow_redirects=False) as client:
        health = _expect(client.get("/health/ready"), 200)
        assert health["status"] == "ready"
        operational = _expect(client.get("/health"), 200)
        assert operational["real_network_allowed"] is False
        assert operational["ozon_read_only"] is True
        assert operational["live_mode"] is False
        assert operational["repricing_dry_run"] is True

        login_page = client.get("/admin/login")
        assert login_page.status_code == 200
        login_cookie = login_page.cookies.get("ozon_guard_login_csrf")
        assert login_cookie
        login = client.post(
            "/admin/login",
            data={
                "username": "admin",
                "password": ADMIN_PASSWORD,
                "csrf_token": _csrf(login_page.text),
            },
            headers={"Cookie": f"ozon_guard_login_csrf={login_cookie}"},
        )
        assert login.status_code == 303
        session_cookie = login.cookies.get("ozon_guard_session")
        assert session_cookie
        dashboard = client.get(
            "/admin",
            headers={"Cookie": f"ozon_guard_session={session_cookie}"},
        )
        assert dashboard.status_code == 200
        assert "真实网络" in dashboard.text

        product = _expect(
            client.post(
                "/api/products",
                headers=headers,
                json={
                    "offer_id": offer_id,
                    "sku": f"sku-{suffix}",
                    "name": "Phase 10 final acceptance product",
                    "brand": "Phase10",
                    "current_price": "100.00",
                    "minimum_price": "80.00",
                    "currency": "RUB",
                    "stock": 10,
                    "monitoring_enabled": True,
                    "repricing_enabled": True,
                },
            ),
            201,
        )
        product_id = int(product["id"])

        first_import = _expect(
            client.post(
                "/api/imports/seller-snapshots/csv",
                headers=headers,
                files={
                    "upload": (
                        "baseline.csv",
                        _snapshot_csv(
                            offer_id=offer_id,
                            seller_id=f"baseline-{suffix}",
                            captured_at=now,
                            price="98.00",
                        ),
                        "text/csv",
                    )
                },
            ),
            200,
        )
        assert first_import["success_count"] == 1
        _expect(
            client.post(
                f"/api/products/{product_id}/detect",
                headers=headers,
                json={"product_id": product_id, "dry_run": False},
            ),
            200,
        )

        second_import = _expect(
            client.post(
                "/api/imports/seller-snapshots/csv",
                headers=headers,
                files={
                    "upload": (
                        "new-seller.csv",
                        _snapshot_csv(
                            offer_id=offer_id,
                            seller_id=f"new-{suffix}",
                            captured_at=now + timedelta(minutes=1),
                            price="70.00",
                        ),
                        "text/csv",
                    )
                },
            ),
            200,
        )
        assert second_import["success_count"] == 1
        detection = _expect(
            client.post(
                f"/api/products/{product_id}/detect",
                headers=headers,
                json={"product_id": product_id, "dry_run": False},
            ),
            200,
        )
        assert int(detection["incidents_created"]) > 0

        snapshots = _expect(client.get(f"/api/products/{product_id}/snapshots"), 200)
        assert isinstance(snapshots, list)
        assert len(snapshots) >= 2
        comparison = _expect(
            client.post(
                f"/api/similarity/snapshots/{snapshots[0]['id']}/compare",
                headers=headers,
            ),
            200,
        )
        assert comparison["snapshots_processed"] == 1

        incidents = _expect(client.get(f"/api/incidents?product_id={product_id}"), 200)
        assert incidents["items"]
        incident = incidents["items"][0]
        incident_id = int(incident["id"])

        evidence = _expect(
            client.post(f"/api/incidents/{incident_id}/collect-evidence", headers=headers),
            200,
        )
        assert evidence["created"] > 0
        report = _expect(
            client.post(
                f"/api/incidents/{incident_id}/generate-report",
                headers=headers,
                json={"include_pdf": False},
            ),
            200,
        )
        assert report["html"]["evidence_type"] == "html_report"
        draft = _expect(
            client.post(
                f"/api/incidents/{incident_id}/generate-appeal-draft",
                headers=headers,
            ),
            200,
        )
        assert draft["submitted"] is False

        investigated = _expect(
            client.post(
                f"/api/incidents/{incident_id}/investigate",
                headers=headers,
                json={
                    "notes": "Phase 10 acceptance manual investigation",
                    "idempotency_key": f"investigate-{suffix}",
                    "expected_version": incident["version"],
                    "expected_status": incident["status"],
                },
            ),
            200,
        )
        approved = _expect(
            client.post(
                f"/api/incidents/{incident_id}/approve",
                headers=headers,
                json={
                    "notes": "Phase 10 evidence and report manually reviewed",
                    "idempotency_key": f"approve-{suffix}",
                    "expected_version": investigated["version"],
                    "expected_status": investigated["current_status"],
                    "extra_confirmation": True,
                },
            ),
            200,
        )
        assert approved["current_status"] == "approved"
        package = _expect(
            client.post(
                f"/api/incidents/{incident_id}/generate-approved-appeal-package",
                headers=headers,
                json={"idempotency_key": f"package-{suffix}"},
            ),
            200,
        )
        assert package["submitted"] is False

        costs = {
            "purchase_cost": "30.00",
            "logistics_cost": "5.00",
            "commission_cost": "5.00",
            "advertising_cost": "2.00",
            "return_reserve": "3.00",
            "tax_cost": "5.00",
            "minimum_profit": "10.00",
            "currency": "RUB",
        }
        _expect(
            client.put(
                f"/api/products/{product_id}/costs",
                headers=headers,
                json=costs,
            ),
            200,
        )
        minimum = _expect(
            client.post(
                f"/api/products/{product_id}/minimum-price/calculate",
                headers=headers,
            ),
            200,
        )
        assert minimum["effective_minimum_price"] == "80.00"
        rule = _expect(
            client.post(
                "/api/price-rules",
                headers=headers,
                json={
                    "product_id": product_id,
                    "strategy": "fixed",
                    "minimum_price": "80.00",
                    "target_price": "95.00",
                    "maximum_single_change_percent": "10.00",
                    "maximum_daily_changes": 3,
                    "cooldown_minutes": 0,
                    "undercut_amount": "1.00",
                    "enabled": False,
                    "dry_run": True,
                },
            ),
            201,
        )
        _expect(
            client.post(
                f"/api/price-rules/{rule['id']}/enable",
                headers=headers,
                json={"expected_version": 1},
            ),
            200,
        )
        simulation = _expect(
            client.post(
                f"/api/repricing/simulate/{product_id}",
                headers=headers,
                json={"idempotency_key": f"simulate-{suffix}"},
            ),
            200,
        )
        assert simulation["applied_price"] is None
        assert simulation["calculation_json"]["external_requests"] == 0
        blocked_apply = _expect(
            client.post(
                f"/api/repricing/apply/{product_id}",
                headers=headers,
                json={"idempotency_key": f"never-apply-{suffix}"},
            ),
            403,
        )
        assert blocked_apply["error"]["code"] == "LIVE_REPRICING_NOT_AVAILABLE"

        audit_page = client.get(
            "/admin/audit-logs",
            headers={"Cookie": f"ozon_guard_session={session_cookie}"},
        )
        assert audit_page.status_code == 200
        assert "审计日志" in audit_page.text
