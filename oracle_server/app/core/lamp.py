# Файл: oracle_server/app/core/lamp.py
"""
Про яку лампу йдеться зараз.

Лампу визначають один раз, на вході запиту (ключ лампи або вибір у Студії), а далі стан, черга команд
та історія самі беруть потрібну. Задачі, створені під час запиту, успадковують вибір.
"""
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Iterator

MAIN_LAMP = "main"

_current: ContextVar[str] = ContextVar("lamp", default=MAIN_LAMP)


def current_lamp() -> str:
    return _current.get()


def use_lamp(lamp_id: str) -> None:
    """Вибирає лампу до кінця поточного запиту чи задачі."""
    _current.set(lamp_id or MAIN_LAMP)


@contextmanager
def for_lamp(lamp_id: str) -> Iterator[None]:
    """Тимчасово звертається до іншої лампи: with for_lamp(other): state_service.enqueue_raw(...)"""
    token = _current.set(lamp_id or MAIN_LAMP)
    try:
        yield
    finally:
        _current.reset(token)
