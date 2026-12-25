# Файл: oracle_server/app/core/tasks.py
"""Фонові задачі: цикл подій тримає на них лише слабке посилання, тож без цього набору їх може прибрати GC."""
import asyncio
from typing import Any, Coroutine, Set

from app.core.logger import logger

_running: Set[asyncio.Task] = set()


def _done(task: asyncio.Task) -> None:
    _running.discard(task)
    if not task.cancelled() and task.exception() is not None:
        logger.warning("Background task failed: %r", task.exception())


def spawn(coro: Coroutine[Any, Any, Any]) -> asyncio.Task:
    task = asyncio.create_task(coro)
    _running.add(task)
    task.add_done_callback(_done)
    return task
