# Файл: oracle_server/app/services/lamp_service.py
"""
Лампи цього дому. Перша завжди має id "main", решта додаються самі, щойно вийдуть на зв'язок.

Загальний ключ (MAGICBOX_KEY) потрібен лише для знайомства: у відповідь лампа отримує власний.
Тож він не літає мережею щоразу, а зайву лампу можна відключити, не чіпаючи інших.
"""
import hashlib
import re
import secrets
import time
from typing import Any, Dict, List, Optional

from app.core.config import settings
from app.core.lamp import MAIN_LAMP, current_lamp
from app.core.logger import logger
from app.services.database_service import db_service

MAX_LAMPS = 8


def _hash(key: str) -> str:
    return hashlib.sha256(key.encode("utf-8")).hexdigest()


def clean_chip(value: Optional[str]) -> str:
    chip = (value or "").strip().lower()
    return chip if re.fullmatch(r"[0-9a-f]{12}", chip) else ""


class LampService:
    __slots__ = ("_lamps", "_new_keys")

    def __init__(self) -> None:
        self._new_keys: Dict[str, str] = {}      # видані ключі, якими лампа ще не скористалась
        self.reload()

    def reload(self) -> None:
        self._lamps: Dict[str, Dict[str, Any]] = {row["id"]: row for row in db_service.list_lamps()}
        if MAIN_LAMP not in self._lamps:
            self._save({"id": MAIN_LAMP, "name": "Лампа", "chip": "", "key_hash": "", "created_at": time.time()})

    def _save(self, lamp: Dict[str, Any]) -> None:
        self._lamps[lamp["id"]] = lamp
        db_service.save_lamp(lamp)

    def ids(self) -> List[str]:
        return list(self._lamps)

    def exists(self, lamp_id: str) -> bool:
        return lamp_id in self._lamps

    def name(self, lamp_id: Optional[str] = None) -> str:
        return self._lamps.get(lamp_id or current_lamp(), {}).get("name", "Лампа")

    def label(self, text: str) -> str:
        """Додає назву лампи до сповіщення, коли ламп кілька."""
        return f"{self.name()}: {text}" if len(self._lamps) > 1 else text

    def authenticate(self, key: str, chip: str = "") -> Optional[str]:
        """Id лампи, якій належить ключ, або None."""
        if not key:
            return None
        if secrets.compare_digest(key.encode(), settings.API_KEY.encode()):
            return self._meet(clean_chip(chip))
        digest = _hash(key)
        for lamp in self._lamps.values():
            if lamp["key_hash"] and secrets.compare_digest(lamp["key_hash"], digest):
                self._new_keys.pop(lamp["id"], None)
                return lamp["id"]
        return None

    def _meet(self, chip: str) -> Optional[str]:
        """Лампа прийшла із загальним ключем: упізнаємо її за чипом або знайомимось."""
        if not chip:
            return MAIN_LAMP                     # прошивка до v8.2 не називає себе
        for lamp in self._lamps.values():
            if lamp["chip"] == chip:
                return lamp["id"]
        main = self._lamps[MAIN_LAMP]
        if not main["chip"]:
            self._save({**main, "chip": chip})
            return MAIN_LAMP
        if len(self._lamps) >= MAX_LAMPS:
            logger.warning("Lamp %s refused: %d lamps already registered", chip, MAX_LAMPS)
            return None
        self._save({"id": chip, "name": f"Лампа {len(self._lamps) + 1}", "chip": chip, "key_hash": "", "created_at": time.time()})
        logger.info("New lamp joined: %s", chip)
        return chip

    def key_to_issue(self, lamp_id: str, used_key: str) -> str:
        """Власний ключ для лампи, яка досі користується загальним. Той самий, доки вона на нього не перейде."""
        lamp = self._lamps.get(lamp_id)
        if not lamp or not lamp["chip"] or not secrets.compare_digest(used_key.encode(), settings.API_KEY.encode()):
            return ""
        if lamp_id not in self._new_keys:
            self._new_keys[lamp_id] = secrets.token_hex(24)
            self._save({**lamp, "key_hash": _hash(self._new_keys[lamp_id])})
        return self._new_keys[lamp_id]

    def has_own_key(self, lamp_id: str) -> bool:
        lamp = self._lamps.get(lamp_id, {})
        return bool(lamp.get("key_hash")) and lamp_id not in self._new_keys

    def rename(self, lamp_id: str, name: str) -> bool:
        name = " ".join(name.split())[:32]
        if not name or lamp_id not in self._lamps:
            return False
        self._save({**self._lamps[lamp_id], "name": name})
        return True

    def forget(self, lamp_id: str) -> bool:
        """Прибирає лампу разом з її історією. Першу прибрати не можна."""
        if lamp_id == MAIN_LAMP or lamp_id not in self._lamps:
            return False
        del self._lamps[lamp_id]
        self._new_keys.pop(lamp_id, None)
        db_service.delete_lamp(lamp_id)
        return True


lamp_service = LampService()
