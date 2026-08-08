"""Configuration safety gates."""

from decimal import Decimal

import pytest
from pydantic import ValidationError

from app.config import Settings, get_settings
from app.constants import AppEnvironment


def test_safe_defaults_are_read_only() -> None:
    settings = Settings(_env_file=None)

    assert settings.ozon_live_mode is False
    assert settings.log_level == "INFO"
    assert settings.health_check_timeout_seconds == 3
    assert settings.forwarded_allow_ips == "127.0.0.1"
    assert settings.repricing_dry_run is True
    assert settings.repricing_min_comparison_samples == 3
    assert settings.repricing_snapshot_max_age_minutes == 1440
    assert settings.repricing_outlier_deviation_percent == Decimal("25.00")
    assert settings.repricing_failure_circuit_threshold == 3
    assert settings.repricing_batch_max_products == 100
    assert settings.ozon_api_enabled is False
    assert settings.ozon_allow_real_network is False
    assert settings.ozon_read_only_mode is True
    assert settings.ozon_sync_enabled is False
    assert settings.database_url.startswith("sqlite+aiosqlite")
    assert settings.has_ozon_credentials is False
    assert settings.remote_image_download_enabled is False
    assert settings.image_comparison_enabled is True
    assert settings.text_comparison_enabled is True
    assert settings.image_phash_threshold == Decimal("0.90")
    assert settings.allowed_image_schemes == {"http", "https"}
    assert settings.allowed_image_ports == {80, 443}
    assert settings.report_enable_pdf is True
    assert settings.report_include_raw_payload is False
    assert settings.report_max_inline_text_length == 4000
    assert settings.evidence_cleanup_temp_files is True
    assert settings.approval_enabled is True
    assert settings.approval_require_admin is True
    assert settings.approval_require_actor is True
    assert settings.approval_require_notes is True
    assert settings.approval_min_notes_length == 10
    assert settings.approval_require_evidence is True
    assert settings.approval_require_html_report is True
    assert settings.approval_allow_critical_without_extra_confirmation is False
    assert settings.approval_idempotency_required is True
    assert settings.appeal_package_require_approved_status is True
    assert settings.admin_ui_enabled is True
    assert settings.admin_session_enabled is True
    assert settings.admin_session_cookie_name == "ozon_guard_session"
    assert settings.admin_session_max_age_seconds == 28800
    assert settings.admin_session_httponly is True
    assert settings.admin_session_samesite == "lax"
    assert settings.admin_login_rate_limit == 5
    assert settings.admin_csrf_enabled is True
    assert settings.admin_page_size_default == 20
    assert settings.admin_page_size_max == 100
    assert settings.admin_password_hash is None


@pytest.mark.parametrize(
    ("overrides", "expected_message"),
    [
        (
            {
                "app_env": AppEnvironment.PRODUCTION,
                "debug": True,
                "secret_key": "change-me",
                "database_url": "sqlite+aiosqlite:///unsafe.db",
            },
            "DEBUG must be false",
        ),
        (
            {"ozon_live_mode": True},
            "OZON live mode requires",
        ),
        (
            {"telegram_enabled": True},
            "Telegram notifications require",
        ),
        (
            {"smtp_enabled": True},
            "SMTP notifications require",
        ),
        (
            {"remote_image_allowed_schemes": "https,file"},
            "may contain only http and https",
        ),
        (
            {"remote_image_allowed_ports": "443,not-a-port"},
            "must contain valid TCP ports",
        ),
        (
            {"image_allowed_mime_types": "image/png,image/svg+xml"},
            "unsupported image type",
        ),
    ],
)
def test_incomplete_or_unsafe_runtime_is_rejected(
    overrides: dict[str, object], expected_message: str
) -> None:
    with pytest.raises(ValidationError, match=expected_message):
        Settings(_env_file=None, **overrides)


def test_production_settings_accept_only_safe_baseline() -> None:
    settings = Settings(
        _env_file=None,
        app_env=AppEnvironment.PRODUCTION,
        debug=False,
        secret_key="a-secure-random-production-secret-over-32-characters",
        admin_api_token="a-secure-admin-api-token-value",
        admin_password_hash="pbkdf2_sha256$600000$c2FsdC1mb3ItdGVzdA$"
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        admin_session_secure_cookie=True,
        database_url="postgresql+asyncpg://user:pass@database/app",
    )

    assert settings.app_env is AppEnvironment.PRODUCTION


@pytest.mark.parametrize(
    ("overrides", "expected_message"),
    [
        ({"log_level": "DEBUG"}, "LOG_LEVEL"),
        ({"forwarded_allow_ips": "*"}, "FORWARDED_ALLOW_IPS"),
    ],
)
def test_production_rejects_unsafe_logging_or_proxy_trust(
    overrides: dict[str, object],
    expected_message: str,
) -> None:
    baseline: dict[str, object] = {
        "_env_file": None,
        "app_env": AppEnvironment.PRODUCTION,
        "secret_key": "a-secure-random-production-secret-over-32-characters",
        "admin_api_token": "a-secure-admin-api-token-value",
        "admin_password_hash": "pbkdf2_sha256$600000$c2FsdC1mb3ItdGVzdA$"
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "admin_session_secure_cookie": True,
        "database_url": "postgresql+asyncpg://user:pass@database/app",
    }
    with pytest.raises(ValidationError, match=expected_message):
        Settings(**baseline, **overrides)


def test_production_admin_ui_fails_closed_without_required_security_controls() -> None:
    baseline = {
        "_env_file": None,
        "app_env": AppEnvironment.PRODUCTION,
        "debug": False,
        "secret_key": "a-secure-random-production-secret-over-32-characters",
        "admin_api_token": "a-secure-admin-api-token-value",
        "database_url": "postgresql+asyncpg://user:pass@database/app",
    }
    with pytest.raises(ValidationError, match="ADMIN_PASSWORD_HASH"):
        Settings(**baseline)
    with pytest.raises(ValidationError, match="ADMIN_SESSION_SECURE_COOKIE"):
        Settings(
            **baseline,
            admin_password_hash="pbkdf2_sha256$600000$c2FsdC1mb3ItdGVzdA$"
            "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        )
    secure_baseline = {
        **baseline,
        "admin_password_hash": "pbkdf2_sha256$600000$c2FsdC1mb3ItdGVzdA$"
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "admin_session_secure_cookie": True,
    }
    with pytest.raises(ValidationError, match="ADMIN_SESSION_HTTPONLY"):
        Settings(**secure_baseline, admin_session_httponly=False)
    with pytest.raises(ValidationError, match="ADMIN_CSRF_ENABLED"):
        Settings(**secure_baseline, admin_csrf_enabled=False)


def test_admin_page_size_defaults_cannot_exceed_maximum() -> None:
    with pytest.raises(ValidationError, match="ADMIN_PAGE_SIZE_DEFAULT"):
        Settings(
            _env_file=None,
            admin_page_size_default=100,
            admin_page_size_max=10,
        )


def test_credentials_property_requires_both_values() -> None:
    incomplete = Settings(_env_file=None, ozon_client_id="client")
    complete = Settings(_env_file=None, ozon_client_id="client", ozon_api_key="key")

    assert incomplete.has_ozon_credentials is False
    assert complete.has_ozon_credentials is True


def test_cached_settings_returns_same_instance(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APP_ENV", "testing")
    get_settings.cache_clear()
    first = get_settings()
    second = get_settings()

    assert first is second
    get_settings.cache_clear()
