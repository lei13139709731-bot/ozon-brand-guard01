"""Static safety contracts for phase-ten deployment assets."""

from __future__ import annotations

import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
SAFE_SWITCHES = {
    "OZON_API_ENABLED": "false",
    "OZON_ALLOW_REAL_NETWORK": "false",
    "OZON_READ_ONLY_MODE": "true",
    "OZON_LIVE_MODE": "false",
    "REPRICING_DRY_RUN": "true",
    "REMOTE_IMAGE_DOWNLOAD_ENABLED": "false",
}


def _environment_file(name: str) -> dict[str, str]:
    values: dict[str, str] = {}
    for line in (ROOT / name).read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        key, separator, value = stripped.partition("=")
        assert separator == "=", f"{name} 中存在无效行: {line}"
        values[key] = value
    return values


def test_dockerfile_is_multi_stage_non_root_and_exec_form() -> None:
    dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")

    assert dockerfile.count("FROM python:3.12.13-slim-bookworm") == 2
    assert " AS builder" in dockerfile
    assert "USER app" in dockerfile
    assert "HEALTHCHECK" in dockerfile
    assert 'ENTRYPOINT ["/app/scripts/entrypoint.sh"]' in dockerfile
    assert 'CMD ["python", "-m", "uvicorn"' in dockerfile
    assert "--reload" not in dockerfile
    assert "COPY . " not in dockerfile
    assert "requirements.lock" in dockerfile
    assert dockerfile.count("EXPOSE ") == 1
    copy_lines = [line.casefold() for line in dockerfile.splitlines() if line.startswith("COPY ")]
    assert not any(
        forbidden in line
        for line in copy_lines
        for forbidden in (".env", "storage", "backup", ".db", ".git")
    )


def test_dockerignore_excludes_secrets_history_databases_and_storage() -> None:
    ignored = (ROOT / ".dockerignore").read_text(encoding="utf-8").splitlines()

    assert ".git" in ignored
    assert ".env" in ignored
    assert ".env.*" in ignored
    assert "storage" in ignored
    assert "work" in ignored
    assert "backups" in ignored
    assert "*.db" in ignored
    assert "tests" in ignored


def test_compose_is_hardened_and_keeps_postgres_private() -> None:
    document = yaml.safe_load((ROOT / "compose.yml").read_text(encoding="utf-8"))
    services = document["services"]
    postgres = services["postgres"]
    app = services["app"]

    assert postgres["image"] == "postgres:17.6-alpine"
    assert "ports" not in postgres
    assert postgres["healthcheck"]
    assert postgres["restart"] == "unless-stopped"
    assert postgres["environment"]["POSTGRES_PASSWORD"].startswith("${POSTGRES_PASSWORD:?")
    assert postgres["volumes"] == ["postgres-data:/var/lib/postgresql/data"]
    assert "no-new-privileges:true" in postgres["security_opt"]
    assert app["depends_on"]["postgres"]["condition"] == "service_healthy"
    assert app["read_only"] is True
    assert app["cap_drop"] == ["ALL"]
    assert "no-new-privileges:true" in app["security_opt"]
    assert app["restart"] == "unless-stopped"
    assert app["logging"]["options"] == {"max-size": "10m", "max-file": "5"}
    assert app["environment"]["DATABASE_URL"].startswith("${DATABASE_URL:?")
    assert app["ports"] == ["${APP_BIND_ADDRESS:-127.0.0.1}:${APP_PORT:-8000}:8000"]
    assert app["volumes"] == ["storage-data:/app/storage"]
    assert document["networks"]["backend"]["internal"] is True
    serialized = (ROOT / "compose.yml").read_text(encoding="utf-8")
    assert "privileged:" not in serialized
    assert "/var/run/docker.sock" not in serialized
    assert "network_mode: host" not in serialized


def test_compose_forces_all_safety_switches() -> None:
    document = yaml.safe_load((ROOT / "compose.yml").read_text(encoding="utf-8"))
    environment = document["services"]["app"]["environment"]

    for key, expected in SAFE_SWITCHES.items():
        assert environment[key] == expected


def test_production_environment_example_has_no_real_secrets() -> None:
    values = _environment_file(".env.production.example")

    assert values["APP_ENV"] == "production"
    assert values["DEBUG"] == "false"
    assert values["SECRET_KEY"] == ""
    assert values["ADMIN_API_TOKEN"] == ""
    assert values["ADMIN_PASSWORD_HASH"] == ""
    assert values["POSTGRES_PASSWORD"] == ""
    for key, expected in SAFE_SWITCHES.items():
        assert values[key] == expected


def test_runtime_lock_uses_only_exact_versions() -> None:
    lines = [
        line.strip()
        for line in (ROOT / "requirements.lock").read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.startswith("#")
    ]

    assert lines
    assert all(
        re.fullmatch(
            r"[A-Za-z0-9_.-]+==[A-Za-z0-9_.+-]+(?:;\s*platform_system\s*!=\s*\"Windows\")?",
            line,
        )
        for line in lines
    )


def test_entrypoint_waits_and_migrates_before_exec() -> None:
    entrypoint = (ROOT / "scripts" / "entrypoint.sh").read_text(encoding="utf-8")

    wait_index = entrypoint.index("wait_for_db.py")
    migrate_index = entrypoint.index("migrate.py")
    exec_index = entrypoint.index('exec "$@"')
    assert wait_index < migrate_index < exec_index
    assert "downgrade" not in entrypoint


def test_sensitive_runtime_files_and_backups_are_gitignored() -> None:
    ignored = (ROOT / ".gitignore").read_text(encoding="utf-8")

    assert ".env.*" in ignored
    assert "!.env.production.example" in ignored
    assert "backups/" in ignored
    assert "*.db" in ignored
