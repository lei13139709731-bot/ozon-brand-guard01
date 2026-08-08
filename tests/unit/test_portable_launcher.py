"""Unit tests for the Windows portable launcher."""

from __future__ import annotations

import json
import os
import sqlite3
from pathlib import Path

import pytest
from alembic.config import Config
from alembic.script import ScriptDirectory

from app.admin.security import verify_admin_password
from app.config import get_settings
from portable import launcher

ROOT = Path(__file__).resolve().parents[2]
STRONG_PASSWORD = "PortableTest#2026"  # noqa: S105 - isolated test credential


def test_portable_configuration_contains_only_hash_and_forces_safe_values(
    tmp_path: Path,
) -> None:
    environment = {
        "OZON_PORTABLE_PORT": "18000",
        "OZON_ALLOW_REAL_NETWORK": "true",
        "OZON_READ_ONLY_MODE": "false",
        "OZON_LIVE_MODE": "true",
        "REPRICING_DRY_RUN": "false",
        "REMOTE_IMAGE_DOWNLOAD_ENABLED": "true",
    }

    runtime = launcher.prepare_runtime(
        data_root=tmp_path,
        resource_root=ROOT,
        password_provider=lambda: STRONG_PASSWORD,
        environ=environment,
        migrate=False,
    )

    assert runtime.port == 18000
    assert runtime.paths.config.is_file()
    payload = json.loads(runtime.paths.config.read_text(encoding="utf-8"))
    assert STRONG_PASSWORD not in runtime.paths.config.read_text(encoding="utf-8")
    assert payload["admin_password_hash"].startswith("pbkdf2_sha256$")
    assert verify_admin_password(STRONG_PASSWORD, payload["admin_password_hash"])
    assert environment["OZON_ALLOW_REAL_NETWORK"] == "false"
    assert environment["OZON_READ_ONLY_MODE"] == "true"
    assert environment["OZON_LIVE_MODE"] == "false"
    assert environment["REPRICING_DRY_RUN"] == "true"
    assert environment["REMOTE_IMAGE_DOWNLOAD_ENABLED"] == "false"
    assert environment["OZON_API_ENABLED"] == "false"
    assert environment["OZON_ALLOW_UNVERIFIED_ENDPOINTS"] == "false"
    assert environment["OZON_SYNC_ENABLED"] == "false"
    assert environment["SCHEDULER_ENABLED"] == "false"
    assert runtime.paths.evidence.is_dir()
    assert runtime.paths.reports.is_dir()
    assert runtime.paths.uploads.is_dir()
    assert runtime.paths.image_cache.is_dir()


def test_existing_configuration_is_reused_without_password_prompt(tmp_path: Path) -> None:
    first = launcher.prepare_runtime(
        data_root=tmp_path,
        resource_root=ROOT,
        password_provider=lambda: STRONG_PASSWORD,
        environ={},
        migrate=False,
    )

    def unexpected_prompt() -> str:
        pytest.fail("existing portable configuration must not prompt again")

    second = launcher.prepare_runtime(
        data_root=tmp_path,
        resource_root=ROOT,
        password_provider=unexpected_prompt,
        environ={},
        migrate=False,
    )

    assert second.secrets == first.secrets


@pytest.mark.parametrize(
    "password",
    ["short", "alllowercase1234!", "ALLUPPERCASE1234!", "NoDigitsIncluded!", "NoSymbols1234567"],
)
def test_weak_admin_password_is_rejected(tmp_path: Path, password: str) -> None:
    paths = launcher.portable_paths(data_root=tmp_path, resource_root=ROOT)
    launcher.create_data_directories(paths)

    with pytest.raises(launcher.PortableStartupError, match="管理员密码"):
        launcher.load_or_create_secrets(paths, password_provider=lambda: password)

    assert not paths.config.exists()


def test_corrupt_portable_configuration_fails_closed(tmp_path: Path) -> None:
    paths = launcher.portable_paths(data_root=tmp_path, resource_root=ROOT)
    launcher.create_data_directories(paths)
    paths.config.write_text('{"version": 1, "secret_key": "bad"}', encoding="utf-8")

    with pytest.raises(launcher.PortableStartupError, match="缺少必要字段"):
        launcher.load_or_create_secrets(paths, password_provider=lambda: STRONG_PASSWORD)


def test_first_run_initializes_sqlite_to_alembic_head(tmp_path: Path) -> None:
    original_environment = dict(os.environ)
    original_directory = Path.cwd()
    try:
        os.environ["OZON_PORTABLE_PORT"] = "18001"
        runtime = launcher.prepare_runtime(
            data_root=tmp_path,
            resource_root=ROOT,
            password_provider=lambda: STRONG_PASSWORD,
        )
        configuration = Config(str(ROOT / "alembic.ini"))
        configuration.set_main_option("script_location", str(ROOT / "alembic"))
        expected_head = ScriptDirectory.from_config(configuration).get_current_head()
        with sqlite3.connect(runtime.paths.database) as connection:
            revision = connection.execute("SELECT version_num FROM alembic_version").fetchone()
        assert revision == (expected_head,)
    finally:
        os.chdir(original_directory)
        os.environ.clear()
        os.environ.update(original_environment)
        get_settings.cache_clear()


def test_browser_opens_admin_after_readiness(monkeypatch: pytest.MonkeyPatch) -> None:
    opened: list[tuple[str, int]] = []

    class Response:
        status = 200

        def __enter__(self) -> Response:
            return self

        def __exit__(self, *_args: object) -> None:
            return None

    class Opener:
        def open(self, url: str, *, timeout: int) -> Response:
            assert url == "http://127.0.0.1:18002/health/ready"
            assert timeout == 2
            return Response()

    monkeypatch.setattr(launcher, "build_opener", lambda *_args: Opener())
    monkeypatch.setattr(
        launcher.webbrowser,
        "open",
        lambda url, new: opened.append((url, new)),
    )

    launcher._open_browser_when_ready(18002)

    assert opened == [("http://127.0.0.1:18002/admin", 2)]


def test_pyinstaller_spec_contains_required_resources() -> None:
    spec = (ROOT / "portable" / "OzonBrandGuard.spec").read_text(encoding="utf-8")

    assert "root = Path(SPECPATH).resolve().parent" in spec
    assert '"app" / "templates"' in spec
    assert '"app" / "static"' in spec
    assert '(str(root / "alembic"), "alembic")' in spec
    assert '(str(root / "alembic.ini"), ".")' in spec
    assert 'name="OzonBrandGuard"' in spec
    assert "console=True" in spec


def test_portable_runtime_configuration_is_gitignored() -> None:
    ignore_rules = (ROOT / ".gitignore").read_text(encoding="utf-8")

    assert "portable-config.json" in ignore_rules.splitlines()
