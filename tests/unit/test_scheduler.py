"""Scheduler lifecycle defaults."""

import asyncio

import pytest

from app.workers.scheduler import SchedulerController


def test_disabled_scheduler_never_starts() -> None:
    scheduler = SchedulerController(enabled=False)

    scheduler.start()
    scheduler.shutdown()

    assert scheduler.status == "disabled"


@pytest.mark.asyncio
async def test_enabled_scheduler_lifecycle() -> None:
    scheduler = SchedulerController(enabled=True)
    assert scheduler.status == "stopped"

    scheduler.start()
    assert scheduler.status == "running"

    scheduler.shutdown()
    await asyncio.sleep(0)
    assert scheduler.status == "stopped"
