"""One-click Windows launcher for the local SQLite edition."""

from __future__ import annotations

import json
import os
import secrets
import socket
import sys
import tempfile
import threading
import time
import webbrowser
from collections.abc import Callable, Mapping, MutableMapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import ProxyHandler, build_opener

_CONFIG_VERSION = 1
_CONFIG_FILENAME = "portable-config.json"
_DEFAULT_PORT = 8000
_PASSWORD_MIN_LENGTH = 16
_LOCAL_HOST = "127.0.0.1"


class PortableStartupError(RuntimeError):
    """A safe, user-facing portable startup failure."""


@dataclass(frozen=True, slots=True)
class PortablePaths:
    bundle_root: Path
    data_root: Path
    database: Path
    config: Path
    evidence: Path
    reports: Path
    uploads: Path
    image_cache: Path


@dataclass(frozen=True, slots=True)
class PortableSecrets:
    secret_key: str
    admin_api_token: str
    admin_username: str
    admin_password_hash: str

    def as_json(self) -> dict[str, str | int]:
        return {
            "version": _CONFIG_VERSION,
            "secret_key": self.secret_key,
            "admin_api_token": self.admin_api_token,
            "admin_username": self.admin_username,
            "admin_password_hash": self.admin_password_hash,
        }


@dataclass(frozen=True, slots=True)
class PortableRuntime:
    paths: PortablePaths
    secrets: PortableSecrets
    port: int


PasswordProvider = Callable[[], str | None]


def bundle_root() -> Path:
    """Return the PyInstaller extraction root or the source checkout root."""
    frozen_root = getattr(sys, "_MEIPASS", None)
    if frozen_root:
        return Path(str(frozen_root)).resolve()
    return Path(__file__).resolve().parents[1]


def default_data_root(environ: Mapping[str, str] | None = None) -> Path:
    """Use an unwritable-install-safe, per-user Windows data directory."""
    values = environ if environ is not None else os.environ
    explicit = values.get("OZON_PORTABLE_DATA_DIR")
    if explicit:
        return Path(explicit).expanduser().resolve()
    local_app_data = values.get("LOCALAPPDATA")
    if local_app_data:
        return (Path(local_app_data) / "OzonBrandGuard").resolve()
    return (Path.home() / "AppData" / "Local" / "OzonBrandGuard").resolve()


def portable_paths(
    *,
    data_root: Path | None = None,
    resource_root: Path | None = None,
) -> PortablePaths:
    root = (data_root or default_data_root()).resolve()
    return PortablePaths(
        bundle_root=(resource_root or bundle_root()).resolve(),
        data_root=root,
        database=root / "ozon_brand_guard.db",
        config=root / _CONFIG_FILENAME,
        evidence=root / "storage" / "evidence",
        reports=root / "storage" / "reports",
        uploads=root / "storage" / "uploads",
        image_cache=root / "storage" / "image-cache",
    )


def create_data_directories(paths: PortablePaths) -> None:
    for path in (
        paths.data_root,
        paths.evidence,
        paths.reports,
        paths.uploads,
        paths.image_cache,
    ):
        path.mkdir(parents=True, exist_ok=True)


def validate_admin_password(password: str) -> None:
    failures: list[str] = []
    if len(password) < _PASSWORD_MIN_LENGTH:
        failures.append(f"至少 {_PASSWORD_MIN_LENGTH} 位")
    if not any(character.isupper() for character in password):
        failures.append("包含大写字母")
    if not any(character.islower() for character in password):
        failures.append("包含小写字母")
    if not any(character.isdigit() for character in password):
        failures.append("包含数字")
    if not any(not character.isalnum() for character in password):
        failures.append("包含符号")
    if failures:
        raise PortableStartupError("管理员密码必须" + "、".join(failures))


def _prompt_admin_password() -> str | None:
    try:
        import tkinter as tk
        from tkinter import messagebox, simpledialog
    except ImportError as error:
        raise PortableStartupError("首次启动需要 Windows 图形组件来设置管理员密码") from error

    root = tk.Tk()
    root.withdraw()
    try:
        messagebox.showinfo(
            "Ozon Brand Guard 首次启动",
            "请创建本机管理员密码。密码只保存为 PBKDF2 哈希, 不会保存明文。",
            parent=root,
        )
        while True:
            first = simpledialog.askstring(
                "创建管理员密码",
                "至少 16 位, 并包含大小写字母、数字和符号:",
                show="*",
                parent=root,
            )
            if first is None:
                return None
            try:
                validate_admin_password(first)
            except PortableStartupError as error:
                messagebox.showerror("密码不符合要求", str(error), parent=root)
                continue
            second = simpledialog.askstring(
                "确认管理员密码",
                "请再次输入管理员密码:",
                show="*",
                parent=root,
            )
            if second is None:
                return None
            if not secrets.compare_digest(first, second):
                messagebox.showerror("密码不一致", "两次输入的密码不一致。", parent=root)
                continue
            return first
    finally:
        root.destroy()


