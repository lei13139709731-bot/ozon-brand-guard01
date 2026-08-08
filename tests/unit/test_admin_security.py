"""Phase-nine admin password, session, and CSRF security tests."""

from pydantic import SecretStr

from app.admin.security import (
    AdminSecurity,
    hash_admin_password,
    verify_admin_password,
)
from app.config import Settings


def _settings() -> Settings:
    return Settings(
        _env_file=None,
        secret_key="phase-nine-test-signing-secret",
        admin_password_hash=SecretStr(
            hash_admin_password(
                "correct horse battery staple",
                iterations=100_000,
                salt=b"admin-test-salt!",
            )
        ),
    )


def test_password_hash_is_salted_and_verifies_without_plaintext() -> None:
    encoded = hash_admin_password(
        "correct horse battery staple",
        iterations=100_000,
        salt=b"admin-test-salt!",
    )

    assert "correct horse battery staple" not in encoded
    assert verify_admin_password("correct horse battery staple", encoded) is True
    assert verify_admin_password("wrong", encoded) is False
    assert verify_admin_password("anything", None) is False
    assert verify_admin_password("anything", "malformed") is False


def test_signed_session_and_csrf_are_bound_and_tamper_evident() -> None:
    settings = _settings()
    security = AdminSecurity(settings)
    token, session = security.create_session(settings.admin_username)
    parsed = security.parse_session(token)

    assert parsed == session
    assert security.parse_session(f"{token}tampered") is None
    csrf = security.create_csrf_token(session)
    assert security.validate_csrf_token(session, csrf) is True
    assert security.validate_csrf_token(session, f"{csrf}tampered") is False
    assert security.validate_csrf_token(session, None) is False

    _, different_session = security.create_session(settings.admin_username)
    assert security.validate_csrf_token(different_session, csrf) is False


def test_login_challenge_requires_matching_signed_cookie() -> None:
    security = AdminSecurity(_settings())
    challenge = security.create_login_challenge()

    assert security.validate_login_challenge(
        cookie_token=challenge,
        form_token=challenge,
    )
    assert not security.validate_login_challenge(
        cookie_token=challenge,
        form_token=f"{challenge}x",
    )
    assert not security.validate_login_challenge(
        cookie_token=None,
        form_token=challenge,
    )


def test_disabled_csrf_and_session_fail_closed_rules() -> None:
    settings = _settings().model_copy(
        update={
            "admin_csrf_enabled": False,
            "admin_session_enabled": False,
        }
    )
    security = AdminSecurity(settings)
    token, session = security.create_session(settings.admin_username)

    assert security.validate_csrf_token(session, None)
    assert security.validate_login_challenge(cookie_token=None, form_token=None)
    assert security.parse_session(token) is None
