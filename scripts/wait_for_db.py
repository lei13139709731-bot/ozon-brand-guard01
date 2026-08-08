"""Bounded database readiness wait used by the production container."""

from __future__ import annotations

import asyncio
import logging
import os
import time

from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from app.logging_config import configure_logging

logger = logging.getLogger(__name__)


def _positive_seconds(name: str, default: float, maximum: float) -> float:
    raw = os.getenv(name, str(default))
    try:
        value = float(raw)
    except ValueError as error:
        raise SystemExit(f"{name} 必须是数字") from error
    if value <= 0 or value > maximum:
        raise SystemExit(f"{name} 必须大于 0 且不超过 {maximum:g}")
    return value


async def wait_for_database() -> None:
    database_url = os.getenv("DATABASE_URL")
    if not database_url:
        raise SystemExit("缺少 DATABASE_URL。拒绝启动")

    maximum_wait = _positive_seconds("DATABASE_WAIT_TIMEOUT_SECONDS", 60, 600)
    retry_interval = _positive_seconds("DATABASE_WAIT_RETRY_SECONDS", 2, 30)
    engine = create_async_engine(database_url, pool_pre_ping=True)
    deadline = time.monotonic() + maximum_wait
    attempts = 0
    try:
        while True:
            attempts += 1
            try:
                async with engine.connect() as connection:
                    await asyncio.wait_for(
                        connection.execute(text("SELECT 1")),
                        timeout=min(5.0, maximum_wait),
                    )
                logger.info(
                    "database_wait_completed",
                    extra={"status": "ready", "attempts": attempts},
                )
                return
            except (TimeoutError, OSError, RuntimeError):
                if time.monotonic() >= deadline:
                    logger.error(
                        "database_wait_failed",
                        extra={"status": "timeout", "attempts": attempts},
                    )
                    raise SystemExit("数据库在限定时间内不可用。应用不会启动") from None
                await asyncio.sleep(min(retry_interval, max(0.0, deadline - time.monotonic())))
            except Exception as error:
                if time.monotonic() >= deadline:
                    logger.error(
                        "database_wait_failed",
                        extra={
                            "status": "timeout",
                            "attempts": attempts,
                            "error_type": type(error).__name__,
                        },
                    )
                    raise SystemExit("数据库在限定时间内不可用。应用不会启动") from None
                await asyncio.sleep(min(retry_interval, max(0.0, deadline - time.monotonic())))
    finally:
        await engine.dispose()


def main() -> None:
    configure_logging()
    asyncio.run(wait_for_database())


if __name__ == "__main__":
    main()
