# Файл: oracle_server/app/services/routine_service.py
import time
import datetime
from typing import Any, Dict, List, Optional, Tuple
from app.core.lamp import current_lamp
from app.core.logger import logger
from app.services.database_service import db_service
from app.services.state_service import state_service


class RoutineService:
    """
    Сервіси щоденного комфорту, циркадних біоритмів та фокусу:
    - Налаштовувані Тихі Години (Quiet Hours 23:00 - 08:00)
    - Розумний будильник «Схід Сонця» (Sunrise Alarm)
    - Таймер: відлік іде в самій лампі, сервер лише показує його в студії та боті
    - Ранкова метео-турбота «Що одягнути / чи брати парасольку»
    """

    __slots__ = (
        "_timers",
        "_alarm_dismissed_date",
        "_last_morning_brief_date",
    )

    SUNRISE_MIN = 20       # світанок починається за стільки хвилин до будильника
    TIMER_MAX_MIN = 180
    ALARM_WINDOW_MIN = 10  # якщо лампа була офлайн, дзвонимо із запізненням, але не більшим за це

    def __init__(self) -> None:
        self._timers: Dict[str, Dict[str, Any]] = {}   # лампа -> її таймер
        # Мітка «дата й час будильника», який вимкнули: дотик до однієї лампи вимикає його для всього дому
        self._alarm_dismissed_date: str = str(db_service.get_setting("alarm_last_dismissed", "") or "")
        self._last_morning_brief_date: str = ""

    @staticmethod
    def get_kyiv_now() -> datetime.datetime:
        """Повертає точний локальний час за Києвом, незалежно від часового поясу сервера."""
        try:
            from zoneinfo import ZoneInfo
            return datetime.datetime.now(ZoneInfo("Europe/Kyiv"))
        except Exception:
            return datetime.datetime.now()

    @staticmethod
    def normalize_time(value: Any) -> str:
        """«7:5» → «07:05». Усе, що не схоже на час доби, відхиляється."""
        try:
            h, m = (int(x) for x in str(value).strip().split(":")[:2])
        except ValueError:
            raise ValueError(f"Некоректний час: {value}") from None
        if not (0 <= h <= 23 and 0 <= m <= 59):
            raise ValueError(f"Некоректний час: {value}")
        return f"{h:02d}:{m:02d}"

    # --- 1. ТИХІ ГОДИНИ (QUIET HOURS) ---
    def get_quiet_hours(self) -> Dict[str, Any]:
        return {
            "enabled": bool(db_service.get_setting("quiet_hours_enabled", True)),
            "start": str(db_service.get_setting("quiet_hours_start", "23:00")),
            "end": str(db_service.get_setting("quiet_hours_end", "08:00")),
        }

    def set_quiet_hours(self, enabled: bool, start: str = "23:00", end: str = "08:00") -> None:
        start, end = self.normalize_time(start), self.normalize_time(end)
        db_service.set_setting("quiet_hours_enabled", bool(enabled))
        db_service.set_setting("quiet_hours_start", start)
        db_service.set_setting("quiet_hours_end", end)
        logger.info("Quiet hours updated: enabled=%s, %s - %s", enabled, start, end)

    def is_quiet_hours_now(self) -> bool:
        cfg = self.get_quiet_hours()
        if not cfg["enabled"]:
            return False

        try:
            now = self.get_kyiv_now()
            cur_min = now.hour * 60 + now.minute

            s_h, s_m = map(int, cfg["start"].split(":"))
            e_h, e_m = map(int, cfg["end"].split(":"))
            start_min = s_h * 60 + s_m
            end_min = e_h * 60 + e_m

            if start_min < end_min:
                return start_min <= cur_min < end_min
            else:
                # Перехід через північ (наприклад 23:00 -> 08:00)
                return cur_min >= start_min or cur_min < end_min
        except Exception as e:
            logger.warning("Error evaluating quiet hours: %s", e)
            return False

    # --- 2. РОЗУМНИЙ БУДИЛЬНИК (SUNRISE ALARM) ---
    def get_alarm_config(self) -> Dict[str, Any]:
        return {
            "enabled": bool(db_service.get_setting("alarm_enabled", False)),
            "time": str(db_service.get_setting("alarm_time", "07:30")),
            "days": db_service.get_setting("alarm_days", [0, 1, 2, 3, 4]),  # Пн-Пт
        }

    def set_alarm_config(self, enabled: bool, time_str: str, days: List[int]) -> None:
        time_str = self.normalize_time(time_str)
        days = sorted({int(d) for d in days if 0 <= int(d) <= 6})
        db_service.set_setting("alarm_enabled", bool(enabled))
        db_service.set_setting("alarm_time", time_str)
        db_service.set_setting("alarm_days", days)
        logger.info("Alarm config updated: enabled=%s at %s, days=%s", enabled, time_str, days)

    def _current_alarm(self, ahead_min: Optional[float] = None) -> Optional[Tuple[str, float]]:
        """
        Будильник, у вікні якого ми зараз: (мітка, хвилин до дзвінка). Враховує перехід через північ.
        ahead_min дозволяє зазирнути далі, ніж початок світанку.
        """
        ahead_min = self.SUNRISE_MIN if ahead_min is None else ahead_min
        cfg = self.get_alarm_config()
        if not cfg["enabled"]:
            return None
        h, m = map(int, self.normalize_time(cfg["time"]).split(":"))
        now = self.get_kyiv_now()
        for offset in (0, 1):
            at = (now + datetime.timedelta(days=offset)).replace(hour=h, minute=m, second=0, microsecond=0)
            left_min = (at - now).total_seconds() / 60.0
            if at.weekday() in cfg["days"] and -self.ALARM_WINDOW_MIN < left_min <= ahead_min:
                return at.strftime("%Y-%m-%d %H:%M"), left_min
        return None

    def check_alarm_state(self) -> Dict[str, Any]:
        """
        Світанок за 20 хвилин до будильника, а потім один дзвінок.
        Дзвінок вважається зробленим лише після confirm_alarm_delivered(), тобто коли лампа його отримала.
        """
        try:
            current = self._current_alarm()
        except Exception as e:
            logger.warning("Error evaluating alarm state: %s", e)
            return {"active": False}
        if not current:
            return {"active": False}

        key, left_min = current
        # А дзвонить кожна лампа сама, тож «уже дзвонив» у кожної своє. У базі, щоб рестарт не дзвонив удруге
        if key in (self._alarm_dismissed_date, db_service.get_setting("alarm_last_fired", "")):
            return {"active": False}
        if left_min > 0:
            ramp_pct = int((self.SUNRISE_MIN - left_min) / self.SUNRISE_MIN * 100)
            return {"active": True, "phase": "sunrise", "brightness_pct": max(5, ramp_pct)}
        return {"active": True, "phase": "alarm_ring", "key": key}

    def confirm_alarm_delivered(self, key: str) -> None:
        db_service.set_setting("alarm_last_fired", key)

    def dismiss_alarm(self, upcoming: bool = False) -> None:
        """
        Скасовує світанок і дзвінок, що йдуть зараз (дотик до лампи).
        upcoming=True скасовує й найближчий дзвінок упродовж доби (кнопка у Студії).
        """
        current = self._current_alarm() or (self._current_alarm(ahead_min=24 * 60.0) if upcoming else None)
        if current:
            self._alarm_dismissed_date = current[0]
            db_service.set_setting("alarm_last_dismissed", current[0])
        logger.info("Alarm dismissed: %s", current[0] if current else "nothing scheduled now")

    # --- 3. ТАЙМЕР ---
    def start_timer(self, minutes: int) -> Dict[str, Any]:
        """Запускає відлік на поточній лампі. Світло не змінюється, у кінці лампа дзвонить сама, навіть без інтернету."""
        minutes = max(1, min(self.TIMER_MAX_MIN, int(minutes)))
        self.sync_timer(True, minutes * 60, False, minutes)
        # Якщо лампи немає на зв'язку, запізнілий таймер лише заплутає
        state_service.enqueue_raw({"timer_min": minutes, "ttl_sec": 60.0})
        return self.get_timer()

    def stop_timer(self) -> Dict[str, Any]:
        self.sync_timer(False)
        state_service.enqueue_raw({"timer_min": 0, "ttl_sec": 60.0})
        return self.get_timer()

    def get_timer(self) -> Dict[str, Any]:
        timer = self._timers.get(current_lamp())
        left = 0
        if timer:
            left = timer["left"] if timer["paused"] else max(0, round(timer["ends_at"] - time.time()))
        if left <= 0:
            return {"active": False, "paused": False, "remaining_sec": 0, "minutes": timer["minutes"] if timer else 25}
        return {"active": True, "paused": timer["paused"], "remaining_sec": left, "minutes": timer["minutes"]}

    def sync_timer(self, active: bool, remaining_sec: int = 0, paused: bool = False, minutes: int = 0) -> None:
        """Лампа повідомила, що показує її таймер: його могли змінити кнопками."""
        previous = self._timers.get(current_lamp(), {"minutes": 25})
        self._timers[current_lamp()] = {
            "minutes": minutes or previous["minutes"],
            "paused": active and paused,
            "left": remaining_sec if active else 0,
            "ends_at": time.time() + remaining_sec if active else 0.0,
        }

    # --- 4. РАНКОВИЙ МЕТЕО-ГІД «ЩО ОДЯГНУТИ» ---
    async def generate_morning_brief(self) -> str:
        from app.services.weather_ai_service import RAIN_CODES, SNOW_CODES, weather_ai_service
        try:
            weather = await weather_ai_service.get_combined_weather()
            if not weather["outdoor_available"]:
                return "☀️ Доброго ранку! Прогноз зараз недоступний, а гарного дня ніхто не скасовував."
            temp = float(weather["outdoor_temp"])
            desc = weather["weather_desc"]
            code = weather["weather_code"]
            wind = float(weather["wind_kmh"] or 0.0)

            if temp < 5:
                clothes = "Одягайте найтепліше пальто або пуховик, шапку і шарф ❄️"
            elif temp < 12:
                clothes = "Сьогодні прохолодно, стане в пригоді тепле пальто або куртка з шарфом 🧥"
            elif temp < 18:
                clothes = "Погода комфортна: куртка, светр або тренч будуть якраз ✨"
            else:
                clothes = "На вулиці тепло! Можна сміливо вдягати легкий одяг ☀️"

            if code in SNOW_CODES:
                falls = " Йде сніг, взуття краще неслизьке 🌨"
            elif code in RAIN_CODES or int(weather["rain_prob_6h"]) >= 45:
                falls = " Візьміть парасольку, ймовірний дощ ☂️"
            else:
                falls = " Опадів не очікується."
            wind_tip = f" Вітряно ({wind:.0f} км/год), застібайтеся щільніше 💨" if wind > 20 else ""

            text = (
                f"☀️ <b>Доброго ранку!</b>\n"
                f"━━━━━━━━━━━━━━━━━━\n"
                f"За вікном зараз: <b>{temp:+.1f}°C</b>, {desc}.\n"
                f"{clothes}{falls}{wind_tip}\n\n"
                f"Продуктивного та гарного дня!"
            )
            return text
        except Exception as e:
            logger.warning("Morning brief generation error: %s", e)
            return "☀️ Доброго ранку! Продуктивного та гарного дня!"


routine_service = RoutineService()
