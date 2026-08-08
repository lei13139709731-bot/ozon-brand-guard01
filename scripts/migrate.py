"""Apply forward-only migrations under a bounded PostgreSQL advisory lock."""

from __future__ import annotations

import asyncio
import hashlib
import logging
import os
import time
from pathlib import Path

from alembic.config import Config
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, create_async_engine

from alembic import command
from app.logging_config import configure_logging

logger = logging.getLogger(__name__)
_ROOT = Path(__file__).resolve().parents[1]
_LOCK_ID = int.from_bytes(
    hashlib.sha256(b"ozon-brand-guard:alembic-migration").digest()[:8],
    byteorder="big",
    signed=True,
)


def _timeout_seconds() -> float:
    try:
        value = float(os.getenv("MIGRATION_LOCK_TIMEOUT_SECONDS", "120"))
    except ValueError as error:
        raise SystemExit("MIGRATION_LOCK_TIMEOUT_SECONDS 必须是数字") from error
    if value <= 0 or value > 900:
        raise SystemExit("MIGRATION_LOCK_TIMEOUT_SECONDS 必须在 0 到 900 秒之间")
    return value


def _upgrade() -> None:
    config = Config(str(_ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(_ROOT / "alembic"))
    command.upgrade(config, "head")


async def _acquire_lock(connection: AsyncConnection, timeout_seconds: float) -> None:
    deadline = time.monotonic() + timeout_seconds
    while True:
        acquired = bool(
            await connection.scalar(
                text("SELECT pg_try_advisory_lock(:lock_id)"),
                {"lock_id": _LOCK_ID},
            )
        )
        if acquired:
            return
        if time.monotonic() >= deadline:
            raise SystemExit("等待数据库迁移锁超时。应用不会启动")
        await asyncio.sleep(1)


async def migrate() -> None:
    database_url = os.getenv("DATABASE_URL")
    if not database_url:
        raise SystemExit("缺少 DATABASE_URL。拒绝迁移")
    engine = create_async_engine(database_url, pool_pre_ping=True)
    try:
        if database_url.startswith("postgresql+asyncpg://"):
            async with engine.connect() as connection:
                await _acquire_lock(connection, _timeout_seconds())
                try:
                    logger.info("database_migration_started", extra={"status": "started"})
                    await asyncio.to_thread(_upgrade)
                finally:
                    await connection.execute(
                        text("SELECT pg_advisory_unlock(:lock_id)"),
                        {"lock_id": _LOCK_ID},
                    )
        else:
            logger.info("database_migration_started", extra={"status": "started"})
            await asyncio.to_thread(_upgrade)
        logger.info("database_migration_completed", extra={"status": "completed"})
    except SystemExit:
        raise
    except Exception as error:
        logger.error(
            "database_migration_failed",
            extra={"status": "failed", "error_type": type(error).__name__},
        )
        raise SystemExit("数据库迁移失败。应用不会启动") from error
    finally:
        await engine.dispose()


def main() -> None:
    configure_logging()
    asyncio.run(migrate())


if __name__ == "__main__":
    main()
