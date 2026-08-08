"""Upgrade and verify an isolated restored PostgreSQL database."""

from __future__ import annotations

import asyncio
import os
from pathlib import Path

from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import create_async_engine

from alembic import command

_ROOT = Path(__file__).resolve().parents[1]


def _target_url() -> str:
    source = os.getenv("DATABASE_URL")
    target = os.getenv("RESTORE_TARGET_DATABASE")
    if not source or not target:
        raise SystemExit("缺少恢复验证环境变量")
    if not target.replace("_", "").isalnum() or len(target) > 63:
        raise SystemExit("恢复目标数据库名无效")
    return make_url(source).set(database=target).render_as_string(hide_password=False)


def _upgrade(database_url: str) -> str:
    os.environ["DATABASE_URL"] = database_url
    config = Config(str(_ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(_ROOT / "alembic"))
    command.upgrade(config, "head")
    head = ScriptDirectory.from_config(config).get_current_head()
    if head is None:
        raise SystemExit("Alembic head 不可用")
    return head


async def _verify(database_url: str, expected_head: str) -> None:
    engine = create_async_engine(database_url, pool_pre_ping=True)
    try:
        async with engine.connect() as connection:
            await connection.execute(text("SELECT 1"))
            revision = await connection.scalar(text("SELECT version_num FROM alembic_version"))
            if revision != expected_head:
                raise SystemExit("恢复数据库迁移版本不一致")
    finally:
        await engine.dispose()


def main() -> None:
    database_url = _target_url()
    expected_head = _upgrade(database_url)
    asyncio.run(_verify(database_url, expected_head))
    print("restore_validation_completed")


if __name__ == "__main__":
    main()