def _read_config(path: Path) -> PortableSecrets:
    try:
        payload: Any = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise PortableStartupError(f"管理员配置损坏。请按照启动说明处理: {path}") from error
    if not isinstance(payload, dict) or payload.get("version") != _CONFIG_VERSION:
        raise PortableStartupError("管理员配置版本无效")
    values = {
        key: payload.get(key)
        for key in (
            "secret_key",
            "admin_api_token",
            "admin_username",
            "admin_password_hash",
        )
    }
    if not all(isinstance(value, str) and value for value in values.values()):
        raise PortableStartupError("管理员配置缺少必要字段")
    result = PortableSecrets(
        secret_key=str(values["secret_key"]),
        admin_api_token=str(values["admin_api_token"]),
        admin_username=str(values["admin_username"]),
        admin_password_hash=str(values["admin_password_hash"]),
    )
    if (
        len(result.secret_key) < 32
        or len(result.admin_api_token) < 24
        or result.admin_username != "admin"
        or not result.admin_password_hash.startswith("pbkdf2_sha256$")
    ):
        raise PortableStartupError("管理员配置未通过安全检查")
    return result


def _atomic_write_config(path: Path, secrets_value: PortableSecrets) -> None:
    descriptor, temporary_name = tempfile.mkstemp(
        dir=path.parent,
        prefix=".portable-config-",
        suffix=".tmp",
    )
    temporary = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as output:
            json.dump(secrets_value.as_json(), output, ensure_ascii=False, indent=2)
            output.write("\n")
        os.chmod(temporary, 0o600)
        os.replace(temporary, path)
        os.chmod(path, 0o600)
    except Exception:
        temporary.unlink(missing_ok=True)
        raise


def load_or_create_secrets(
    paths: PortablePaths,
    *,
    password_provider: PasswordProvider | None = None,
) -> PortableSecrets:
    if paths.config.exists():
        return _read_config(paths.config)

    provider = password_provider or _prompt_admin_password
    password = provider()
    if password is None:
        raise PortableStartupError("已取消首次管理员配置, 程序未启动")
    validate_admin_password(password)
    from app.admin.security import hash_admin_password

    result = PortableSecrets(
        secret_key=secrets.token_urlsafe(48),
        admin_api_token=secrets.token_urlsafe(48),
        admin_username="admin",
        admin_password_hash=hash_admin_password(password),
    )
    _atomic_write_config(paths.config, result)
    return result


def _sqlite_url(path: Path) -> str:
    return f"sqlite+aiosqlite:///{path.resolve().as_posix()}"


def configure_environment(
    paths: PortablePaths,
    secrets_value: PortableSecrets,
    *,
    environ: MutableMapping[str, str] | None = None,
) -> None:
    values = environ if environ is not None else os.environ
    safe_values = {
        "APP_ENV": "development",
        "DEBUG": "false",
        "LOG_LEVEL": "INFO",
        "SECRET_KEY": secrets_value.secret_key,
        "ADMIN_API_TOKEN": secrets_value.admin_api_token,
        "ADMIN_USERNAME": secrets_value.admin_username,
        "ADMIN_PASSWORD_HASH": secrets_value.admin_password_hash,
        "ADMIN_SESSION_SECURE_COOKIE": "false",
        "ADMIN_SESSION_HTTPONLY": "true",
        "ADMIN_SESSION_SAMESITE": "lax",
        "ADMIN_CSRF_ENABLED": "true",
        "DATABASE_URL": _sqlite_url(paths.database),
        "SCHEDULER_ENABLED": "false",
        "OZON_API_ENABLED": "false",
        "OZON_CLIENT_ID": "",
        "OZON_API_KEY": "",
        "OZON_ALLOW_REAL_NETWORK": "false",
        "OZON_READ_ONLY_MODE": "true",
        "OZON_ALLOW_UNVERIFIED_ENDPOINTS": "false",
        "OZON_SYNC_ENABLED": "false",
        "OZON_SYNC_PRODUCTS_ENABLED": "false",
        "OZON_SYNC_PRICES_ENABLED": "false",
        "OZON_SYNC_STOCKS_ENABLED": "false",
        "OZON_SYNC_SCHEDULER_ENABLED": "false",
        "OZON_LIVE_MODE": "false",
        "REPRICING_DRY_RUN": "true",
        "REMOTE_IMAGE_DOWNLOAD_ENABLED": "false",
        "TELEGRAM_ENABLED": "false",
        "SMTP_ENABLED": "false",
        "EVIDENCE_STORAGE_PATH": str(paths.evidence),
        "REPORT_STORAGE_PATH": str(paths.reports),
        "UPLOAD_STORAGE_PATH": str(paths.uploads),
        "IMAGE_CACHE_PATH": str(paths.image_cache),
    }
    values.update(safe_values)


