# Файл: oracle_server/app/core/lamp.py
"""
Про яку лампу йдеться зараз.

Лампу визначають один раз, на вході запиту (ключ лампи або вибір у Студії), а далі стан, черга команд
та історія самі беруть потрібну. Задачі, створені під час запиту, успадковують вибір.
"""
import os
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any, Callable, Dict, Iterable, Iterator, Optional, Tuple

MAIN_LAMP = "main"
DEMO_LAMP = "demo"       # лампа без пристрою для тих, хто перевіряє додаток: вхід за DEMO_PASSWORD

_current: ContextVar[str] = ContextVar("lamp", default=MAIN_LAMP)
_visible: ContextVar[Optional[Tuple[str, ...]]] = ContextVar("visible_lamps", default=None)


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


def show_only(lamp_ids: Optional[Iterable[str]]) -> None:
    """Обмежує запит лампами його людини. None: видно всі, так працюють адмін і сам сервер."""
    _visible.set(None if lamp_ids is None else tuple(lamp_ids))


def can_see(lamp_id: str) -> bool:
    visible = _visible.get()
    return visible is None or lamp_id in visible


def lamp_file(path: str) -> str:
    """Файл поточної лампи: «cover.bin» для першої, «cover.<лампа>.bin» для решти."""
    if current_lamp() == MAIN_LAMP:
        return path
    root, ext = os.path.splitext(path)
    return f"{root}.{current_lamp()}{ext}"


class PerLamp:
    """
    Окремий екземпляр сервісу для кожної лампи. Зовні це звичайний сервіс:
    будь-яке звертання йде до екземпляра тієї лампи, про яку зараз мова.
    """

    __slots__ = ("_make", "_lamps")

    def __init__(self, make: Callable[[], Any]) -> None:
        object.__setattr__(self, "_make", make)
        object.__setattr__(self, "_lamps", {})

    def _mine(self) -> Any:
        lamps: Dict[str, Any] = self._lamps
        lamp_id = current_lamp()
        if lamp_id not in lamps:
            lamps[lamp_id] = self._make()
        return lamps[lamp_id]

    def forget_lamp(self, lamp_id: str) -> None:
        self._lamps.pop(lamp_id, None)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._mine(), name)

    def __setattr__(self, name: str, value: Any) -> None:
        setattr(self._mine(), name, value)
