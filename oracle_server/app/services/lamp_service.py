# Файл: oracle_server/app/services/lamp_service.py
"""
Лампи цього сервера й люди, яким вони належать. Перша завжди має id "main", решта додаються самі, щойно вийдуть на зв'язок.

Адмін бачить усі лампи, решта людей лише свої. Чия лампа, вирішує адмін у Студії або код на її екрані.

Загальний ключ (MAGICBOX_KEY) потрібен лише для знайомства: у відповідь лампа отримує власний.
Тож він не літає мережею щоразу, а зайву лампу можна відключити, не чіпаючи інших.
"""
import hashlib
import re
import secrets
import time
from typing import Any, Dict, List, Optional, Set

from app.core.config import settings
from app.core.lamp import DEMO_LAMP, MAIN_LAMP, can_see, current_lamp, for_lamp
from app.core.logger import logger
from app.services.database_service import db_service

MAX_LAMPS = 8
ADMIN = "admin"        # замість Telegram id у лампи, яку адмін лишив собі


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
        # До v8.5 людина була одна на весь сервер, а лампа, яку їй призначили, перша
        before = [str(db_service.get_setting(key, "") or "") for key in ("girl_id", "owner_chat_id")]
        if any(before):
            if not self.person(MAIN_LAMP):
                self.give(MAIN_LAMP, before[0] or before[1])
            for key in ("girl_id", "owner_chat_id"):
                db_service.set_setting(key, "")

        if not settings.DEMO_PASSWORD:
            db_service.delete_lamp(DEMO_LAMP)      # перевірка скінчилась: календар перевіряльника більше не потрібен

    def _save(self, lamp: Dict[str, Any]) -> None:
        lamp = {"person": "", **lamp}
        self._lamps[lamp["id"]] = lamp
        db_service.save_lamp(lamp)

    def ids(self) -> List[str]:
        return list(self._lamps)

    def visible(self) -> List[str]:
        """Лампи, які може бачити той, хто зараз звертається."""
        if current_lamp() == DEMO_LAMP:
            return [DEMO_LAMP]
        return [lamp_id for lamp_id in self._lamps if can_see(lamp_id)]

    def exists(self, lamp_id: str) -> bool:
        return lamp_id in self._lamps or (lamp_id == DEMO_LAMP and bool(settings.DEMO_PASSWORD))

    def name(self, lamp_id: Optional[str] = None) -> str:
        lamp_id = lamp_id or current_lamp()
        return "Демо" if lamp_id == DEMO_LAMP else self._lamps.get(lamp_id, {}).get("name", "Лампа")

    def label(self, text: str) -> str:
        """Додає назву лампи до сповіщення, коли ламп кілька."""
        return f"{self.name()}: {text}" if len(self._lamps) > 1 or current_lamp() == DEMO_LAMP else text

    # --- Чия лампа ---
    def person(self, lamp_id: Optional[str] = None) -> str:
        """Telegram id людини, ADMIN або порожньо, якщо лампа ще нічия."""
        return self._lamps.get(lamp_id or current_lamp(), {}).get("person", "")

    def person_chat(self, admin_chat: str = "") -> str:
        """Куди писати людині поточної лампи. Якщо лампа адміна, повертає admin_chat."""
        if current_lamp() == DEMO_LAMP:
            return ""
        person = self.person() or (settings.TG_GIRL_ID if len(self._lamps) == 1 and settings.TG_GIRL_ID != "0" else "")
        return admin_chat if person == ADMIN else person

    def lamps_of(self, person: str) -> List[str]:
        """Лампи людини. Порожній id: вхід за OWNER_PASSWORD, тобто той єдиний, кому адмін віддав лампу."""
        given = {lamp_id: lamp["person"] for lamp_id, lamp in self._lamps.items() if lamp["person"]}
        if not given and len(self._lamps) == 1:
            return [MAIN_LAMP]                  # одна лампа й нічия: нею керують усі, кого впускає .env
        if not person:
            guests = set(given.values()) - {ADMIN}
            person = guests.pop() if len(guests) == 1 else "?"
        return [lamp_id for lamp_id, owner in given.items() if owner == person]

    def home(self, person: str) -> str:
        """Яку лампу показати, коли людина ще не вибрала."""
        return next(iter(self.lamps_of(person)), MAIN_LAMP)

    def known_people(self) -> Set[str]:
        """Усі, кому адмін може віддати лампу."""
        named = {*settings.ALLOWED_USER_IDS, settings.TG_GIRL_ID, *(lamp["person"] for lamp in self._lamps.values())}
        return named - {"", "0", ADMIN}

    def guests(self) -> Set[str]:
        """Хто, крім адмінів, може користуватися ботом і Студією."""
        return {p for p in self.known_people() if self.lamps_of(p)}

    def give(self, lamp_id: str, person: str) -> bool:
        person = person.strip()
        if lamp_id not in self._lamps or (person not in ("", ADMIN) and not re.fullmatch(r"\d{4,20}", person)):
            return False
        if person != self.person(lamp_id):
            self._save({**self._lamps[lamp_id], "person": person})
            # Нова людина ще не знайома з ботом: лампа має показати їй код
            knows_bot = person == ADMIN or bool(db_service.get_setting(f"person_name:{person}", ""))
            with for_lamp(lamp_id):
                db_service.update_setup_step("pairing", "done" if person and knows_bot else "pending")
        return True

    def claim(self, secret: str, chat_id: str, is_admin: bool = False) -> Optional[str]:
        """Людина відкрила код з екрана лампи: відтепер ця лампа її. Лампу, яку адмін віддав іншому, код не забере."""
        lamp_id = db_service.claim_device(secret, chat_id, lambda lamp: is_admin or self.person(lamp) in ("", chat_id))
        if not lamp_id or lamp_id not in self._lamps:
            return None
        for other in self.ids():
            # Лампу, яку їй приписали раніше, а коду з неї вона не відкривала, забираємо: своя тепер відома точно
            with for_lamp(other):
                if other != lamp_id and self.person() == chat_id and chat_id not in db_service.claimed_by():
                    self.give(other, "")
        self.give(lamp_id, ADMIN if is_admin else chat_id)
        with for_lamp(lamp_id):
            db_service.update_setup_step("pairing", "done")
        logger.info("Lamp %s claimed by its person", lamp_id)
        return lamp_id

    @staticmethod
    def person_name(person: str) -> str:
        return str(db_service.get_setting(f"person_name:{person}", "") or f"Telegram …{person[-4:]}")

    @staticmethod
    def remember_name(person: str, name: str) -> None:
        name = " ".join(name.split())[:32]
        if person and name and db_service.get_setting(f"person_name:{person}", "") != name:
            db_service.set_setting(f"person_name:{person}", name)

    # --- Знайомство й ключі ---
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