def run_migrations(paths: PortablePaths) -> None:
    from alembic.config import Config

    from alembic import command

    configuration_path = paths.bundle_root / "alembic.ini"
    migrations_path = paths.bundle_root / "alembic"
    if not configuration_path.is_file() or not migrations_path.is_dir():
        raise PortableStartupError("程序包缺少 Alembic 迁移资源")
    configuration = Config(str(configuration_path))
    configuration.set_main_option("script_location", str(migrations_path))
    try:
        command.upgrade(configuration, "head")
    except Exception as error:
        raise PortableStartupError("SQLite 数据库初始化或升级失败") from error


def _portable_port(environ: Mapping[str, str] | None = None) -> int:
    values = environ if environ is not None else os.environ
    raw = values.get("OZON_PORTABLE_PORT", str(_DEFAULT_PORT))
    try:
        port = int(raw)
    except ValueError as error:
        raise PortableStartupError("OZON_PORTABLE_PORT 必须是端口号") from error
    if not 1024 <= port <= 65535:
        raise PortableStartupError("端口必须在 1024 到 65535 之间")
    return port


def _assert_port_available(port: int) -> None:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        try:
            listener.bind((_LOCAL_HOST, port))
        except OSError as error:
            raise PortableStartupError(
                f"本机端口 {port} 已被占用。请关闭重复运行的程序后重试"
            ) from error


def prepare_runtime(
    *,
    data_root: Path | None = None,
    resource_root: Path | None = None,
    password_provider: PasswordProvider | None = None,
    environ: MutableMapping[str, str] | None = None,
    migrate: bool = True,
) -> PortableRuntime:
    paths = portable_paths(data_root=data_root, resource_root=resource_root)
    create_data_directories(paths)
    secrets_value = load_or_create_secrets(paths, password_provider=password_provider)
    configure_environment(paths, secrets_value, environ=environ)
    if environ is None:
        os.chdir(paths.data_root)
        from app.config import get_settings

        get_settings.cache_clear()
        if migrate:
            run_migrations(paths)
    elif migrate:
        raise PortableStartupError("迁移只能使用当前进程环境执行")
    return PortableRuntime(paths=paths, secrets=secrets_value, port=_portable_port(environ))


def _automated_password_provider() -> PasswordProvider | None:
    password = os.environ.pop("OZON_PORTABLE_ADMIN_PASSWORD", None)
    if password is None:
        return None
    return lambda: password


def _open_browser_when_ready(port: int, *, timeout_seconds: int = 90) -> None:
    health_url = f"http://{_LOCAL_HOST}:{port}/health/ready"
    admin_url = f"http://{_LOCAL_HOST}:{port}/admin"
    opener = build_opener(ProxyHandler({}))
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        try:
            with opener.open(health_url, timeout=2) as response:  # nosec B310
                if response.status == 200:
                    webbrowser.open(admin_url, new=2)
                    return
        except (HTTPError, URLError, TimeoutError, OSError):
            time.sleep(0.5)


def run_server(runtime: PortableRuntime) -> None:
    import uvicorn

    from app.main import app as application

    no_browser = os.environ.get("OZON_PORTABLE_NO_BROWSER", "").casefold() == "true"
    if not no_browser:
        threading.Thread(
            target=_open_browser_when_ready,
            args=(runtime.port,),
            daemon=True,
        ).start()
    print(f"Ozon Brand Guard 已启动: http://{_LOCAL_HOST}:{runtime.port}/admin")
    print("关闭此窗口或按 Ctrl+C 可停止程序。真实 Ozon 网络和真实调价保持关闭。")
    configuration = uvicorn.Config(
        application,
        host=_LOCAL_HOST,
        port=runtime.port,
        loop="asyncio",
        http="h11",
        ws="none",
        lifespan="on",
        log_level="info",
        access_log=True,
        server_header=False,
        proxy_headers=False,
    )
    uvicorn.Server(configuration).run()


def _show_startup_error(message: str) -> None:
    print(f"启动失败: {message}", file=sys.stderr)
    try:
        import tkinter as tk
        from tkinter import messagebox

        root = tk.Tk()
        root.withdraw()
        try:
            messagebox.showerror("Ozon Brand Guard 启动失败", message, parent=root)
        finally:
            root.destroy()
    except Exception:
        return


def main() -> int:
    try:
        port = _portable_port()
        _assert_port_available(port)
        runtime = prepare_runtime(password_provider=_automated_password_provider())
        run_server(runtime)
    except PortableStartupError as error:
        _show_startup_error(str(error))
        return 1
    except KeyboardInterrupt:
        return 0
    except Exception as error:
        _show_startup_error(f"未预期错误: {type(error).__name__}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
