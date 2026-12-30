import os
import time
import datetime
import html
import orjson
import asyncio
import re
from typing import Any, Awaitable, Callable, Dict, List, Optional, Tuple

from app.core.logger import logger
from app.core.config import settings
from app.core.lamp import current_lamp, for_lamp, show_only, use_lamp
from app.core.security import NO_LAMP_YET, sign_box_url
from app.core.http_client import http_pool
from app.core.memory_guard import memory_guard
from app.services.database_service import db_service
from app.services.state_service import state_service, MODES_UA
from app.services.weather_ai_service import weather_ai_service
from app.services.audio_service import audio_service
from app.services.media_service import media_service
from app.services.spotify_service import spotify_service
from app.services.infographic_service import infographic_service
from app.services.routine_service import routine_service
from app.services.maintenance_service import maintenance_service
from app.services.google_calendar_service import google_calendar_service
from app.services.server_updater import server_updater
from app.services.ota_service import ota_service
from app.services.setup_service import setup_service
from app.services.lamp_service import ADMIN, lamp_service


def _build_admin_kb(web_btn: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "keyboard": [
            [
                web_btn,
                {"text": "🎛 Головний пульт"},
                {"text": "💡 Освітлення"},
            ],
            [{"text": "🎵 Spotify"}, {"text": "⏱ Таймер"}, {"text": "📊 Клімат кімнати"}],
            [{"text": "📅 Календар & Розклад"}, {"text": "🌙 Режим DND"}, {"text": "🔊 Гучність & Звук"}],
            [{"text": "🩺 Діагностика лампи"}, {"text": "🔄 Оновити сервер"}, {"text": "📌 Інструкція"}],
        ],
        "resize_keyboard": True,
    }


def _build_girl_kb(web_btn: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "keyboard": [
            [
                web_btn,
                {"text": "🎛 Головний пульт"},
                {"text": "💡 Освітлення"},
            ],
            [{"text": "🎵 Spotify"}, {"text": "⏱ Таймер"}, {"text": "📊 Клімат кімнати"}],
            [{"text": "📅 Календар & Розклад"}, {"text": "🌙 Режим DND"}, {"text": "🔊 Гучність & Звук"}],
            [{"text": "🌤 Прогноз погоди"}, {"text": "📌 Інструкція"}],
        ],
        "resize_keyboard": True,
    }

GUIDE_TEXT = """<b>Що вміє лампа</b>

<b>Просто надішли сюди</b>
• Текст: з'явиться на екрані лампи
• Голосове: лампа його програє
• Гіфку або фото: покаже на екрані, можна лишити заставкою
• <code>14:30 Семінар</code> чи <code>Завтра 11:00 Іспит</code>: додасть у розклад

<b>Кнопки на лампі</b>
• Зверху: інше світло. Довго: вимкнути
• Ліворуч: наступний екран. Довго: нічний режим або таймер
• Праворуч: яскравість. Під час музики: наступна пісня
• Обидва боки 10 секунд: обрати інший Wi-Fi

<b>Корисне</b>
• /timer таймер, до трьох годин
• /lamp вибрати лампу, якщо їх кілька
• /setup Spotify, календар і тиша вночі
• Студія: усе керування на одній сторінці, кнопка внизу"""


class TelegramBotService:
    __slots__ = ("last_update_id", "synced", "webhook_cleared", "admin_preview_girl", "rename_pending", "username")

    def __init__(self) -> None:
        self.last_update_id: int = 0
        self.synced: bool = False
        self.webhook_cleared: bool = False
        self.admin_preview_girl: bool = False
        self.rename_pending: dict[str, str] = {}
        self.username: Optional[str] = None

    def public_name(self) -> Optional[str]:
        """Ім'я бота для коду на екрані лампи: '' якщо бота на сервері немає, None якщо ще не знаємо."""
        if not settings.SERVER_MANAGES_BOT or len(settings.TG_BOT_TOKEN) < 15:
            return ""
        return self.username or db_service.get_setting("bot_username", None)

    async def _api(self, method: str, payload: Dict[str, Any], timeout: float = 8.0) -> Optional[Dict[str, Any]]:
        if not settings.TG_BOT_TOKEN:
            return None
        url = f"https://api.telegram.org/bot{settings.TG_BOT_TOKEN}/{method}"
        try:
            resp = await http_pool.get().post(url, json=payload, timeout=timeout)
            if resp.status_code == 200:
                return resp.json()
        except Exception:
            pass
        return None

    async def _send_photo_bytes(self, chat_id: str, photo_bytes: bytes, caption: str, reply_markup: Optional[Dict[str, Any]] = None) -> bool:
        if not settings.TG_BOT_TOKEN:
            return False
        url = f"https://api.telegram.org/bot{settings.TG_BOT_TOKEN}/sendPhoto"
        files = {"photo": ("infographic.png", photo_bytes, "image/png")}
        data: Dict[str, Any] = {"chat_id": chat_id, "caption": caption}
        if reply_markup:
            data["reply_markup"] = orjson.dumps(reply_markup).decode("utf-8")
        try:
            resp = await http_pool.get().post(url, data=data, files=files, timeout=20.0)
            return resp.status_code == 200
        except Exception:
            return False

    async def _download_tg_file(self, file_id: str) -> Optional[bytes]:
        f_info = await self._api("getFile", {"file_id": file_id})
        f_path = (f_info.get("result") or {}).get("file_path") if isinstance(f_info, dict) else None
        if not f_path:
            return None
        dl_url = f"https://api.telegram.org/file/bot{settings.TG_BOT_TOKEN}/{f_path}"
        try:
            resp = await http_pool.get().get(dl_url, timeout=25.0)
            return resp.content if resp.status_code == 200 else None
        except Exception:
            return None

    async def _pin_message(self, chat_id: str, message_id: int) -> bool:
        """Автоматично закріплює вітальне вікно-інструкцію в шапці чату."""
        res = await self._api("pinChatMessage", {
            "chat_id": chat_id,
            "message_id": message_id,
            "disable_notification": True,
        })
        return bool(res and res.get("ok"))

    @staticmethod
    def _web_button(text: str = "📱 Відкрити Web Studio") -> Dict[str, Any]:
        """Формує нативну кнопку Mini App (web_app) для HTTPS або звичайний URL лінк з динамічним версійним Cache-Buster."""
        base_url = state_service.resolve_public_url(settings.PUBLIC_SERVER_URL)
        clean_base = base_url.rstrip("/")
        app_url = f"{clean_base}/?v={settings.VERSION}"
        if app_url.startswith("https://"):
            return {"text": text, "web_app": {"url": app_url}}
        return {"text": text, "url": app_url}

    def _admin_kb(self) -> Dict[str, Any]:
        return _build_admin_kb(self._web_button("📱 Studio"))

    @staticmethod
    def _weather_message(w: Dict[str, Any]) -> str:
        from app.services.weather_ai_service import RAIN_CODES
        if w.get("outdoor_available"):
            wet = w["rain_prob_6h"] >= 45 or w["weather_code"] in RAIN_CODES
            tip = "Варто взяти парасольку ☂️" if wet else "Опадів найближчим часом не очікується"
            outdoors = (
                f"• На вулиці: <b>{w['weather_desc']}</b>, {w['outdoor_temp']:+.1f}°C\n"
                f"• Вітер: {w['wind_kmh']} км/год, ймовірність опадів: {w['rain_prob_6h']}%\n"
            )
        else:
            tip = "Прогноз зараз недоступний, спробуйте за хвилину"
            outdoors = "• На вулиці: даних поки немає\n"
        return (
            f"🌤 <b>ПОГОДА ТА ПРОГНОЗ</b>\n"
            f"━━━━━━━━━━━━━━━━━━\n"
            f"{outdoors}"
            f"• Барометр: {w.get('pressure_mm', 750.0):.0f} мм рт. ст. ({w.get('baro_verdict', 'стабільно')})\n\n"
            f"💡 {tip}."
        )

    def _girl_kb(self) -> Dict[str, Any]:
        return _build_girl_kb(self._web_button("📱 Studio"))

    @staticmethod
    def _get_auth_sets() -> Tuple[set[str], set[str]]:
        """Адміни й люди, у яких є своя лампа."""
        admins = state_service.admins()
        return admins, lamp_service.guests() - admins

    def _hub_main_view(self, chat_id: str, is_admin: bool, is_girl: bool) -> Tuple[str, Dict[str, Any]]:
        """Головний пульт «кнопка в кнопці»: компактне багатошарове меню."""
        text = self._build_status_text()
        buttons = [
            [
                {"text": "💡 Світло & Ефекти", "callback_data": "hub:light"},
                {"text": "📊 Клімат & Погода", "callback_data": "hub:climate"},
            ],
            [
                {"text": "🎵 Музика & Звук", "callback_data": "hub:audio"},
                {"text": "⏱ Фокус & Сон", "callback_data": "hub:routine"},
            ],
            [
                {"text": "🖼 Екран & Заставка", "callback_data": "hub:screen"},
                {"text": "📡 Змінити Wi-Fi (Точка доступу)", "callback_data": "cmd:start_ap"},
            ],
            [
                self._web_button("📱 Web Studio"),
            ],
        ]
        if len(lamp_service.visible()) > 1:
            buttons.insert(0, [{"text": f"Лампа: {lamp_service.name(self._chat_lamp(chat_id))}", "callback_data": f"lamp:{self._chat_lamp(chat_id)}"}])
        if is_admin:
            buttons.append([
                {"text": "🛠 Адмін-Центр", "callback_data": "hub:admin"},
                {"text": "🔄 Оновити статус", "callback_data": "hub:refresh"},
            ])
        else:
            buttons.append([
                {"text": "🔄 Оновити статус", "callback_data": "hub:refresh"},
                {"text": "📌 Інструкція", "callback_data": "hub:guide"},
            ])
        return text, {"inline_keyboard": buttons}

    @staticmethod
    def _modes_inline_kb() -> Dict[str, Any]:
        cur_m = state_service.latest_telemetry.get("m", 0)
        rows = []
        for i in range(0, len(MODES_UA), 2):
            row = [{"text": f"{'✅ ' if cur_m == i else ''}{MODES_UA[i]}", "callback_data": f"mode:{i}"}]
            if i + 1 < len(MODES_UA):
                row.append({"text": f"{'✅ ' if cur_m == i + 1 else ''}{MODES_UA[i + 1]}", "callback_data": f"mode:{i + 1}"})
            rows.append(row)
        rows.append([
            {"text": "🔆 Яскравість", "callback_data": "menu:brt"},
            {"text": "⏳ Таймер сну", "callback_data": "menu:sleep"},
        ])
        rows.append([
            {"text": "⬅️ Головне меню", "callback_data": "menu:hub"},
        ])
        return {"inline_keyboard": rows}

    @staticmethod
    def _brt_inline_kb() -> Dict[str, Any]:
        d = state_service.latest_telemetry
        b_idx = d.get("b_idx", 2)
        return {
            "inline_keyboard": [
                [
                    {"text": f"{'✅ ' if b_idx == 0 else ''}🌙 15% Нічник", "callback_data": "brt:0"},
                    {"text": f"{'✅ ' if b_idx == 1 else ''}☕ 35% М'яко", "callback_data": "brt:1"},
                ],
                [
                    {"text": f"{'✅ ' if b_idx == 2 else ''}✨ 65% Робота", "callback_data": "brt:2"},
                    {"text": f"{'✅ ' if b_idx == 3 else ''}☀️ 100% Максимум", "callback_data": "brt:3"},
                ],
                [
                    {"text": "💡 До вибору режимів", "callback_data": "hub:light"},
                    {"text": "⬅️ Головне меню", "callback_data": "menu:hub"},
                ],
            ]
        }

    @staticmethod
    def _sleep_inline_kb() -> Dict[str, Any]:
        return {
            "inline_keyboard": [
                [
                    {"text": "⏳ 15 хв", "callback_data": "sleep:15"},
                    {"text": "⏳ 30 хв", "callback_data": "sleep:30"},
                    {"text": "⏳ 45 хв", "callback_data": "sleep:45"},
                ],
                [
                    {"text": "⏳ 60 хв", "callback_data": "sleep:60"},
                    {"text": "⏳ 90 хв", "callback_data": "sleep:90"},
                    {"text": "❌ Скасувати", "callback_data": "sleep:0"},
                ],
                [
                    {"text": "💡 До вибору режимів", "callback_data": "hub:light"},
                    {"text": "⬅️ Головне меню", "callback_data": "menu:hub"},
                ],
            ]
        }

    @staticmethod
    def _volume_inline_kb() -> Dict[str, Any]:
        d = state_service.latest_telemetry
        vol = d.get("vol", 12)
        muted = d.get("muted", False)
        t_beep = d.get("t_beep", True)
        t_prof = d.get("t_prof", 0)
        mute_lbl = "🔊 Увімкнути звук" if muted else "🔇 Без звуку (Mute)"
        beep_lbl = f"🔘 Кліки кнопок: {'ВКЛ' if t_beep else 'ВИКЛ'}"
        return {
            "inline_keyboard": [
                [
                    {"text": mute_lbl, "callback_data": "vol:mute"},
                    {"text": f"{'✅ ' if not muted and vol <= 5 else ''}🌙 Тихо (20%)", "callback_data": "vol:4"},
                ],
                [
                    {"text": f"{'✅ ' if not muted and 10 <= vol <= 14 else ''}☕ Комфорт (55%)", "callback_data": "vol:12"},
                    {"text": f"{'✅ ' if not muted and vol >= 19 else ''}🔊 Гучно (90%)", "callback_data": "vol:20"},
                ],
                [
                    {"text": "🔉 -10%", "callback_data": "vol:down"},
                    {"text": "🔊 +10%", "callback_data": "vol:up"},
                    {"text": beep_lbl, "callback_data": "vol:beep"},
                ],
                [
                    {"text": f"{'✅ ' if t_prof == 0 else ''}🍎 Apple Tock", "callback_data": "tprof:0"},
                    {"text": f"{'✅ ' if t_prof == 1 else ''}🪵 Wood Tap", "callback_data": "tprof:1"},
                    {"text": f"{'✅ ' if t_prof == 2 else ''}🫧 Soft Pop", "callback_data": "tprof:2"},
                ],
                [
                    {"text": "🎵 Spotify плеєр", "callback_data": "hub:spotify"},
                    {"text": "⬅️ Головне меню", "callback_data": "menu:hub"},
                ],
            ]
        }

    @staticmethod
    def _timer_view() -> tuple[str, Dict[str, Any]]:
        timer = routine_service.get_timer()
        if timer["active"]:
            left = max(1, round(timer["remaining_sec"] / 60))
            text = f"⏱ <b>Таймер</b>\nЛишилось {left} хв" + (" (на паузі)" if timer["paused"] else "")
            rows = [[{"text": "Зупинити", "callback_data": "timer:0"}]]
        else:
            text = "⏱ <b>Таймер</b>\nНа скільки поставити? У кінці лампа подзвонить."
            rows = [[{"text": f"{m} хв", "callback_data": f"timer:{m}"} for m in group] for group in ((5, 10, 15), (25, 45, 60))]
        rows.append([{"text": "⬅️ Головне меню", "callback_data": "menu:hub"}])
        return text, {"inline_keyboard": rows}

    @staticmethod
    def _dnd_inline_kb() -> Dict[str, Any]:
        d = state_service.latest_telemetry
        dnd = d.get("dnd", False)
        qh = routine_service.get_quiet_hours()
        toggle_txt = "☀️ Вимкнути режим DND" if dnd else "🌙 Увімкнути режим DND (Тиша + нічник)"
        qh_txt = f"Тихі години: {qh['start']} - {qh['end']} ({'ВКЛ' if qh['enabled'] else 'ВИКЛ'})"
        return {
            "inline_keyboard": [
                [{"text": toggle_txt, "callback_data": "dnd:toggle"}],
                [{"text": f"⏰ {qh_txt}", "callback_data": "dnd:quiet_info"}],
                [{"text": "⬅️ Головне меню", "callback_data": "menu:hub"}],
            ]
        }

    @staticmethod
    async def _calendar_view(base_url: str = "", is_viewer: bool = False) -> Tuple[str, Dict[str, Any]]:
        is_linked = google_calendar_service.is_linked()
        link_type = google_calendar_service.get_link_type()
        if link_type == "ical":
            link_status = "Google Календар: <b>Підключено (iCal) ✅</b>"
        elif link_type == "oauth":
            link_status = "Google Календар: <b>Підключено (OAuth) ✅</b>"
        else:
            link_status = "Google Календар: <b>Не підключено ❌</b>"

        next_ev = await google_calendar_service.get_next_event()
        events = await google_calendar_service.get_upcoming_events(max_results=8)

        next_txt = "<i>Немає запланованих подій на найближчий час</i>"
        if next_ev:
            soon_badge = " 🔥 <b>(Скоро!)</b>" if next_ev.get("is_soon") else ""
            min_txt = f" (через {next_ev['min_until']} хв)" if next_ev.get("min_until", 0) > 0 else ""
            next_txt = f"• <b>{next_ev['time']}</b> — {next_ev['summary']}{min_txt}{soon_badge}"

        ev_lines = []
        for ev in events:
            d_str = f" ({ev['date']})" if ev.get("date") else ""
            src_sym = "🇬" if ev.get("source") == "google" else "📝"
            ev_lines.append(f"{src_sym} <b>{ev['time']}{d_str}</b> — {ev['summary']}")

        ev_block = "\n".join(ev_lines) if ev_lines else "<i>Список подій порожній</i>"

        hint_txt = (
            "💡 <i>Щоб додати подію, напишіть у чат повідомлення у форматі:\n<code>15:30 Зустріч</code> або <code>Завтра 11:00 Семінар</code></i>"
            if not is_viewer else
            "👀 <i>Режим перегляду: ви бачите запланований розклад дня без можливості його редагування.</i>"
        )

        text = (
            f"📅 <b>КАЛЕНДАР ТА РОЗКЛАД</b>\n"
            f"━━━━━━━━━━━━━━━━━━\n"
            f"{link_status}\n\n"
            f"📌 <b>Найближча подія на екрані лампи:</b>\n{next_txt}\n\n"
            f"📋 <b>Майбутні події:</b>\n{ev_block}\n\n"
            f"{hint_txt}"
        )

        buttons = []
        if not is_viewer:
            for ev in events[:4]:
                buttons.append([{"text": f"🗑 {ev['time']} {ev['summary'][:18]}", "callback_data": f"cal_act:del_{ev['id']}"}])
        buttons.append([{"text": "🔄 Оновити розклад", "callback_data": "cal_act:refresh"}])
        if not is_viewer:
            if not is_linked:
                auth_url = google_calendar_service.get_authorize_url(base_url)
                if auth_url:
                    buttons.append([{"text": "🔗 Підключити Google Календар", "url": auth_url}])
                else:
                    buttons.append([{"text": "⚙️ Налаштувати Google ID/Secret", "callback_data": "google:setup_info"}])
            else:
                buttons.append([{"text": "🔌 Відключити Google Календар", "callback_data": "cal_act:disconnect"}])
        buttons.append([{"text": "⬅️ Головне меню", "callback_data": "menu:hub"}])

        return text, {"inline_keyboard": buttons}

    async def _ask_first_light(self, chat_id: str) -> None:
        """Перше знайомство: одне запитання, і лампа в кімнаті одразу відповідає світлом."""
        await self._api("sendMessage", {
            "chat_id": chat_id,
            "text": "<b>Привіт! Лампа тепер твоя.</b>\n\nЯким світлом засвітити її зараз? Обери, і глянь на неї.",
            "parse_mode": "HTML",
            "reply_markup": {"inline_keyboard": [
                [{"text": "🕯 Тепле", "callback_data": "setup_mood:cozy"}, {"text": "🌸 Сакура", "callback_data": "setup_mood:sakura"}],
                [{"text": "🌊 Океан", "callback_data": "setup_mood:ocean"}, {"text": "❄️ Північне сяйво", "callback_data": "setup_mood:nordic"}],
                [{"text": "☢️ Чорнобиль", "callback_data": "setup_mood:chornobyl"}],
            ]},
        })

    # Тиша вночі перемикається по колу однією кнопкою
    _QUIET_CHOICES = (("22:00", "08:00"), ("23:00", "08:00"), ("23:00", "09:00"), ("00:00", "10:00"), None)

    def _setup_view(self) -> Tuple[str, Dict[str, Any]]:
        """Усе, що варто підключити, одним списком. Нічого не обов'язкове, порядок довільний."""
        base = state_service.resolve_public_url(settings.PUBLIC_SERVER_URL).rstrip("/")
        rows: List[List[Dict[str, Any]]] = []
        for service, linked, on, off, menu in (
            ("spotify", spotify_service.is_linked(), "✅ Spotify підключено", "🎵 Підключити Spotify", "hub:spotify"),
            ("calendar", google_calendar_service.is_linked(), "✅ Календар підключено", "📅 Підключити Google Календар", "cal_act:refresh"),
        ):
            rows.append([{"text": on, "callback_data": menu} if linked
                         else {"text": off, "url": sign_box_url(f"{base}/connect/{service}/{current_lamp()}", ttl_sec=7 * 86400)}])
        quiet = routine_service.get_quiet_hours()
        rows.append([{"text": f"🌙 Тиша вночі: {quiet['start']}–{quiet['end']}" if quiet["enabled"] else "🌙 Тиша вночі: вимкнено",
                      "callback_data": "setup_quiet"}])
        rows.append([self._web_button("📱 Відкрити студію")])
        rows.append([{"text": "Готово", "callback_data": "setup_done"}])
        return (
            "<b>Лампа готова, нею вже можна користуватися.</b>\n\n"
            "За бажанням підключи ще:\n"
            "• Spotify: обкладинка пісні на екрані, світло в її кольорах\n"
            "• Календар: найближча справа перед очима\n"
            "• Тиша вночі: лампа не дзвенить, натисни, щоб змінити години\n\n"
            "Повернутися сюди можна будь-коли: /setup"
        ), {"inline_keyboard": rows}

    async def _show_setup(self, chat_id: str, msg_id: Optional[int] = None) -> None:
        text, keyboard = self._setup_view()
        payload = {"chat_id": chat_id, "text": text, "parse_mode": "HTML", "reply_markup": keyboard}
        if msg_id is None:
            res = await self._api("sendMessage", payload)
            msg_id = ((res or {}).get("result") or {}).get("message_id")
        else:
            await self._api("editMessageText", {**payload, "message_id": msg_id})
        if msg_id:
            db_service.set_setting("setup_message", f"{chat_id}:{msg_id}")

    async def refresh_setup(self) -> None:
        """Ставить галочку в списку, щойно людина повернулася з входу в Spotify чи Google."""
        chat_id, _, msg_id = str(db_service.get_setting("setup_message", "") or "").rpartition(":")
        if chat_id and msg_id.isdigit():
            await self._show_setup(chat_id, int(msg_id))

    async def _finish_setup(self, chat_id: str, msg_id: int) -> None:
        for step in ("quiet_hours", "portal_tour"):
            setup_service.advance_step(step, "done")
        db_service.set_setting("setup_message", "")
        await self._api("editMessageText", {"chat_id": chat_id, "message_id": msg_id, "text": GUIDE_TEXT, "parse_mode": "HTML"})
        await self._api("sendMessage", {
            "chat_id": chat_id,
            "text": "Готово. Кнопки внизу керують світлом, звуком і таймером.",
            "reply_markup": self._girl_kb(),
        })

    @staticmethod
    def _build_status_text() -> str:
        d = state_service.latest_telemetry
        is_on = state_service.is_online()
        sec = state_service.seconds_since_seen()
        status_line = "🟢 В мережі" if is_on else f"🔴 Офлайн ({sec or '?'} с тому)"

        t_val = d.get("t", 22.0)
        h_val = d.get("h", 50.0)
        p_val = d.get("p", 750.0)
        p_diff = d.get("p_diff", 0.0)
        trend_sym = "→ стабільно" if abs(p_diff) < 0.7 else ("↑ зростає" if p_diff > 0 else "↓ падає")

        # Оцінка мікроклімату
        hum_eval = "Комфортно"
        if h_val < 40:
            hum_eval = "Сухе повітря"
        elif h_val > 65:
            hum_eval = "Висока вологість"

        m_idx = d.get("m", 0)
        m_name = MODES_UA[m_idx % len(MODES_UA)]
        b_pct = d.get("b_pct", 65)
        vol = d.get("vol", 12)
        muted = d.get("muted", False)
        t_beep = d.get("t_beep", True)
        rssi = d.get("rssi", -60)
        dnd = d.get("dnd", False)

        timer = routine_service.get_timer()
        timer_line = f"⏱ Таймер: <b>{max(1, round(timer['remaining_sec'] / 60))} хв</b>\n" if timer["active"] else ""

        vol_str = "🔇 MUTE" if muted or vol == 0 else f"{int(vol * 100 / 21)}% ({vol}/21)"
        brt_str = f"{b_pct}%"

        sp_st = spotify_service.get_cached_state()
        sp_line = f"🎵 Spotify: {sp_st['title']} — {sp_st['artist']}" if sp_st.get("playing") else "🎵 Spotify: Пауза / Не активний"

        return (
            f"🏠 <b>SMARTLAMP · СТАТУС ТА МІКРОКЛІМАТ</b>\n"
            f"━━━━━━━━━━━━━━━━━━\n"
            f"📡 Зв'язок: {status_line} (Wi-Fi: {rssi} dBm)\n"
            f"🌡 Температура: <b>{t_val:.1f}°C</b>\n"
            f"💧 Вологість: <b>{h_val:.0f}%</b> ({hum_eval})\n"
            f"🧭 Атмосферний тиск: <b>{p_val:.0f} мм рт. ст.</b> ({trend_sym})\n\n"
            f"💡 Освітлення: <b>{m_name}</b> ({brt_str})\n"
            f"{timer_line}"
            f"🌙 Режим DND: <b>{'Увімкнено 🌙' if dnd else 'Вимкнено'}</b>\n"
            f"🔊 Гучність: <b>{vol_str}</b> (Кліки: {'ВКЛ' if t_beep else 'ВИКЛ'})\n"
            f"{sp_line}"
        )

    @staticmethod
    def _build_spotify_view(base_url: str = "") -> Tuple[str, Dict[str, Any]]:
        st = spotify_service.get_cached_state()
        playing = st.get("playing", False)
        title = st.get("title", "")
        artist = st.get("artist", "")
        prog_ms = st.get("progress_ms", 0)
        dur_ms = st.get("duration_ms", 0)

        c_sec = prog_ms // 1000
        d_sec = dur_ms // 1000
        time_str = f"{c_sec // 60:02d}:{c_sec % 60:02d} / {d_sec // 60:02d}:{d_sec % 60:02d}"

        if not spotify_service.is_linked():
            auth_url = spotify_service.get_authorize_url(base_url)
            text = (
                "🎵 <b>SPOTIFY VINYL HUB · НЕ ПІДКЛЮЧЕНО</b>\n\n"
                "Для синхронізації вінілового плеєра на дисплеї лампи, динамічної підсвітки AmbiLight "
                "та відображення назв треків — підключіть Spotify акаунт через OAuth2:"
            )
            buttons = []
            if auth_url:
                buttons.append([{"text": "🔗 Підключити Spotify", "url": auth_url}])
            else:
                text += "\n\n⚠️ <i>Ключі Spotify ще не налаштовані. Натисніть кнопку нижче для швидкого налаштування.</i>"
                buttons.append([{"text": "⚙️ Як налаштувати Spotify (інструкція)", "callback_data": "spotify:setup_info"}])
            buttons.append([
                {"text": "🔄 Перевірити статус", "callback_data": "spotify:refresh"},
                {"text": "⬅️ Головне меню", "callback_data": "menu:hub"},
            ])
            return text, {"inline_keyboard": buttons}

        status_str = "▶️ Грає" if playing else "⏸ Пауза"
        view_label = "🖼 Обкладинка" if int(db_service.get_setting("spotify_view", 0) or 0) else "💿 Платівка"
        track_info = f"<b>{title}</b>\n👤 {artist}\n⏱ {time_str}" if title else "<i>Очікування початку треку...</i>"
        text = (
            f"🎵 <b>SPOTIFY ПЛЕЄР</b>\n"
            f"━━━━━━━━━━━━━━━━━━\n"
            f"Статус: {status_str} · На лампі: <b>{view_label}</b>\n\n"
            f"{track_info}\n\n"
            f"💡 Вінілова платівка обертається на екрані лампи (Вікно 3) та живить AmbiLight підсвітку."
        )

        kb = {
            "inline_keyboard": [
                [
                    {"text": "⏮ Попередній", "callback_data": "sp_act:previous"},
                    {"text": "⏸ Пауза" if playing else "▶️ Грати", "callback_data": "sp_act:play_pause"},
                    {"text": "⏭ Наступний", "callback_data": "sp_act:next"},
                ],
                [
                    {"text": f"На лампі: {view_label}", "callback_data": "spotify:toggle_view"},
                ],
                [
                    {"text": "🎨 Увімкнути Spotify AmbiLight", "callback_data": "mode:11"},
                    {"text": "🔄 Оновити", "callback_data": "spotify:refresh"},
                ],
                [
                    {"text": "🔌 Відключити Spotify", "callback_data": "sp_act:disconnect"},
                    {"text": "⬅️ Головне меню", "callback_data": "menu:hub"},
                ],
            ]
        }
        return text, kb

    @staticmethod
    def _rotate_inline_kb(cur_angle: int = 0) -> Dict[str, Any]:
        return {
            "inline_keyboard": [
                [
                    {"text": "⏪ -45°", "callback_data": "rot:-45"},
                    {"text": "◀️ -15°", "callback_data": "rot:-15"},
                    {"text": "➖ -1°", "callback_data": "rot:-1"},
                    {"text": "➕ +1°", "callback_data": "rot:+1"},
                    {"text": "▶️ +15°", "callback_data": "rot:+15"},
                    {"text": "⏩ +45°", "callback_data": "rot:+45"},
                ],
                [
                    {"text": f"{'✅ ' if cur_angle == 0 else ''}0° (Норма)", "callback_data": "rot_set:0"},
                    {"text": f"{'✅ ' if cur_angle == 90 else ''}90°", "callback_data": "rot_set:90"},
                    {"text": f"{'✅ ' if cur_angle == 180 else ''}180°", "callback_data": "rot_set:180"},
                    {"text": f"{'✅ ' if cur_angle == 270 else ''}270°", "callback_data": "rot_set:270"},
                ],
                [
                    {"text": f"📍 Поточний кут: {cur_angle}°", "callback_data": "rot:noop"},
                ],
                [
                    {"text": "⬅️ Головне меню", "callback_data": "menu:hub"},
                ],
            ]
        }

    @staticmethod
    def _gallery_inline_kb() -> Dict[str, Any]:
        media_list = db_service.list_custom_media()
        active_saver = db_service.get_setting("active_saver_name", "")
        visual_media = [m for m in media_list if m.get("media_type") != "sound" and not m.get("name", "").startswith("voice_")]

        rows = []
        cl_style = int(db_service.get_setting("climate_bg_style", "0") or 0)
        style_label = "🎨 Жива аура" if cl_style == 1 else "🌑 Глибокий графіт"
        rows.append([
            {"text": f"🖼 Фон годинника: {style_label}", "callback_data": "climate:toggle_bg_gallery"},
            {"text": "⏰ Показати циферблат", "callback_data": "clock:show"},
        ])

        if not visual_media:
            rows.append([{"text": "📭 Колекція порожня. Надішліть гіфку чи наліпку!", "callback_data": "noop"}])
        else:
            for i in range(0, min(len(visual_media), 14), 2):
                m1 = visual_media[i]
                t1 = m1.get("title") or m1["name"]
                pre1 = "✅ " if m1["name"] == active_saver else "🎬 "
                r = [{"text": f"{pre1}{t1[:15]}", "callback_data": f"med_view:{m1['name']}"}]
                if i + 1 < len(visual_media):
                    m2 = visual_media[i + 1]
                    t2 = m2.get("title") or m2["name"]
                    pre2 = "✅ " if m2["name"] == active_saver else "🎬 "
                    r.append({"text": f"{pre2}{t2[:15]}", "callback_data": f"med_view:{m2['name']}"})
                rows.append(r)

        rows.append([
            {"text": "🕰 Класичний маятник (Стандарт)", "callback_data": "med_restore_pendulum"},
        ])
        rows.append([
            {"text": "⏹ Зупинити показ (Годинник)", "callback_data": "med_stop"},
            {"text": "⬅️ Головне меню", "callback_data": "menu:hub"},
        ])
        return {"inline_keyboard": rows}

    @staticmethod
    def _media_detail_kb(media_name: str) -> Dict[str, Any]:
        active_saver = db_service.get_setting("active_saver_name", "")
        is_active = (media_name == active_saver)
        saver_lbl = "✅ Вже є заставкою" if is_active else "📌 Зробити постійною заставкою"
        return {
            "inline_keyboard": [
                [
                    {"text": "▶️ Увімкнути на лампі", "callback_data": f"play_media:{media_name}"},
                    {"text": saver_lbl, "callback_data": f"med_saver:{media_name}"},
                ],
                [
                    {"text": "✏️ Перейменувати", "callback_data": f"med_rename:{media_name}"},
                    {"text": "🗑 Видалити", "callback_data": f"med_del:{media_name}"},
                ],
                [
                    {"text": "⏱ 15 хв", "callback_data": "med_timer:15"},
                    {"text": "⏱ 1 год", "callback_data": "med_timer:60"},
                    {"text": "♾ Постійно", "callback_data": "med_timer:0"},
                ],
                [
                    {"text": "⬅️ До списку колекції", "callback_data": "menu:gallery"},
                ],
            ]
        }

    @staticmethod
    def _media_control_inline_kb(media_name: str) -> Dict[str, Any]:
        return {
            "inline_keyboard": [
                [
                    {"text": "✏️ Дати назву", "callback_data": f"med_rename:{media_name}"},
                    {"text": "📌 Встановити заставкою", "callback_data": f"med_saver:{media_name}"},
                ],
                [
                    {"text": "♾ Постійний показ", "callback_data": "med_timer:0"},
                    {"text": "⏱ 15 хв", "callback_data": "med_timer:15"},
                    {"text": "⏱ 1 год", "callback_data": "med_timer:60"},
                ],
                [
                    {"text": "🖼 Моя колекція", "callback_data": "menu:gallery"},
                    {"text": "⏹ Зупинити показ", "callback_data": "med_stop"},
                ],
            ]
        }

    # ── Кілька ламп: кожен чат керує тією, яку вибрав у /lamp ──

    @staticmethod
    def _chat_lamp(chat_id: str) -> str:
        is_admin = chat_id in state_service.admins()
        chosen = str(db_service.get_setting(f"bot_lamp:{chat_id}", "") or "")
        if chosen in (lamp_service.ids() if is_admin else lamp_service.lamps_of(chat_id)):
            return chosen
        return lamp_service.home(ADMIN if is_admin else chat_id)

    async def _for_chat(self, handler: Callable[[Dict[str, Any]], Awaitable[None]], update: Dict[str, Any]) -> None:
        chat_id = str(((update.get("message") or update).get("chat") or {}).get("id", ""))
        show_only(None if chat_id in state_service.admins() else lamp_service.lamps_of(chat_id))
        with for_lamp(self._chat_lamp(chat_id)):
            await handler(update)

    @staticmethod
    def _someone_elses_lamp() -> bool:
        """Адмін дивиться на лампу іншої людини: її календар він лише читає."""
        return lamp_service.person() not in ("", ADMIN)

    async def tell_lamp_people(self, text: str, admins_only: bool = False) -> None:
        """Новина про цю лампу: для її людини й адмінів."""
        person = "" if admins_only else lamp_service.person_chat()
        for chat_id in (state_service.admins() | {person}) - {""}:
            await self._api("sendMessage", {"chat_id": chat_id, "text": lamp_service.label(text), "parse_mode": "HTML"})

    async def tell_missed_note(self, text: str) -> None:
        """Настав час нагадування, а лампа не на зв'язку."""
        await self.tell_lamp_people(f"⏰ {html.escape(text)}\n\nЦе нагадування для лампи, але вона зараз не на зв'язку.", admins_only=True)

    async def tell_crash(self, firmware: str) -> None:
        """Лампа перезапустилася через збій. Якщо вона падає по колу, кажемо про це раз на годину."""
        if time.time() - float(db_service.get_setting(f"crash_told:{current_lamp()}", 0) or 0) < 3600:
            return
        db_service.set_setting(f"crash_told:{current_lamp()}", time.time())
        await self.tell_lamp_people(f"⚠️ Лампа перезапустилася через збій. Прошивка: {html.escape(firmware or 'невідома')}. Запис про нього збережено на сервері.", admins_only=True)

    async def tell_claude_connected(self, access_id: str, host: str) -> None:
        """Про кожен новий доступ адмін дізнається одразу й може забрати його одним дотиком."""
        for chat_id in state_service.admins():
            await self._api("sendMessage", {
                "chat_id": chat_id,
                "text": f"Claude тепер може керувати лампами ({'застосунок на комп’ютері' if host != 'claude.ai' else host}).\nЯкщо це не ти, забери доступ і зміни пароль студії.",
                "reply_markup": {"inline_keyboard": [[{"text": "Забрати доступ", "callback_data": f"claude_off:{access_id}"}]]},
            })

    def _lamps_view(self, chat_id: str) -> Tuple[str, Dict[str, Any]]:
        chosen = self._chat_lamp(chat_id)
        return "<b>Якою лампою керувати звідси?</b>", {"inline_keyboard": [
            [{"text": ("✅ " if lamp_id == chosen else "") + lamp_service.name(lamp_id), "callback_data": f"lamp:{lamp_id}"}]
            for lamp_id in lamp_service.visible()
        ]}

    async def _handle_callback(self, cb: Dict[str, Any]) -> None:
        cb_id = cb.get("id", "")
        data = cb.get("data", "")
        chat_id = str((cb.get("message") or {}).get("chat", {}).get("id", ""))
        msg_id = (cb.get("message") or {}).get("message_id")

        allowed_admins, allowed_girls = self._get_auth_sets()
        if chat_id not in allowed_admins and chat_id not in allowed_girls:
            await self._api("answerCallbackQuery", {"callback_query_id": cb_id, "text": "⛔ Доступ обмежено."})
            return

        is_real_admin = (chat_id in allowed_admins)
        is_admin = is_real_admin
        is_girl = (chat_id in allowed_girls)
        if self.admin_preview_girl and is_admin:
            is_admin = False
            is_girl = True

        if data.startswith("mode:"):
            m = int(data.split(":")[1])
            state_service.enqueue_raw({"set_mode": m})
            await self._api("answerCallbackQuery", {"callback_query_id": cb_id, "text": f"Режим: {MODES_UA[m % len(MODES_UA)]}"})
            await self._api("editMessageReplyMarkup", {"chat_id": chat_id, "message_id": msg_id, "reply_markup": self._modes_inline_kb()})

        elif data.startswith("brt:"):
            arg = data.split(":")[1]
            if arg == "auto":
                state_service.enqueue_raw({"set_brt": "auto"})
                await self._api("answerCallbackQuery", {"callback_query_id": cb_id, "text": "Авто-яскравість увімкнена"})
            else:
                idx = int(arg)
                state_service.enqueue_raw({"set_brt": str(idx)})
                await self._api("answerCallbackQuery", {"callback_query_id": cb_id, "text": f"Яскравість: {idx}"})
            await self._api("editMessageReplyMarkup", {"chat_id": chat_id, "message_id": msg_id, "reply_markup": self._brt_inline_kb()})

        elif data.startswith("sleep:"):
            dur = int(data.split(":")[1])
            state_service.enqueue_raw({"sleep": dur})
            await self._api("answerCallbackQuery", {"callback_query_id": cb_id, "text": f"Таймер сну: {dur} хв" if dur > 0 else "Таймер сну вимкнено"})
            await self._api("editMessageText", {
                "chat_id": chat_id,
                "message_id": msg_id,
                "text": f"⏳ Таймер сну встановлено на {dur} хв." if dur > 0 else "⏳ Таймер сну скасовано.",
                "reply_markup": self._modes_inline_kb(),
            })

        elif data.startswith("vol:"):
            v_arg = data.split(":")[1]
            d = state_service.latest_telemetry
            cur_vol = d.get("vol", 12)
            cur_muted = d.get("muted", False)
            cur_beep = d.get("t_beep", True)

            if v_arg == "mute":
                new_m = not cur_muted
                state_service.enqueue_raw({"muted": new_m})
                ans = "🔇 Звук вимкнено (Mute)" if new_m else "🔊 Звук увімкнено"
            elif v_arg == "beep":
                new_b = not cur_beep
                state_service.enqueue_raw({"touch_beep": new_b})
                ans = f"🔘 Кліки кнопок: {'ВКЛ' if new_b else 'ВИКЛ'}"
            elif v_arg == "up":
                new_v = min(21, cur_vol + 2)
                state_service.enqueue_raw({"volume": new_v, "muted": False})
                ans = f"🔊 Гучність: {int(new_v * 100 / 21)}%"
            elif v_arg == "down":
                new_v = max(0, cur_vol - 2)
                state_service.enqueue_raw({"volume": new_v})
                ans = f"🔉 Гучність: {int(new_v * 100 / 21)}%"
            else:
                new_v = int(v_arg)
                state_service.enqueue_raw({"volume": new_v, "muted": False})
                ans = f"🔊 Гучність: {int(new_v * 100 / 21)}%"

            await self._api("answerCallbackQuery", {"callback_query_id": cb_id, "text": ans})
            await self._api("editMessageReplyMarkup", {"chat_id": chat_id, "message_id": msg_id, "reply_markup": self._volume_inline_kb()})

        elif data.startswith("tprof:"):
            prof = int(data.split(":", 1)[1])
            state_service.enqueue_raw({"touch_profile": prof, "muted": False})
            prof_names = ["🍎 Apple Tock", "🪵 Wood Tap", "🫧 Soft Pop"]
            p_name = prof_names[prof] if prof < 3 else "Apple Tock"
            ans = f"Звук встановлено: {p_name}"
            await self._api("answerCallbackQuery", {"callback_query_id": cb_id, "text": ans})
            await self._api("editMessageReplyMarkup", {"chat_id": chat_id, "message_id": msg_id, "reply_markup": self._volume_inline_kb()})

        elif data == "menu:volume":
            await self._api("answerCallbackQuery", {"callback_query_id": cb_id})
            await self._api("editMessageText", {
                "chat_id": chat_id,
                "message_id": msg_id,
                "text": "🔊 <b>КЕРУВАННЯ ГУЧНІСТЮ ТА ЗВУКОМ</b>\nОберіть рівень або стиль клацання сенсорних кнопок:",
                "parse_mode": "HTML",
                "reply_markup": self._volume_inline_kb(),
            })

        elif data.startswith(("timer:", "pomo:")):
            value = data.split(":", 1)[1]
            minutes = int(value) if value.isdigit() else 0
            timer = routine_service.start_timer(minutes) if minutes else routine_service.stop_timer()
            timer_t, timer_k = self._timer_view()
            await self._api("answerCallbackQuery", {"callback_query_id": cb_id, "text": f"Таймер на {timer['minutes']} хв" if minutes else "Таймер зупинено"})
            await self._api("editMessageText", {"chat_id": chat_id, "message_id": msg_id, "text": timer_t, "parse_mode": "HTML", "reply_markup": timer_k})

        elif data == "dnd:toggle":
            res = state_service.toggle_dnd()
            new_dnd = bool(res.get("dnd"))
            ans = "🌙 Режим DND увімкнено (Нічник 10% + MUTE)" if new_dnd else f"☀️ Режим DND вимкнено (яскравість {res.get('brt_pct', 50)}%)"
            await self._api("answerCallbackQuery", {"callback_query_id": cb_id, "text": ans})
            await self._api("editMessageReplyMarkup", {"chat_id": chat_id, "message_id": msg_id, "reply_markup": self._dnd_inline_kb()})

        elif data.startswith("claude_off:"):
            if not is_real_admin:
                await self._api("answerCallbackQuery", {"callback_query_id": cb_id, "text": "Це може лише адміністратор"})
                return
            db_service.delete_claude_access(data.split(":", 1)[1])
            await self._api("answerCallbackQuery", {"callback_query_id": cb_id, "text": "Доступ забрано"})
            await self._api("editMessageText", {"chat_id": chat_id, "message_id": msg_id, "text": "Claude більше не має доступу до ламп."})

        elif data == "dnd:quiet_info":
            qh = routine_service.get_quiet_hours()
            await self._api("answerCallbackQuery", {
                "callback_query_id": cb_id,
                "text": f"Тихі години: щодня з {qh['start']} до {qh['end']}. Звук вимикається автоматично.",
                "show_alert": True,
            })

        elif data.startswith("cal_act:"):
            sub = data.split(":", 1)[1]
            is_viewer = is_admin and self._someone_elses_lamp()
            if sub == "refresh":
                google_calendar_service.invalidate()
                cal_t, cal_k = await self._calendar_view(settings.PUBLIC_SERVER_URL, is_viewer=is_viewer)
                await self._api("answerCallbackQuery", {"callback_query_id": cb_id, "text": "Розклад оновлено!"})
                await self._api("editMessageText", {"chat_id": chat_id, "message_id": msg_id, "text": cal_t, "parse_mode": "HTML", "reply_markup": cal_k})
            elif sub.startswith("del_"):
                if is_viewer:
                    await self._api("answerCallbackQuery", {"callback_query_id": cb_id, "text": "⛔ Редагування календаря доступне лише власниці", "show_alert": True})
                    return
                ev_id = sub[4:]
                await google_calendar_service.delete_event(ev_id)
                google_calendar_service.invalidate()
                cal_t, cal_k = await self._calendar_view(settings.PUBLIC_SERVER_URL, is_viewer=False)
                await self._api("answerCallbackQuery", {"callback_query_id": cb_id, "text": "🗑 Подію видалено!"})
                await self._api("editMessageText", {"chat_id": chat_id, "message_id": msg_id, "text": cal_t, "parse_mode": "HTML", "reply_markup": cal_k})
            elif sub == "disconnect":
                if is_viewer:
                    await self._api("answerCallbackQuery", {"callback_query_id": cb_id, "text": "⛔ Відключення календаря доступне лише власниці", "show_alert": True})
                    return
                google_calendar_service.disconnect()
                cal_t, cal_k = await self._calendar_view(settings.PUBLIC_SERVER_URL, is_viewer=False)
                await self._api("answerCallbackQuery", {"callback_query_id": cb_id, "text": "Google Календар відключено"})
                await self._api("editMessageText", {"chat_id": chat_id, "message_id": msg_id, "text": cal_t, "parse_mode": "HTML", "reply_markup": cal_k})

        elif data.startswith("sp_act:"):
            action = data.split(":")[1]
            if action == "disconnect":
                spotify_service.disconnect()
                await self._api("answerCallbackQuery", {"callback_query_id": cb_id, "text": "Spotify відключено"})
                sp_t, sp_k = self._build_spotify_view(settings.PUBLIC_SERVER_URL)
                await self._api("editMessageText", {"chat_id": chat_id, "message_id": msg_id, "text": sp_t, "parse_mode": "HTML", "reply_markup": sp_k})
            elif action == "play_pause":
                cur_p = spotify_service.get_cached_state().get("playing", False)
                await spotify_service.player_action("pause" if cur_p else "play")
                await asyncio.sleep(0.4)
                sp_t, sp_k = self._build_spotify_view(settings.PUBLIC_SERVER_URL)
                await self._api("answerCallbackQuery", {"callback_query_id": cb_id, "text": "Spotify: play/pause"})
                await self._api("editMessageText", {"chat_id": chat_id, "message_id": msg_id, "text": sp_t, "parse_mode": "HTML", "reply_markup": sp_k})
            else:
                await spotify_service.player_action(action)
                await asyncio.sleep(0.4)
                sp_t, sp_k = self._build_spotify_view(settings.PUBLIC_SERVER_URL)
                await self._api("answerCallbackQuery", {"callback_query_id": cb_id, "text": f"Spotify: {action}"})
                await self._api("editMessageText", {"chat_id": chat_id, "message_id": msg_id, "text": sp_t, "parse_mode": "HTML", "reply_markup": sp_k})

        elif data in ("spotify:toggle_view", "spotify:toggle_bg"):
            new_view = 0 if int(db_service.get_setting("spotify_view", 0) or 0) else 1
            state_service.enqueue_raw({"sp_view": new_view})
            style_msg = "🖼 На лампі буде обкладинка" if new_view else "💿 На лампі буде платівка"
            sp_t, sp_k = self._build_spotify_view(settings.PUBLIC_SERVER_URL)
            await self._api("answerCallbackQuery", {"callback_query_id": cb_id, "text": style_msg})
            await self._api("editMessageText", {"chat_id": chat_id, "message_id": msg_id, "text": sp_t, "parse_mode": "HTML", "reply_markup": sp_k})

        elif data == "spotify:refresh":
            await asyncio.sleep(0.3)
            sp_t, sp_k = self._build_spotify_view(settings.PUBLIC_SERVER_URL)
            await self._api("answerCallbackQuery", {"callback_query_id": cb_id, "text": "Дані Spotify оновлено"})
            await self._api("editMessageText", {"chat_id": chat_id, "message_id": msg_id, "text": sp_t, "parse_mode": "HTML", "reply_markup": sp_k})

        elif data.startswith("med_view:"):
            name = data.split(":", 1)[1]
            info = db_service.get_media_by_name(name)
            if not info:
                await self._api("answerCallbackQuery", {"callback_query_id": cb_id, "text": "Елемент не знайдено"})
                return
            await self._api("answerCallbackQuery", {"callback_query_id": cb_id})
            t_title = info.get("title") or info["name"]
            msg_t = (
                f"🎬 <b>{t_title}</b>\n"
                f"━━━━━━━━━━━━━━━━━━\n"
                f"• Тип: {info['media_type'].upper()} ({info['frames']} кадрів, {info['fps']} FPS)\n"
                f"• Розмір: {info['byte_size'] // 1024} КБ\n\n"
                f"Оберіть потрібну дію:"
            )
            await self._api("editMessageText", {
                "chat_id": chat_id,
                "message_id": msg_id,
                "text": msg_t,
                "parse_mode": "HTML",
                "reply_markup": self._media_detail_kb(name),
            })

        elif data.startswith("med_rename:"):
            name = data.split(":", 1)[1]
            self.rename_pending[chat_id] = name
            await self._api("answerCallbackQuery", {"callback_query_id": cb_id})
            await self._api("sendMessage", {
                "chat_id": chat_id,
                "text": (
                    "✍️ <b>Введіть нову назву для цієї наліпки/гіфки:</b>\n"
                    "<i>Надішліть будь-який текст у цей чат (підтримуються українські літери, пробіли та емодзі, наприклад: <code>🐱 Мурчик</code> чи <code>🔥 Затишний камін</code>).</i>"
                ),
                "parse_mode": "HTML",
            })

        elif data.startswith("med_del:"):
            name = data.split(":", 1)[1]
            safe_name = re.sub(r"[^a-zA-Z0-9_-]", "", name)
            fpath = db_service.delete_custom_media(name)
            for target_p in (fpath, os.path.join(settings.STICKERS_DIR, f"{safe_name}_thumb.png")):
                if target_p and os.path.exists(target_p):
                    try:
                        os.remove(target_p)
                    except OSError:
                        pass
            memory_guard.recalculate_disk_usage()
            await self._api("answerCallbackQuery", {"callback_query_id": cb_id, "text": "🗑 Видалено з колекції!"})
            await self._api("editMessageText", {
                "chat_id": chat_id,
                "message_id": msg_id,
                "text": "🖼 <b>КОЛЕКЦІЯ АНІМАЦІЙ ТА ЗАСТАВОК:</b>\nЕлемент видалено. Оберіть наступний:",
                "parse_mode": "HTML",
                "reply_markup": self._gallery_inline_kb(),
            })

        elif data == "med_restore_pendulum":
            db_service.set_active_saver("")
            state_service.enqueue_raw({"clear_saver": True})
            await self._api("answerCallbackQuery", {"callback_query_id": cb_id, "text": "🕰 Повернуто маятник!"})
            await self._api("editMessageText", {
                "chat_id": chat_id,
                "message_id": msg_id,
                "text": "🖼 <b>КОЛЕКЦІЯ АНІМАЦІЙ ТА ЗАСТАВОК:</b>\n✅ Встановлено класичний швейцарський маятник як постійну заставку!",
                "parse_mode": "HTML",
                "reply_markup": self._gallery_inline_kb(),
            })

        elif data.startswith("play_media:"):
            name = data.split(":", 1)[1]
            try:
                media_service.trigger_saved_media(name, settings.PUBLIC_SERVER_URL)
                info = db_service.get_media_by_name(name)
                d_title = (info.get("title") if info else "") or name
                await self._api("answerCallbackQuery", {"callback_query_id": cb_id, "text": f"Запущено «{d_title}»!"})
            except Exception as e:
                await self._api("answerCallbackQuery", {"callback_query_id": cb_id, "text": f"Помилка: {e}"})

        elif data.startswith("med_timer:"):
            t_min = int(data.split(":")[1])
            media_service.set_timer(t_min)
            msg_t = f"⏱ Таймер показу: {t_min} хв!" if t_min > 0 else "♾ Анімація крутиться постійно!"
            await self._api("answerCallbackQuery", {"callback_query_id": cb_id, "text": msg_t})

        elif data == "climate:toggle_bg_gallery":
            cur_cl = int(db_service.get_setting("climate_bg_style", "0") or 0)
            new_cl = 1 if cur_cl == 0 else 0
            db_service.set_setting("climate_bg_style", str(new_cl))
            state_service.enqueue_raw({"cl_bg": new_cl})
            ans_text = "🎨 Стиль циферблата: Жива аура" if new_cl == 1 else "🌑 Стиль циферблата: Глибокий графіт"
            await self._api("answerCallbackQuery", {"callback_query_id": cb_id, "text": ans_text})
            await self._api("editMessageReplyMarkup", {
                "chat_id": chat_id,
                "message_id": msg_id,
                "reply_markup": self._gallery_inline_kb(),
            })

        elif data == "clock:show":
            state_service.enqueue_raw({"set_screen": 0})
            await self._api("answerCallbackQuery", {"callback_query_id": cb_id, "text": "⏰ Головний циферблат увімкнено!"})

        elif data == "med_stop":
            media_service.stop_media()
            await self._api("answerCallbackQuery", {"callback_query_id": cb_id, "text": "⏹ Показ зупинено! Екран повернуто"})

        elif data.startswith("med_saver:"):
            s_name = data.split(":", 1)[1]
            try:
                media_service.trigger_saved_media(s_name, settings.PUBLIC_SERVER_URL, set_as_saver=True)
                await self._api("answerCallbackQuery", {"callback_query_id": cb_id, "text": f"📌 '{s_name}' встановлено заставкою!"})
            except Exception as e:
                await self._api("answerCallbackQuery", {"callback_query_id": cb_id, "text": f"Помилка: {e}"})

        elif data == "menu:gallery":
            await self._api("answerCallbackQuery", {"callback_query_id": cb_id})
            await self._api("editMessageText", {
                "chat_id": chat_id,
                "message_id": msg_id,
                "text": "🖼 <b>ГАЛЕРЕЯ АНІМАЦІЙ ТА ЗАСТАВОК:</b>\nОберіть елемент для виведення на круглий дисплей:",
                "parse_mode": "HTML",
                "reply_markup": self._gallery_inline_kb(),
            })

        elif data == "menu:modes":
            await self._api("answerCallbackQuery", {"callback_query_id": cb_id})
            await self._api("editMessageText", {
                "chat_id": chat_id,
                "message_id": msg_id,
                "text": "💡 <b>ВИБІР РЕЖИМУ ОСВІТЛЕННЯ:</b>",
                "parse_mode": "HTML",
                "reply_markup": self._modes_inline_kb(),
            })

        elif data == "menu:brt":
            await self._api("answerCallbackQuery", {"callback_query_id": cb_id})
            await self._api("editMessageText", {
                "chat_id": chat_id,
                "message_id": msg_id,
                "text": "🔆 <b>РЕГУЛЮВАННЯ ЯСКРАВОСТІ СВІТЛА:</b>",
                "parse_mode": "HTML",
                "reply_markup": self._brt_inline_kb(),
            })

        elif data == "menu:sleep":
            await self._api("answerCallbackQuery", {"callback_query_id": cb_id})
            await self._api("editMessageText", {
                "chat_id": chat_id,
                "message_id": msg_id,
                "text": "⏳ <b>ТАЙМЕР СНУ:</b>\nОберіть тривалість автоматичного вимкнення світла:",
                "parse_mode": "HTML",
                "reply_markup": self._sleep_inline_kb(),
            })

        elif data == "menu:infographic_get":
            await self._api("answerCallbackQuery", {"callback_query_id": cb_id, "text": "Генерую графік..."})
            png_bytes = infographic_service.generate_status_infographic()
            await self._send_photo_bytes(chat_id, png_bytes, caption="📊 Мікроклімат за останні 24 години.")

        elif data == "menu:hub":
            await self._api("answerCallbackQuery", {"callback_query_id": cb_id})
            hub_t, hub_k = self._hub_main_view(chat_id, is_admin, is_girl)
            await self._api("editMessageText", {
                "chat_id": chat_id,
                "message_id": msg_id,
                "text": hub_t,
                "parse_mode": "HTML",
                "reply_markup": hub_k,
            })

        elif data == "hub:light":
            await self._api("answerCallbackQuery", {"callback_query_id": cb_id})
            await self._api("editMessageText", {
                "chat_id": chat_id,
                "message_id": msg_id,
                "text": "💡 <b>КЕРУВАННЯ ОСВІТЛЕННЯМ</b>\nОберіть режим атмосферного освітлення або налаштуйте яскравість:",
                "parse_mode": "HTML",
                "reply_markup": self._modes_inline_kb(),
            })

        elif data == "hub:climate" or data == "climate:toggle_bg":
            if data == "climate:toggle_bg":
                cur_cl = int(db_service.get_setting("climate_bg_style", "0") or 0)
                new_cl = 1 if cur_cl == 0 else 0
                db_service.set_setting("climate_bg_style", str(new_cl))
                state_service.enqueue_raw({"cl_bg": new_cl})
                ans_text = "🎨 Стиль циферблата: Жива аура" if new_cl == 1 else "🌑 Стиль циферблата: Глибокий графіт"
                await self._api("answerCallbackQuery", {"callback_query_id": cb_id, "text": ans_text})
            else:
                await self._api("answerCallbackQuery", {"callback_query_id": cb_id})

            d = state_service.latest_telemetry
            t_val = d.get("t", 22.0)
            h_val = d.get("h", 50.0)
            p_val = d.get("p", 750.0)
            p_diff = d.get("p_diff", 0.0)
            trend_sym = "→ стабільно" if abs(p_diff) < 0.7 else ("↑ зростає" if p_diff > 0 else "↓ падає")
            cl_style = int(db_service.get_setting("climate_bg_style", "0") or 0)
            style_label = "🌑 Глибокий графіт" if cl_style == 0 else "🎨 Жива аура"
            clim_t = (
                f"📊 <b>МІКРОКЛІМАТ КІМНАТИ ТА ЦИФЕРБЛАТ</b>\n"
                f"━━━━━━━━━━━━━━━━━━\n"
                f"🌡 Температура: <b>{t_val:.1f}°C</b>\n"
                f"💧 Вологість: <b>{h_val:.0f}%</b>\n"
                f"🧭 Атмосферний тиск: <b>{p_val:.0f} мм рт. ст.</b> ({trend_sym})\n"
                f"🖼 Стиль екрана 1: <b>{style_label}</b>\n\n"
                f"💾 <b>Чорна скринька</b>: сенсори записують історію навіть під час відключень світла!"
            )
            clim_k = {
                "inline_keyboard": [
                    [
                        {"text": "📈 Графік за 24 години", "callback_data": "menu:infographic_get"},
                        {"text": "🌤 Прогноз для Києва", "callback_data": "hub:weather"},
                    ],
                    [
                        {"text": f"🖼 Стиль фону: {'🎨 Жива аура' if cl_style == 1 else '🌑 Глибокий графіт'}", "callback_data": "climate:toggle_bg"},
                    ],
                    [{"text": "⚙️ Калібрування клімату", "callback_data": "hub:climate_calib"}],
                    [{"text": "⬅️ Головне меню", "callback_data": "menu:hub"}],
                ]
            }
            await self._api("editMessageText", {
                "chat_id": chat_id,
                "message_id": msg_id,
                "text": clim_t,
                "parse_mode": "HTML",
                "reply_markup": clim_k,
            })

        elif data == "hub:climate_calib":
            await self._api("answerCallbackQuery", {"callback_query_id": cb_id})
            d = state_service.latest_telemetry
            cur_to = d.get("t_off", 0.0)
            cur_ho = d.get("h_off", 0.0)
            cur_po = d.get("p_off", 0.0)
            cal_msg = (
                "⚙️ <b>КАЛІБРУВАННЯ КЛІМАТУ SMARTLAMP</b>\n"
                "━━━━━━━━━━━━━━━━━━\n"
                f"• Зміщення температури: <b>{cur_to:+.1f}°C</b> (нагрівання корпусу лампа враховує сама)\n"
                f"• Зміщення вологості: <b>{cur_ho:+.0f}%</b>\n"
                f"• Зміщення барометра: <b>{cur_po:+.0f} мм</b>\n\n"
                "Швидкі пресети або введіть команду <code>/calib [t] [h] [p]</code>:"
            )
            cal_k = {
                "inline_keyboard": [
                    [
                        {"text": "🌡 -0.5°C", "callback_data": "cmd:calib:-0.5:0:0"},
                        {"text": "🌡 0.0°C (Завод)", "callback_data": "cmd:calib:0.0:0:0"},
                        {"text": "🌡 +0.5°C", "callback_data": "cmd:calib:0.5:0:0"},
                    ],
                    [
                        {"text": "💧 0% (Завод)", "callback_data": f"cmd:calib:{cur_to}:0:0"},
                        {"text": "💧 -5%", "callback_data": f"cmd:calib:{cur_to}:-5:0"},
                        {"text": "💧 -10%", "callback_data": f"cmd:calib:{cur_to}:-10:0"},
                    ],
                    [{"text": "⬅️ Назад до клімату", "callback_data": "hub:climate"}],
                ]
            }
            await self._api("editMessageText", {
                "chat_id": chat_id,
                "message_id": msg_id,
                "text": cal_msg,
                "parse_mode": "HTML",
                "reply_markup": cal_k,
            })

        elif data.startswith("cmd:calib:"):
            await self._api("answerCallbackQuery", {"callback_query_id": cb_id})
            parts = data.split(":")
            if len(parts) >= 5:
                to_val = float(parts[2])
                ho_val = float(parts[3])
                po_val = float(parts[4])
                cal_cmd = {"t_off": to_val, "h_off": ho_val, "p_off": po_val}
                db_service.set_setting("climate_t_off", str(to_val))
                db_service.set_setting("climate_h_off", str(ho_val))
                db_service.set_setting("climate_p_off", str(po_val))
                state_service.enqueue_raw(cal_cmd)
                await self._api("sendMessage", {
                    "chat_id": chat_id,
                    "text": f"✅ Застосовано зміщення: T={to_val:+.1f}°C, H={ho_val:+.0f}%, P={po_val:+.0f} мм",
                })

        elif data == "hub:weather":
            await self._api("answerCallbackQuery", {"callback_query_id": cb_id})
            res = await weather_ai_service.generate_smart_briefing()
            w = res["weather"]
            w_msg = self._weather_message(w)
            w_k = {
                "inline_keyboard": [
                    [{"text": "⬅️ До клімату", "callback_data": "hub:climate"}, {"text": "⬅️ Головне меню", "callback_data": "menu:hub"}],
                ]
            }
            await self._api("editMessageText", {
                "chat_id": chat_id,
                "message_id": msg_id,
                "text": w_msg,
                "parse_mode": "HTML",
                "reply_markup": w_k,
            })

        elif data == "hub:audio":
            await self._api("answerCallbackQuery", {"callback_query_id": cb_id})
            audio_t = (
                "🎵 <b>АУДІОХАБ ТА ЗВУКИ ЛАМПИ</b>\n"
                "━━━━━━━━━━━━━━━━━━\n"
                "Оберіть потрібний розділ керування:\n\n"
                "• <b>Гучність та звуки кнопок</b>: рівень гучності, увімкнення/вимкнення кліків та вибір звукового стилю кнопок (Apple Tock, Wood Tap, Soft Pop).\n"
                "• <b>Spotify плеєр</b>: керування треками, обкладинка на екрані та візуалізація AmbiLight."
            )
            audio_k = {
                "inline_keyboard": [
                    [{"text": "🔊 Гучність та звуки кнопок", "callback_data": "menu:volume"}],
                    [{"text": "🎵 Spotify плеєр", "callback_data": "hub:spotify"}],
                    [{"text": "⬅️ Головне меню", "callback_data": "menu:hub"}],
                ]
            }
            await self._api("editMessageText", {
                "chat_id": chat_id,
                "message_id": msg_id,
                "text": audio_t,
                "parse_mode": "HTML",
                "reply_markup": audio_k,
            })

        elif data == "hub:spotify":
            await self._api("answerCallbackQuery", {"callback_query_id": cb_id})
            sp_t, sp_k = self._build_spotify_view(settings.PUBLIC_SERVER_URL)
            await self._api("editMessageText", {
                "chat_id": chat_id,
                "message_id": msg_id,
                "text": sp_t,
                "parse_mode": "HTML",
                "reply_markup": sp_k,
            })

        elif data == "hub:routine":
            await self._api("answerCallbackQuery", {"callback_query_id": cb_id})
            routine_t = (
                "⏱ <b>ТАЙМЕР ТА РЕЖИМ СНУ</b>\n"
                "━━━━━━━━━━━━━━━━━━\n"
                "Оберіть дію або налаштуйте тихі години:"
            )
            routine_k = {
                "inline_keyboard": [
                    [{"text": "⏱ Таймер", "callback_data": "hub:timer"}],
                    [{"text": "🌙 Режим DND (Не турбувати)", "callback_data": "hub:dnd_menu"}],
                    [{"text": "⏳ Таймер сну (Вимкнення світла)", "callback_data": "menu:sleep"}],
                    [{"text": "⬅️ Головне меню", "callback_data": "menu:hub"}],
                ]
            }
            await self._api("editMessageText", {
                "chat_id": chat_id,
                "message_id": msg_id,
                "text": routine_t,
                "parse_mode": "HTML",
                "reply_markup": routine_k,
            })

        elif data in ("hub:timer", "hub:pomo_menu"):
            timer_t, timer_k = self._timer_view()
            await self._api("answerCallbackQuery", {"callback_query_id": cb_id})
            await self._api("editMessageText", {"chat_id": chat_id, "message_id": msg_id, "text": timer_t, "parse_mode": "HTML", "reply_markup": timer_k})

        elif data == "hub:dnd_menu":
            await self._api("answerCallbackQuery", {"callback_query_id": cb_id})
            await self._api("editMessageText", {
                "chat_id": chat_id,
                "message_id": msg_id,
                "text": "🌙 <b>РЕЖИМ DND (ТИХА НІЧ)</b>\nПовна тиша та спокійне мінімальне світло.",
                "parse_mode": "HTML",
                "reply_markup": self._dnd_inline_kb(),
            })

        elif data in ("cmd:start_ap", "wifi:ap"):
            state_service.enqueue_raw({"sys_cmd": "start_ap"})
            await self._api("answerCallbackQuery", {"callback_query_id": cb_id, "text": "Глянь на екран лампи"})
            await self._api("sendMessage", {
                "chat_id": chat_id,
                "text": "<b>Обери інший Wi-Fi</b>\n\n"
                        "1. Наведи камеру телефона на код на екрані лампи й під'єднайся до її мережі.\n"
                        "2. На сторінці, що відкриється, обери свій Wi-Fi і введи пароль.\n\n"
                        "Якщо пароль не підійде, лампа скаже про це й дасть спробувати ще. Старий Wi-Fi вона не забуде, доки не під'єднається до нового.\n\n"
                        "Коли з ботом немає зв'язку, тримай обидва боки лампи 10 секунд",
                "parse_mode": "HTML",
            })

        elif data.startswith("rot:") or data.startswith("rot_set:") or data == "menu:rotate":
            cur_telemetry = state_service.latest_telemetry
            cur_angle = int(cur_telemetry.get("scr_ang", 0) or 0)
            if data == "rot:noop":
                await self._api("answerCallbackQuery", {"callback_query_id": cb_id})
                return
            if data.startswith("rot_set:"):
                new_angle = int(data.split(":")[1])
            elif data.startswith("rot:"):
                delta = int(data.split(":")[1])
                new_angle = (cur_angle + delta) % 360
            else:
                new_angle = cur_angle

            new_angle = (new_angle % 360 + 360) % 360
            if data != "menu:rotate":
                state_service.enqueue_raw({"screen_angle": new_angle})
                cur_telemetry["scr_ang"] = new_angle
                await self._api("answerCallbackQuery", {"callback_query_id": cb_id, "text": f"🔄 Повернуто на {new_angle}°"})
            else:
                await self._api("answerCallbackQuery", {"callback_query_id": cb_id})

            await self._api("editMessageText", {
                "chat_id": chat_id,
                "message_id": msg_id,
                "text": f"🔄 <b>ОРІЄНТАЦІЯ ТА ПОВОРОТ ЕКРАНА:</b>\n\n"
                        f"Поточний кут повороту: <b>{new_angle}°</b>\n\n"
                        f"Круглий екран GC9A01 можна повертати на <b>будь-який градус (0..359°)</b> для ідеального вирівнювання горизонту в корпусі шкатулки.\n\n"
                        f"Використовуйте кнопки для підлаштування, або надішліть команду:\n"
                        f"<code>/rotate 35</code> (або будь-який потрібний кут):",
                "parse_mode": "HTML",
                "reply_markup": self._rotate_inline_kb(new_angle),
            })

        elif data == "hub:screen":
            await self._api("answerCallbackQuery", {"callback_query_id": cb_id})
            await self._api("editMessageText", {
                "chat_id": chat_id,
                "message_id": msg_id,
                "text": "🖼 <b>ГАЛЕРЕЯ АНІМАЦІЙ ТА ЗАСТАВОК:</b>\nОберіть елемент для круглого дисплея:",
                "parse_mode": "HTML",
                "reply_markup": self._gallery_inline_kb(),
            })

        elif data == "hub:refresh":
            hub_t, hub_k = self._hub_main_view(chat_id, is_admin, is_girl)
            await self._api("answerCallbackQuery", {"callback_query_id": cb_id, "text": "Статус оновлено!"})
            await self._api("editMessageText", {
                "chat_id": chat_id,
                "message_id": msg_id,
                "text": hub_t,
                "parse_mode": "HTML",
                "reply_markup": hub_k,
            })

        elif data == "hub:guide":
            await self._api("answerCallbackQuery", {"callback_query_id": cb_id})
            await self._api("editMessageText", {
                "chat_id": chat_id,
                "message_id": msg_id,
                "text": GUIDE_TEXT,
                "parse_mode": "HTML",
                "reply_markup": {"inline_keyboard": [[{"text": "⬅️ Головне меню", "callback_data": "menu:hub"}]]},
            })

        elif data == "hub:admin":
            if not is_admin:
                await self._api("answerCallbackQuery", {"callback_query_id": cb_id, "text": "⛔ Лише для адміністратора"})
                return
            await self._api("answerCallbackQuery", {"callback_query_id": cb_id})
            role_st = "Власниця (Тест)" if self.admin_preview_girl else "Адміністратор"
            alerts_st = "🔔 ВКЛ" if db_service.get_viewer_alerts_enabled() else "🔕 ВИКЛ"
            admin_t = (
                "🛠 <b>АДМІНІСТРАТИВНИЙ ЦЕНТР SMARTLAMP</b>\n"
                "━━━━━━━━━━━━━━━━━━\n"
                "Керування системою, оновлення коду з GitHub та діагностика:"
            )
            admin_k = {
                "inline_keyboard": [
                    [{"text": "🩺 Діагностика лампи", "callback_data": "admin:health"}, {"text": "🔄 Оновити сервер", "callback_data": "admin:update"}],
                    [{"text": f"Сповіщення: {alerts_st}", "callback_data": "admin:toggle_alerts"}, {"text": "📅 Її розклад (Календар)", "callback_data": "admin:view_calendar"}],
                    [{"text": "💾 Бекап SQLite", "callback_data": "admin:backup"}, {"text": f"🎭 Перемкнути вигляд ({role_st})", "callback_data": "admin:toggle_view"}],
                    [{"text": "🎁 Скинути для передачі власниці", "callback_data": "admin:sandbox_reset"}],
                    [{"text": "⬅️ Головне меню", "callback_data": "menu:hub"}],
                ]
            }
            await self._api("editMessageText", {
                "chat_id": chat_id,
                "message_id": msg_id,
                "text": admin_t,
                "parse_mode": "HTML",
                "reply_markup": admin_k,
            })

        elif data == "admin:toggle_alerts":
            if not is_admin:
                await self._api("answerCallbackQuery", {"callback_query_id": cb_id, "text": "⛔ Лише для адміністратора"})
                return
            new_st = not db_service.get_viewer_alerts_enabled()
            db_service.set_viewer_alerts_enabled(new_st)
            ans = "🔔 Сповіщення про блекаути увімкнено" if new_st else "🔕 Сповіщення про блекаути вимкнено"
            await self._api("answerCallbackQuery", {"callback_query_id": cb_id, "text": ans})
            alerts_st = "🔔 ВКЛ" if new_st else "🔕 ВИКЛ"
            role_st = "Власниця (Тест)" if self.admin_preview_girl else "Адміністратор"
            admin_k = {
                "inline_keyboard": [
                    [{"text": "🩺 Діагностика лампи", "callback_data": "admin:health"}, {"text": "🔄 Оновити сервер", "callback_data": "admin:update"}],
                    [{"text": f"Сповіщення: {alerts_st}", "callback_data": "admin:toggle_alerts"}, {"text": "📅 Її розклад (Календар)", "callback_data": "admin:view_calendar"}],
                    [{"text": "💾 Бекап SQLite", "callback_data": "admin:backup"}, {"text": f"🎭 Перемкнути вигляд ({role_st})", "callback_data": "admin:toggle_view"}],
                    [{"text": "🎁 Скинути для передачі власниці", "callback_data": "admin:sandbox_reset"}],
                    [{"text": "⬅️ Головне меню", "callback_data": "menu:hub"}],
                ]
            }
            await self._api("editMessageReplyMarkup", {
                "chat_id": chat_id,
                "message_id": msg_id,
                "reply_markup": admin_k,
            })

        elif data == "admin:view_calendar":
            if not is_real_admin:
                await self._api("answerCallbackQuery", {"callback_query_id": cb_id, "text": "⛔ Лише для адміністратора"})
                return
            cal_t, cal_k = await self._calendar_view(settings.PUBLIC_SERVER_URL, is_viewer=True)
            await self._api("answerCallbackQuery", {"callback_query_id": cb_id})
            await self._api("editMessageText", {
                "chat_id": chat_id,
                "message_id": msg_id,
                "text": cal_t,
                "parse_mode": "HTML",
                "reply_markup": cal_k,
            })

        elif data.startswith("setup_mood:"):
            mood = data.split(":")[1].strip()
            setup_service.choose_light(mood)
            await self._api("answerCallbackQuery", {"callback_query_id": cb_id, "text": "Глянь на лампу"})
            await self._show_setup(chat_id, msg_id)

        elif data.startswith("lamp:"):
            lamp_id = data.split(":", 1)[1]
            if lamp_id in lamp_service.visible():
                db_service.set_setting(f"bot_lamp:{chat_id}", lamp_id)
            await self._api("answerCallbackQuery", {"callback_query_id": cb_id, "text": lamp_service.name(self._chat_lamp(chat_id))})
            text, keyboard = self._lamps_view(chat_id)
            await self._api("editMessageText", {"chat_id": chat_id, "message_id": msg_id, "text": text, "parse_mode": "HTML", "reply_markup": keyboard})

        elif data == "setup_quiet":
            now = routine_service.get_quiet_hours()
            current = (now["start"], now["end"]) if now["enabled"] else None
            choices = self._QUIET_CHOICES
            picked = choices[(choices.index(current) + 1) % len(choices)] if current in choices else choices[0]
            routine_service.set_quiet_hours(picked is not None, *(picked or (now["start"], now["end"])))
            await self._api("answerCallbackQuery", {"callback_query_id": cb_id})
            await self._show_setup(chat_id, msg_id)

        elif data == "setup_done":
            await self._api("answerCallbackQuery", {"callback_query_id": cb_id})
            await self._finish_setup(chat_id, msg_id)

        elif data == "setup_menu:mood":
            await self._api("answerCallbackQuery", {"callback_query_id": cb_id})
            await self._ask_first_light(chat_id)

        # Кнопки зі старих повідомлень і нагадувань ведуть до того самого списку
        elif data.startswith(("setup_skip:", "setup_next:", "setup_qh:")):
            await self._api("answerCallbackQuery", {"callback_query_id": cb_id})
            await self._show_setup(chat_id, msg_id)

        elif data.startswith("reminder_later:"):
            step = data.split(":")[1]
            setup_service.mark_reminder_sent(step)
            await self._api("answerCallbackQuery", {"callback_query_id": cb_id, "text": "Гаразд, нагадаю пізніше"})
            await self._api("editMessageText", {
                "chat_id": chat_id,
                "message_id": msg_id,
                "text": "Гаразд, нагадаю пізніше. Підключити самостійно можна будь-коли: /setup",
                "parse_mode": "HTML",
            })

        elif data.startswith("reminder_dismiss:"):
            step = data.split(":")[1]
            setup_service.advance_step(step, "dismissed")
            await self._api("answerCallbackQuery", {"callback_query_id": cb_id, "text": "Більше не нагадуватиму"})
            await self._api("editMessageText", {
                "chat_id": chat_id,
                "message_id": msg_id,
                "text": "Більше не нагадуватиму. Якщо захочеш підключити: /setup",
                "parse_mode": "HTML",
            })

        elif data.startswith("reset_act:"):
            act = data.split(":")[1]
            if act == "accounts":
                spotify_service.disconnect()
                google_calendar_service.disconnect()
                setup_service.advance_step("spotify", "pending")
                setup_service.advance_step("calendar", "pending")
                await self._api("answerCallbackQuery", {"callback_query_id": cb_id, "text": "Акаунти скинуто"})
                await self._api("editMessageText", {
                    "chat_id": chat_id,
                    "message_id": msg_id,
                    "text": "🔄 <b>Акаунти Spotify та Google Calendar успішно відключено!</b>\nWi-Fi та прив'язка збережені.",
                    "parse_mode": "HTML",
                })
            elif act == "factory":
                if not is_real_admin:
                    await self._api("answerCallbackQuery", {"callback_query_id": cb_id, "text": "⛔ Лише для адміністратора"})
                    return
                spotify_service.disconnect()
                google_calendar_service.disconnect()
                db_service.purge_sandbox_test_data()
                await self._api("answerCallbackQuery", {"callback_query_id": cb_id, "text": "Заводське скидання виконано"})
                await self._api("editMessageText", {
                    "chat_id": chat_id,
                    "message_id": msg_id,
                    "text": "📦 <b>Шкатулку повністю скинуто до заводського стану!</b>\nПрив'язку та всі акаунти очищено. Вона готова до вручення власниці! 🎁",
                    "parse_mode": "HTML",
                })

        elif data == "admin:health":
            if not is_real_admin:
                await self._api("answerCallbackQuery", {"callback_query_id": cb_id, "text": "⛔ Лише для адміністратора"})
                return
            rep = maintenance_service.get_health_report()
            box = rep["box"]
            srv = rep["server"]["resources"]
            t_msg = (
                f"🩺 <b>ДІАГНОСТИКА СИСТЕМИ SMARTLAMP</b>\n"
                f"━━━━━━━━━━━━━━━━━━\n"
                f"📡 Лампа: <b>{'🟢 Онлайн' if box['is_online'] else '🔴 Офлайн'}</b> (RSSI: {box['wifi_rssi_dbm']} dBm)\n"
                f"🌡 Кімната: {box['room_temperature']}°C, {box['room_humidity']}%, {box['room_pressure_mm']} мм\n"
                f"🔋 Вільна PSRAM: {box['psram_free_bytes'] // (1024*1024)} MB | Heap: {box['heap_free_bytes'] // 1024} KB\n"
                f"🖥 Сервер RAM: {srv.get('ram_rss_mb', 0):.1f} MB | Диск: {srv.get('storage_used_mb', 0):.1f} MB\n"
                f"🎵 Spotify: {'Підключено ✅' if rep['integrations']['spotify_linked'] else 'Не підключено ❌'}\n"
                f"📅 Google Календар: {'Підключено ✅' if rep['integrations']['google_calendar_linked'] else 'Не підключено ❌'}"
            )
            await self._api("answerCallbackQuery", {"callback_query_id": cb_id})
            await self._api("editMessageText", {
                "chat_id": chat_id,
                "message_id": msg_id,
                "text": t_msg,
                "parse_mode": "HTML",
                "reply_markup": {"inline_keyboard": [[{"text": "⬅️ До адмінки", "callback_data": "hub:admin"}, {"text": "⬅️ Головне меню", "callback_data": "menu:hub"}]]},
            })

        elif data == "admin:update":
            if not is_admin:
                await self._api("answerCallbackQuery", {"callback_query_id": cb_id, "text": "⛔ Лише для адміністратора"})
                return
            await self._api("answerCallbackQuery", {"callback_query_id": cb_id, "text": "Перевірка оновлень..."})
            st = await server_updater.check_for_updates_async()
            if not st.get("update_available"):
                await self._api("editMessageText", {
                    "chat_id": chat_id,
                    "message_id": msg_id,
                    "text": f"✅ <b>Сервер вже має найновішу версію!</b>\n• Поточний коміт: <code>{st.get('current_commit')}</code>\n• Опис: <i>{st.get('current_message')}</i>",
                    "parse_mode": "HTML",
                    "reply_markup": {"inline_keyboard": [[{"text": "⬅️ До адмінки", "callback_data": "hub:admin"}]]},
                })
            else:
                await self._api("editMessageText", {
                    "chat_id": chat_id,
                    "message_id": msg_id,
                    "text": f"🚀 <b>Застосовую оновлення...</b>\nНовий коміт: <code>{st.get('remote_commit')}</code>",
                    "parse_mode": "HTML",
                })
                res = await server_updater.perform_server_update()
                if not res.get("ok"):
                    await self._api("editMessageText", {
                        "chat_id": chat_id,
                        "message_id": msg_id,
                        "text": f"❌ Помилка оновлення: {res.get('error')}",
                        "reply_markup": {"inline_keyboard": [[{"text": "⬅️ До адмінки", "callback_data": "hub:admin"}]]},
                    })

        elif data == "admin:backup":
            if not is_real_admin:
                await self._api("answerCallbackQuery", {"callback_query_id": cb_id, "text": "⛔ Лише для адміністратора"})
                return
            await self._api("answerCallbackQuery", {"callback_query_id": cb_id, "text": "Створюю бекап..."})
            ok = await maintenance_service.send_weekly_backup_to_admin()
            ans_t = "✅ Резервну копію успішно відправлено адміністратору!" if ok else "❌ Помилка створення бекапу."
            await self._api("editMessageText", {
                "chat_id": chat_id,
                "message_id": msg_id,
                "text": ans_t,
                "reply_markup": {"inline_keyboard": [[{"text": "⬅️ До адмінки", "callback_data": "hub:admin"}]]},
            })

        elif data == "admin:toggle_view":
            if not is_real_admin:
                await self._api("answerCallbackQuery", {"callback_query_id": cb_id, "text": "⛔ Лише для адміністратора"})
                return
            self.admin_preview_girl = not self.admin_preview_girl
            ans = "🎭 Увімкнено вигляд власниці" if self.admin_preview_girl else "👑 Повернуто вигляд адміністратора"
            await self._api("answerCallbackQuery", {"callback_query_id": cb_id, "text": ans, "show_alert": True})
            hub_t, hub_k = self._hub_main_view(chat_id, not self.admin_preview_girl, True)
            await self._api("editMessageText", {
                "chat_id": chat_id,
                "message_id": msg_id,
                "text": hub_t,
                "parse_mode": "HTML",
                "reply_markup": hub_k,
            })

        elif data == "admin:sandbox_reset":
            if not is_admin:
                await self._api("answerCallbackQuery", {"callback_query_id": cb_id, "text": "⛔ Лише для адміністратора"})
                return
            spotify_service.disconnect()
            google_calendar_service.disconnect()
            purged = db_service.purge_sandbox_test_data()
            target_user = str(settings.TG_GIRL_ID or "")
            lamp_service.give(current_lamp(), target_user)
            db_service.log_event("admin", "sandbox", "reset_sandbox", {"purged": purged, "target_user": target_user})
            rep_msg = (
                "🎁 <b>ПЕРЕДПОДАРУНКОВЕ СКИДАННЯ ВИКОНАНО!</b>\n"
                "━━━━━━━━━━━━━━━━━━\n"
                "• Тестовий Spotify та Google Calendar відключено 🔌\n"
                f"• Очищено: події календаря ({purged.get('calendar_events', 0)}), "
                f"клімат ({purged.get('climate_history', 0)}), "
                f"блекаути ({purged.get('power_outages', 0)})\n"
                "• Збережено: кастомні .mbx гіфки, звуки та налаштування AI\n"
                f"• TG ID користувача закріплено: <b>{target_user}</b>"
            )
            await self._api("answerCallbackQuery", {"callback_query_id": cb_id, "text": "🎁 Скинуто для передачі власниці!", "show_alert": True})
            await self._api("editMessageText", {
                "chat_id": chat_id,
                "message_id": msg_id,
                "text": rep_msg,
                "parse_mode": "HTML",
                "reply_markup": {"inline_keyboard": [[{"text": "⬅️ До адмінки", "callback_data": "hub:admin"}]]},
            })

        elif data == "spotify:setup_info":
            await self._api("answerCallbackQuery", {"callback_query_id": cb_id})
            info_t = (
                "⚙️ <b>НАЛАШТУВАННЯ SPOTIFY DEVELOPER</b>\n"
                "━━━━━━━━━━━━━━━━━━\n"
                "1. Відкрийте <a href=\"https://developer.spotify.com/dashboard\">developer.spotify.com</a>\n"
                "2. Створіть додаток «SmartLamp»\n"
                "3. У Redirect URIs додайте:\n"
                f"   <code>{state_service.resolve_public_url(settings.PUBLIC_SERVER_URL)}/api/v5/spotify/callback</code>\n"
                "4. Скопіюйте <b>Client ID</b> та <b>Client Secret</b>\n"
                "5. Надішліть боту команду:\n"
                "   <code>/set_spotify &lt;CLIENT_ID&gt; &lt;CLIENT_SECRET&gt;</code>\n"
                "   або введіть їх через Web Studio!"
            )
            await self._api("editMessageText", {
                "chat_id": chat_id,
                "message_id": msg_id,
                "text": info_t,
                "parse_mode": "HTML",
                "disable_web_page_preview": True,
                "reply_markup": {"inline_keyboard": [[{"text": "⬅️ Назад", "callback_data": "hub:audio"}]]},
            })

        elif data == "google:setup_info":
            await self._api("answerCallbackQuery", {"callback_query_id": cb_id})
            info_t = (
                "⚙️ <b>ПІДКЛЮЧЕННЯ КАЛЕНДАРЯ НАСТІ</b>\n"
                "━━━━━━━━━━━━━━━━━━\n"
                "<b>Спосіб 1 (Швидкий iCal — 10 секунд без Google Cloud)</b>:\n"
                "1. Відкрийте <a href=\"https://calendar.google.com\">Google Calendar</a> на ПК або телефоні\n"
                "2. Натисніть ⚙️ Налаштування біля потрібного календаря\n"
                "3. Скопіюйте <b>«Таємна адреса у форматі iCal»</b> (.ics)\n"
                "4. Просто надішліть це посилання у цей чат або через команду:\n"
                "   <code>/set_calendar https://calendar.google.com/.../basic.ics</code>\n\n"
                "<b>Спосіб 2 (Офіційний Google OAuth)</b>:\n"
                "1. Створіть проєкт у Google Cloud Console\n"
                "2. Увімкніть Google Calendar API та налаштуйте OAuth Consent Screen\n"
                "3. Створіть OAuth Client ID (Web Application) з Redirect URI:\n"
                f"   <code>{state_service.resolve_public_url(settings.PUBLIC_SERVER_URL)}/api/v5/google/callback</code>\n"
                "4. Надішліть боту команду:\n"
                "   <code>/set_google &lt;CLIENT_ID&gt; &lt;CLIENT_SECRET&gt;</code>"
            )
            await self._api("editMessageText", {
                "chat_id": chat_id,
                "message_id": msg_id,
                "text": info_t,
                "parse_mode": "HTML",
                "disable_web_page_preview": True,
                "reply_markup": {"inline_keyboard": [[{"text": "⬅️ Назад", "callback_data": "hub:routine"}]]},
            })

    async def _handle_message(self, msg: Dict[str, Any]) -> None:
        chat_id = str((msg.get("chat") or {}).get("id", ""))
        sender = (msg.get("from") or {}).get("first_name", "Telegram")
        text = (msg.get("text") or msg.get("caption") or "").strip()

        allowed_admins, allowed_girls = self._get_auth_sets()

        # Авторизація через криптографічний Deep-Link прив'язки (/start c_<claim_secret>)
        if text.startswith("/start"):
            args = text.split(maxsplit=1)
            token = args[1].strip() if len(args) > 1 else ""
            if token.startswith("c_"):
                claim_secret = token[2:].strip()
                lamp_id = lamp_service.claim(claim_secret, chat_id, is_admin=chat_id in allowed_admins)
                if not lamp_id:
                    await self._api("sendMessage", {
                        "chat_id": chat_id,
                        "text": "Цей код не підійшов: він застарів або лампа вже має власника. Наведи камеру на код, що зараз на її екрані.",
                    })
                    return
                lamp_service.remember_name(chat_id, sender)
                db_service.set_setting(f"bot_lamp:{chat_id}", lamp_id)
                use_lamp(lamp_id)
                db_service.log_event("user", "auth", "claim_device_deeplink", {"chat_id": chat_id, "prefix": claim_secret[:4]})
                await self._ask_first_light(chat_id)
                return

        # Авторизація адміністратора (лише якщо admin_id ще не задано в .env/БД або користувач вже в ALLOWED_ADMIN_IDS)
        if text.lower() == "/iam_admin":
            if not allowed_admins or chat_id in allowed_admins:
                state_service.save_admin_id(chat_id)
                await self._api("sendMessage", {"chat_id": chat_id, "text": "👑 Акаунт адміністратора підтверджено.", "reply_markup": self._admin_kb()})
            else:
                await self._api("sendMessage", {"chat_id": chat_id, "text": "⛔ Адміністратор вже зареєстрований."})
            return

        is_admin = (chat_id in allowed_admins)
        is_girl = (chat_id in allowed_girls)

        # Адміністративне керування передподарунковим скиданням та ID власниці
        if is_admin:
            if text.startswith("/set_girl"):
                parts = text.split()
                new_id = parts[1].strip() if len(parts) > 1 else (settings.TG_GIRL_ID or "")
                if not new_id or not lamp_service.give(current_lamp(), ADMIN if new_id in allowed_admins else new_id):
                    await self._api("sendMessage", {"chat_id": chat_id, "text": "Формат: <code>/set_girl &lt;TELEGRAM_ID&gt;</code>", "parse_mode": "HTML"})
                    return
                await self._api("sendMessage", {
                    "chat_id": chat_id,
                    "text": f"👑 «{lamp_service.name()}» тепер належить <code>{new_id}</code>",
                    "parse_mode": "HTML",
                    "reply_markup": self._admin_kb(),
                })
                return

            if text.startswith("/sandbox_reset") or "Скинути пісочницю" in text:
                spotify_service.disconnect()
                google_calendar_service.disconnect()
                purged = db_service.purge_sandbox_test_data()
                target_user = str(settings.TG_GIRL_ID or "")
                lamp_service.give(current_lamp(), target_user)
                db_service.log_event("admin", "sandbox", "reset_sandbox", {"purged": purged, "target_user": target_user})
                rep_msg = (
                    "🎁 <b>ПЕРЕДПОДАРУНКОВЕ СКИДАННЯ ВИКОНАНО!</b>\n"
                    "━━━━━━━━━━━━━━━━━━\n"
                    "• Тестовий Spotify та Google Calendar відключено 🔌\n"
                    f"• Очищено: події календаря ({purged.get('calendar_events', 0)}), "
                    f"клімат ({purged.get('climate_history', 0)}), "
                    f"блекаути ({purged.get('power_outages', 0)})\n"
                    "• Збережено: кастомні .mbx гіфки, звуки та налаштування AI\n"
                    f"• TG ID користувача: <b>{target_user or 'очікує QR привʼязки'}</b>"
                )
                await self._api("sendMessage", {
                    "chat_id": chat_id,
                    "text": rep_msg,
                    "parse_mode": "HTML",
                    "reply_markup": self._admin_kb(),
                })
                return

            if text.startswith("/server_update") or text.startswith("/update_server") or "Оновити сервер" in text:
                await self._api("sendMessage", {
                    "chat_id": chat_id,
                    "text": "🔍 <b>Перевірка оновлень на GitHub...</b>",
                    "parse_mode": "HTML",
                })
                st = await server_updater.check_for_updates_async()
                if not st.get("update_available"):
                    await self._api("sendMessage", {
                        "chat_id": chat_id,
                        "text": f"✅ <b>Сервер вже має найновішу версію!</b>\n• Поточний коміт: <code>{st.get('current_commit')}</code>\n• Опис: <i>{st.get('current_message')}</i>",
                        "parse_mode": "HTML",
                        "reply_markup": self._admin_kb(),
                    })
                    return
                await self._api("sendMessage", {
                    "chat_id": chat_id,
                    "text": (
                        f"🚀 <b>Знайдено оновлення!</b> (відставання: {st.get('commits_behind')} комітів)\n"
                        f"• Новий коміт: <code>{st.get('remote_commit')}</code>\n"
                        f"• Опис: <i>{st.get('remote_message')}</i>\n\n"
                        f"⏳ Створюю бекап бази та застосовую оновлення..."
                    ),
                    "parse_mode": "HTML",
                })
                res = await server_updater.perform_server_update()
                if not res.get("ok"):
                    await self._api("sendMessage", {
                        "chat_id": chat_id,
                        "text": f"❌ Помилка оновлення: {res.get('error')}",
                        "reply_markup": self._admin_kb(),
                    })
                return

            # Прийом .bin прошивки ESP32-S3 напряму в чаті Telegram (тільки для адміністратора)
            if "document" in msg and str(msg["document"].get("file_name", "")).lower().endswith(".bin"):
                doc = msg["document"]
                file_name = str(doc.get("file_name", "firmware.bin"))
                file_size = int(doc.get("file_size", 0) or 0)
                if file_size > settings.MAX_FW_SIZE:
                    max_mb = settings.MAX_FW_SIZE / (1024 * 1024)
                    await self._api("sendMessage", {
                        "chat_id": chat_id,
                        "text": f"❌ Файл <code>{file_name}</code> перевищує ліміт OTA-розділу ({max_mb:.1f} МБ).",
                        "parse_mode": "HTML",
                    })
                    return
                file_id = doc.get("file_id")
                if file_id:
                    await self._api("sendMessage", {
                        "chat_id": chat_id,
                        "text": f"⏳ Завантажую та перевіряю прошивку <code>{file_name}</code>...",
                        "parse_mode": "HTML",
                    })
                    raw_bin = await self._download_tg_file(file_id)
                    if not raw_bin:
                        await self._api("sendMessage", {"chat_id": chat_id, "text": "❌ Не вдалося завантажити файл із Telegram."})
                        return
                    try:
                        meta = ota_service.save_binary_bytes(raw_bin, settings.PUBLIC_SERVER_URL)
                        kb_size = meta["size"] / 1024.0
                        sha_short = meta["sha256"][:12]
                        if meta["box_online"]:
                            st_line = "⚡ Шкатулка онлайн — оновлення вже відправлено на плату!"
                        elif meta["replaced_previous"]:
                            st_line = "📦 Шкатулка офлайн — попередню прошивку в черзі <b>замінено</b> на цю останню."
                        else:
                            st_line = "📦 Шкатулка офлайн — прошивку поставлено в чергу (заллється одразу при увімкненні)."
                        await self._api("sendMessage", {
                            "chat_id": chat_id,
                            "text": (
                                f"🚀 <b>OTA ПРОШИВКА ГОТОВА</b>\n"
                                f"━━━━━━━━━━━━━━━━━━\n"
                                f"• Файл: <code>{file_name}</code> ({kb_size:.1f} КБ)\n"
                                f"• SHA-256: <code>{sha_short}...</code>\n"
                                f"{st_line}"
                            ),
                            "parse_mode": "HTML",
                            "reply_markup": self._admin_kb(),
                        })
                    except Exception as ota_err:
                        detail = getattr(ota_err, "detail", str(ota_err))
                        await self._api("sendMessage", {
                            "chat_id": chat_id,
                            "text": f"❌ Помилка валідації прошивки: {detail}",
                            "reply_markup": self._admin_kb(),
                        })
                    return

        if not is_admin and not is_girl:
            known = chat_id in lamp_service.known_people()
            await self._api("sendMessage", {"chat_id": chat_id, "text": NO_LAMP_YET if known else "⛔ Доступ обмежено. Приватна система SmartLamp."})
            return
        lamp_service.remember_name(chat_id, sender)

        # Перехоплення відповіді користувача для зміни назви наліпки/гіфки
        if chat_id in self.rename_pending and text and not text.startswith("/"):
            target_name = self.rename_pending.pop(chat_id)
            new_title = text.strip()[:48]
            db_service.update_media_title(target_name, new_title)
            await self._api("sendMessage", {
                "chat_id": chat_id,
                "text": f"✅ <b>Назву збережено:</b> «{new_title}» ✨\nТепер вона відображається у вашій колекції!",
                "parse_mode": "HTML",
                "reply_markup": self._gallery_inline_kb(),
            })
            return

        active_kb = self._admin_kb() if is_admin else self._girl_kb()
        online_note = "" if state_service.is_online() else "\n🌙 (Лампа офлайн — команду збережено, спрацює при появі живлення)"

        # 0. Прийом відеоповідомлень (Video Note / «Кружечки» Telegram)
        if "video_note" in msg:
            vn = msg["video_note"]
            file_id = vn.get("file_id")
            if file_id:
                raw_bytes = await self._download_tg_file(file_id)
                if raw_bytes:
                    save_tag = text or f"circle_{int(time.time())}"
                    try:
                        meta = await media_service.process_video_note_and_enqueue(raw_bytes, settings.PUBLIC_SERVER_URL, save_name=save_tag)
                        await self._api("sendMessage", {
                            "chat_id": chat_id,
                            "text": f"🎥 Відео-кружечок «{meta['name']}» запущено на круглому екрані лампи!{online_note}",
                            "reply_markup": self._media_control_inline_kb(meta["name"]),
                        })
                    except Exception as err:
                        logger.error("Error processing video_note: %s", err)
                        await self._api("sendMessage", {
                            "chat_id": chat_id,
                            "text": f"⚠️ Не вдалося обробити відео-кружечок: {err}",
                        })
                    return

        # 1. Прийом GIF-анімацій
        if "animation" in msg or ("document" in msg and str(msg["document"].get("file_name", "")).lower().endswith(".gif")):
            anim = msg.get("animation") or msg.get("document")
            file_id = anim.get("file_id")
            if file_id:
                raw_bytes = await self._download_tg_file(file_id)
                if raw_bytes:
                    save_tag = text or f"gif_{int(time.time())}"
                    try:
                        meta = await media_service.process_and_enqueue(raw_bytes, settings.PUBLIC_SERVER_URL, save_name=save_tag, set_as_saver=True)
                        await self._api("sendMessage", {
                            "chat_id": chat_id,
                            "text": f"🎞 Анімацію «{meta['name']}» запущено на екрані лампи!{online_note}",
                            "reply_markup": self._media_control_inline_kb(meta["name"]),
                        })
                    except Exception as err:
                        logger.error("Error processing animation: %s", err)
                        await self._api("sendMessage", {
                            "chat_id": chat_id,
                            "text": f"⚠️ Не вдалося обробити анімацію: {err}",
                        })
                    return

        # 1.5. Прийом стікерів (Stickers: статичні WebP, відео-стікери WebM, прев'ю TGS)
        if "sticker" in msg:
            stk = msg["sticker"]
            file_id = stk.get("file_id")
            if stk.get("is_animated") and stk.get("thumbnail"):
                file_id = stk["thumbnail"].get("file_id")
            elif stk.get("is_video"):
                file_id = stk.get("file_id")

            if file_id:
                raw_bytes = await self._download_tg_file(file_id)
                if raw_bytes:
                    emoji = stk.get("emoji", "🌟")
                    save_tag = text or f"stk_{int(time.time())}"
                    try:
                        meta = await media_service.process_and_enqueue(raw_bytes, settings.PUBLIC_SERVER_URL, save_name=save_tag, set_as_saver=True)
                        await self._api("sendMessage", {
                            "chat_id": chat_id,
                            "text": f"🌟 Наліпку {emoji} «{meta['name']}» виведено на дисплей лампи!{online_note}",
                            "reply_markup": self._media_control_inline_kb(meta["name"]),
                        })
                    except Exception as err:
                        logger.error("Error processing sticker: %s", err)
                        await self._api("sendMessage", {
                            "chat_id": chat_id,
                            "text": f"⚠️ Не вдалося обробити стікер: {err}",
                        })
                    return

        # 2. Прийом фотографій
        if "photo" in msg and msg["photo"]:
            best_photo = msg["photo"][-1]
            raw_bytes = await self._download_tg_file(best_photo["file_id"])
            if raw_bytes:
                save_tag = text or f"pic_{int(time.time())}"
                try:
                    meta = await media_service.process_and_enqueue(raw_bytes, settings.PUBLIC_SERVER_URL, save_name=save_tag)
                    await self._api("sendMessage", {
                        "chat_id": chat_id,
                        "text": f"🖼 Зображення виведено на дисплей лампи!{online_note}",
                        "reply_markup": self._media_control_inline_kb(meta["name"]),
                    })
                except Exception as err:
                    logger.error("Error processing photo: %s", err)
                    await self._api("sendMessage", {
                        "chat_id": chat_id,
                        "text": f"⚠️ Не вдалося обробити фото: {err}",
                    })
                return

        # 3. Прийом голосових повідомлень (Voice)
        if "voice" in msg:
            if is_girl:
                if state_service.admin_id:
                    await self._api("sendVoice", {
                        "chat_id": state_service.admin_id,
                        "voice": msg["voice"].get("file_id"),
                        "caption": "🎙 <b>Голосове повідомлення від власниці</b>",
                        "parse_mode": "HTML",
                    })
                await self._api("sendMessage", {
                    "chat_id": chat_id,
                    "text": "🎙 Голосове повідомлення передано Ярославу в Telegram.",
                    "reply_markup": self._girl_kb(),
                })
                return
            else:
                voice_id = msg["voice"].get("file_id")
                if voice_id:
                    raw_voice = await self._download_tg_file(voice_id)
                    if raw_voice:
                        await audio_service.save_voice_stream(raw_voice, sender=sender, base_url=settings.PUBLIC_SERVER_URL)
                        await self._api("sendMessage", {
                            "chat_id": chat_id,
                            "text": f"🎙 Голосове повідомлення відправлено на динамік лампи.{online_note}",
                            "reply_markup": active_kb,
                        })
                return

        if not text:
            return

        # Навігаційне меню та пульт
        if text.startswith("/start"):
            # Якщо це власниця, яка ще не завершила крок mood, запускаємо онбординг
            if is_girl:
                setup_service.advance_step("pairing", "done")      # лампа чекає саме на це, щоб іти далі
            steps = db_service.get_setup_state()
            if is_girl and steps.get("mood", {}).get("status") == "pending":
                await self._ask_first_light(chat_id)
                return

            guide_res = await self._api("sendMessage", {
                "chat_id": chat_id,
                "text": GUIDE_TEXT,
                "parse_mode": "HTML",
            })
            if guide_res and guide_res.get("ok"):
                mid = guide_res["result"]["message_id"]
                await self._pin_message(chat_id, mid)

            hub_t, hub_k = self._hub_main_view(chat_id, is_admin, is_girl)
            await self._api("sendMessage", {
                "chat_id": chat_id,
                "text": hub_t,
                "parse_mode": "HTML",
                "reply_markup": hub_k,
            })
            return

        if text.startswith("/rotate") or text.startswith("/angle") or text == "🔄 Поворот екрана":
            parts = text.split()
            cur_telemetry = state_service.latest_telemetry
            cur_angle = int(cur_telemetry.get("scr_ang", 0) or 0)
            if len(parts) > 1:
                try:
                    target_angle = int(parts[1])
                    target_angle = (target_angle % 360 + 360) % 360
                    state_service.enqueue_raw({"screen_angle": target_angle})
                    cur_telemetry["scr_ang"] = target_angle
                    await self._api("sendMessage", {
                        "chat_id": chat_id,
                        "text": f"🔄 <b>Екран повернуто на {target_angle}°!</b>\nКут збережено в пам'ять лампи.",
                        "parse_mode": "HTML",
                        "reply_markup": self._rotate_inline_kb(target_angle),
                    })
                    return
                except ValueError:
                    pass

            await self._api("sendMessage", {
                "chat_id": chat_id,
                "text": f"🔄 <b>ОРІЄНТАЦІЯ ТА ПОВОРОТ ЕКРАНА:</b>\n\n"
                        f"Поточний кут повороту: <b>{cur_angle}°</b>\n\n"
                        f"Круглий екран можна повертати на будь-який градус (0..359°) під кут монтажу вашої шкатулки.\n\n"
                        f"Підлаштуйте орієнтацію кнопками нижче або надішліть, наприклад:\n"
                        f"<code>/rotate 25</code>",
                "parse_mode": "HTML",
                "reply_markup": self._rotate_inline_kb(cur_angle),
            })
            return

        if text in ("📌 Інструкція", "/guide", "/help"):
            guide_res = await self._api("sendMessage", {
                "chat_id": chat_id,
                "text": GUIDE_TEXT,
                "parse_mode": "HTML",
                "reply_markup": active_kb,
            })
            if guide_res and guide_res.get("ok"):
                mid = guide_res["result"]["message_id"]
                await self._pin_message(chat_id, mid)
            return

        if text in ("🎛 Головний пульт", "/menu", "/hub", "🎛 Пульт"):
            hub_t, hub_k = self._hub_main_view(chat_id, is_admin, is_girl)
            await self._api("sendMessage", {
                "chat_id": chat_id,
                "text": hub_t,
                "parse_mode": "HTML",
                "reply_markup": hub_k,
            })
            return

        if text.startswith("/toggle_view") or text == "🎭 Перемкнути режим":
            if chat_id not in allowed_admins:
                await self._api("sendMessage", {"chat_id": chat_id, "text": "⛔ Лише для адміністратора."})
                return
            self.admin_preview_girl = not self.admin_preview_girl
            role_text = "Власниця" if self.admin_preview_girl else "Адміністратор"
            active_kb = self._girl_kb() if self.admin_preview_girl else self._admin_kb()
            await self._api("sendMessage", {
                "chat_id": chat_id,
                "text": f"🎭 <b>Режим інтерфейсу перемкнуто на:</b> {role_text}",
                "parse_mode": "HTML",
                "reply_markup": active_kb,
            })
            hub_t, hub_k = self._hub_main_view(chat_id, not self.admin_preview_girl, True)
            await self._api("sendMessage", {
                "chat_id": chat_id,
                "text": hub_t,
                "parse_mode": "HTML",
                "reply_markup": hub_k,
            })
            return

        if text.startswith("/set_spotify"):
            if not is_admin:
                await self._api("sendMessage", {"chat_id": chat_id, "text": "⛔ Команда доступна лише адміністратору."})
                return
            parts = text.split()
            if len(parts) >= 3:
                cid, csec = parts[1].strip(), parts[2].strip()
                spotify_service.save_credentials(cid, csec)
                auth_u = spotify_service.get_authorize_url(settings.PUBLIC_SERVER_URL)
                reply_k = {"inline_keyboard": [[{"text": "🔗 Авторизувати Spotify", "url": auth_u}]]} if auth_u else None
                await self._api("sendMessage", {
                    "chat_id": chat_id,
                    "text": "✅ <b>Ключі Spotify успішно збережено!</b>\nНатисніть кнопку нижче, щоб прив'язати акаунт:",
                    "parse_mode": "HTML",
                    "reply_markup": reply_k,
                })
            else:
                await self._api("sendMessage", {
                    "chat_id": chat_id,
                    "text": "Формат команди:\n<code>/set_spotify &lt;CLIENT_ID&gt; &lt;CLIENT_SECRET&gt;</code>",
                    "parse_mode": "HTML",
                })
            return

        if text.startswith("/set_google"):
            if not is_admin:
                await self._api("sendMessage", {"chat_id": chat_id, "text": "⛔ Команда доступна лише адміністратору."})
                return
            parts = text.split()
            if len(parts) >= 3:
                cid, csec = parts[1].strip(), parts[2].strip()
                google_calendar_service.save_credentials(cid, csec)
                auth_u = google_calendar_service.get_authorize_url(settings.PUBLIC_SERVER_URL)
                reply_k = {"inline_keyboard": [[{"text": "🔗 Авторизувати Google", "url": auth_u}]]} if auth_u else None
                await self._api("sendMessage", {
                    "chat_id": chat_id,
                    "text": "✅ <b>Ключі Google Calendar збережено!</b>\nНатисніть кнопку нижче для авторизації:",
                    "parse_mode": "HTML",
                    "reply_markup": reply_k,
                })
            else:
                await self._api("sendMessage", {
                    "chat_id": chat_id,
                    "text": "Формат команди:\n<code>/set_google &lt;CLIENT_ID&gt; &lt;CLIENT_SECRET&gt;</code>",
                    "parse_mode": "HTML",
                })
            return

        if text.startswith("/set_calendar") or ("calendar.google.com/calendar/ical" in text) or (text.strip().startswith("https://") and ".ics" in text):
            raw_url = text.split(maxsplit=1)[1] if text.startswith("/set_calendar") and len(text.split(maxsplit=1)) > 1 else text
            m = re.search(r'https?://[^\s]+', raw_url)
            if m:
                target_url = m.group(0).strip()
                try:
                    google_calendar_service.save_ical_url(target_url)
                except ValueError as err:
                    await self._api("sendMessage", {
                        "chat_id": chat_id,
                        "text": f"❌ Неприпустиме iCal-посилання: {err}",
                    })
                    return
                events = await google_calendar_service.get_upcoming_events(max_results=15)
                count = len(events)
                await self._api("sendMessage", {
                    "chat_id": chat_id,
                    "text": (
                        f"✅ <b>Google Календар підключено через iCal!</b> 📅\n"
                        f"• Знайдено подій на найближчі 7 днів: <b>{count}</b>\n"
                        f"• Лампа синхронізуватиметься автоматично кожні 15 хв."
                    ),
                    "parse_mode": "HTML",
                    "reply_markup": active_kb,
                })
            else:
                await self._api("sendMessage", {
                    "chat_id": chat_id,
                    "text": "❌ Будь ласка, надішліть посилання на iCal у форматі:\n<code>/set_calendar https://calendar.google.com/calendar/ical/.../basic.ics</code>",
                    "parse_mode": "HTML",
                })
            return

        if text.startswith("/lamp"):
            lamps_text, keyboard = self._lamps_view(chat_id)
            await self._api("sendMessage", {"chat_id": chat_id, "text": lamps_text, "parse_mode": "HTML", "reply_markup": keyboard})
            return

        if text.startswith("/setup"):
            await self._show_setup(chat_id)
            return

        if text.startswith("/reset"):
            buttons = [
                [{"text": "🔄 Скинути лише акаунти (Spotify / Google)", "callback_data": "reset_act:accounts"}],
                [{"text": "📦 Повне заводське скидання (до вручення)", "callback_data": "reset_act:factory"}]
            ]
            await self._api("sendMessage", {
                "chat_id": chat_id,
                "text": (
                    "⚠️ <b>Меню скидання налаштувань MagicBox</b>\n"
                    "━━━━━━━━━━━━━━━━━━\n"
                    "Обери потрібну дію:\n"
                    "1. <b>Лише акаунти</b> — відключить Spotify і Календар, але збереже Wi-Fi та прив'язку.\n"
                    "2. <b>Повне заводське скидання</b> — очистить усі дані та прив'язку, щоб вручити шкатулку як нову."
                ),
                "parse_mode": "HTML",
                "reply_markup": {"inline_keyboard": buttons}
            })
            return

        # 4. Обробка текстових команд
        if text.startswith("/calib"):
            parts = text.split()
            if len(parts) >= 2:
                cmd = {}
                try:
                    cmd["t_off"] = float(parts[1])
                    db_service.set_setting("climate_t_off", str(parts[1]))
                    if len(parts) >= 3:
                        cmd["h_off"] = float(parts[2])
                        db_service.set_setting("climate_h_off", str(parts[2]))
                    if len(parts) >= 4:
                        cmd["p_off"] = float(parts[3])
                        db_service.set_setting("climate_p_off", str(parts[3]))
                    state_service.enqueue_raw(cmd)
                    resp_msg = (
                        "✅ <b>Калібрування клімату застосовано:</b>\n"
                        f"• Температура: {cmd.get('t_off', 0.0):+.1f}°C\n"
                        f"• Вологість: {cmd.get('h_off', 0.0):+.0f}%\n"
                        f"• Барометр: {cmd.get('p_off', 0.0):+.0f} мм"
                    )
                    await self._api("sendMessage", {
                        "chat_id": chat_id,
                        "text": resp_msg,
                        "parse_mode": "HTML",
                    })
                except ValueError:
                    await self._api("sendMessage", {
                        "chat_id": chat_id,
                        "text": "❌ Формат: <code>/calib [t_offset] [h_offset] [p_offset]</code>\nПриклад: <code>/calib -2.5 -15 0</code>",
                        "parse_mode": "HTML",
                    })
            else:
                d = state_service.latest_telemetry
                cur_to = d.get("t_off", 0.0)
                cur_ho = d.get("h_off", 0.0)
                cur_po = d.get("p_off", 0.0)
                info_msg = (
                    "🌡 <b>ПОТОЧНЕ КАЛІБРУВАННЯ ДАТЧИКІВ:</b>\n"
                    f"• Зміщення температури: <b>{cur_to:+.1f}°C</b> (ESP32+LCD компенсація: -2.2°C)\n"
                    f"• Зміщення вологості: <b>{cur_ho:+.0f}%</b>\n"
                    f"• Зміщення барометра: <b>{cur_po:+.0f} мм</b>\n\n"
                    "Щоб змінити, надішліть команду:\n"
                    "<code>/calib [t_offset] [h_offset] [p_offset]</code>\n"
                    "<i>Приклад:</i> <code>/calib -2.5 -15 0</code>"
                )
                await self._api("sendMessage", {
                    "chat_id": chat_id,
                    "text": info_msg,
                    "parse_mode": "HTML",
                })
            return

        if text.startswith("/status") or text.startswith("/climate") or "Клімат" in text:
            await self._api("sendMessage", {
                "chat_id": chat_id,
                "text": self._build_status_text(),
                "parse_mode": "HTML",
                "reply_markup": {
                    "inline_keyboard": [
                        [{"text": "📈 Графік за 24 години", "callback_data": "menu:infographic_get"}],
                    ]
                },
            })
            return

        if text.startswith("/infographic") or text == "menu:infographic_get":
            png_bytes = infographic_service.generate_status_infographic()
            await self._send_photo_bytes(chat_id, png_bytes, caption="📊 Мікроклімат за останні 24 години.")
            return

        if text.startswith("/modes") or text.startswith("/light") or "Освітлення" in text:
            await self._api("sendMessage", {
                "chat_id": chat_id,
                "text": "💡 <b>КЕРУВАННЯ ОСВІТЛЕННЯМ:</b>\nОберіть бажану колірну схему чи свічку:",
                "parse_mode": "HTML",
                "reply_markup": self._modes_inline_kb(),
            })
            return

        if text.startswith(("/timer", "/pomodoro", "/focus")) or text in ("⏱ Таймер", "⏱ Фокус Pomodoro"):
            timer_t, timer_k = self._timer_view()
            await self._api("sendMessage", {"chat_id": chat_id, "text": timer_t, "parse_mode": "HTML", "reply_markup": timer_k})
            return

        if text.startswith("/dnd") or "Режим DND" in text:
            await self._api("sendMessage", {
                "chat_id": chat_id,
                "text": (
                    "🌙 <b>РЕЖИМ «НЕ ТУРБУВАТИ» (DND)</b>\n"
                    "━━━━━━━━━━━━━━━━━━\n"
                    "У цьому режимі звук лампи повністю вимикається (MUTE), а світло переходить у м'який мінімум. "
                    "Усі вхідні повідомлення зберігаються без звукових сигналів."
                ),
                "parse_mode": "HTML",
                "reply_markup": self._dnd_inline_kb(),
            })
            return

        if text.startswith("/calendar") or text.startswith("/schedule") or "Календар" in text or "Розклад" in text:
            cal_t, cal_k = await self._calendar_view(settings.PUBLIC_SERVER_URL, is_viewer=is_admin and self._someone_elses_lamp())
            await self._api("sendMessage", {
                "chat_id": chat_id,
                "text": cal_t,
                "parse_mode": "HTML",
                "reply_markup": cal_k,
            })
            return

        if text.startswith("/spotify") or "Spotify" in text:
            sp_t, sp_k = self._build_spotify_view(settings.PUBLIC_SERVER_URL)
            await self._api("sendMessage", {
                "chat_id": chat_id,
                "text": sp_t,
                "parse_mode": "HTML",
                "reply_markup": sp_k,
            })
            return

        if text.startswith("/volume") or "Гучність" in text or "Звук" in text:
            await self._api("sendMessage", {
                "chat_id": chat_id,
                "text": "🔊 <b>КЕРУВАННЯ ГУЧНІСТЮ ТА ЗВУКОМ</b>\nОберіть рівень або вимкніть звук:",
                "parse_mode": "HTML",
                "reply_markup": self._volume_inline_kb(),
            })
            return

        if text.startswith("/gallery") or "Заставка" in text or "Екран" in text:
            await self._api("sendMessage", {
                "chat_id": chat_id,
                "text": "🖼 <b>ГАЛЕРЕЯ АНІМАЦІЙ ТА ЗАСТАВОК:</b>\nОберіть анімацію для виведення на круглий екран лампи:",
                "parse_mode": "HTML",
                "reply_markup": self._gallery_inline_kb(),
            })
            return

        if text.startswith("/weather") or "Погода" in text:
            res = await weather_ai_service.generate_smart_briefing()
            w = res["weather"]
            w_msg = self._weather_message(w)
            await self._api("sendMessage", {
                "chat_id": chat_id,
                "text": w_msg,
                "parse_mode": "HTML",
                "reply_markup": active_kb,
            })
            return

        if (text.startswith("/health") or "Діагностика" in text) and is_admin:
            rep = maintenance_service.get_health_report()
            box = rep["box"]
            srv = rep["server"]["resources"]
            t_msg = (
                f"🩺 <b>ДІАГНОСТИКА СИСТЕМИ SMARTLAMP</b>\n"
                f"━━━━━━━━━━━━━━━━━━\n"
                f"📡 Лампа: <b>{'🟢 Онлайн' if box['is_online'] else '🔴 Офлайн'}</b> (RSSI: {box['wifi_rssi_dbm']} dBm)\n"
                f"🌡 Кімната: {box['room_temperature']}°C, {box['room_humidity']}%, {box['room_pressure_mm']} мм\n"
                f"🔋 Вільна PSRAM: {box['psram_free_bytes'] // (1024*1024)} MB | Heap: {box['heap_free_bytes'] // 1024} KB\n"
                f"🖥 Сервер RAM: {srv.get('ram_rss_mb', 0):.1f} MB | Диск: {srv.get('storage_used_mb', 0):.1f} MB\n"
                f"🎵 Spotify: {'Підключено ✅' if rep['integrations']['spotify_linked'] else 'Не підключено ❌'}\n"
                f"📅 Google Календар: {'Підключено ✅' if rep['integrations']['google_calendar_linked'] else 'Не підключено ❌'}"
            )
            await self._api("sendMessage", {"chat_id": chat_id, "text": t_msg, "parse_mode": "HTML", "reply_markup": self._admin_kb()})
            return

        if (text.startswith("/backup") or "Бекап" in text) and is_admin:
            await self._api("sendMessage", {"chat_id": chat_id, "text": "⏳ Створюю резервну копію SQLite бази даних..."})
            ok = await maintenance_service.send_weekly_backup_to_admin()
            if not ok:
                await self._api("sendMessage", {"chat_id": chat_id, "text": "❌ Помилка створення бекапу."})
            return

        # 5. Швидке додавання подій календаря з тексту (наприклад: "14:30 Семінар" або "Завтра 10:00 Іспит")
        cal_match = re.match(r"^(?:завтра\s+)?(\d{1,2}:\d{2})\s+(.+)$", text.strip(), re.IGNORECASE)
        if cal_match:
            if is_admin and self._someone_elses_lamp():
                await self._api("sendMessage", {
                    "chat_id": chat_id,
                    "text": "👀 <b>Режим перегляду:</b> Створювати та видаляти події в календарі може лише власниця шкатулки.",
                    "parse_mode": "HTML",
                })
                return

            t_str = cal_match.group(1)
            summary_txt = cal_match.group(2).strip()
            now_dt = routine_service.get_kyiv_now()

            # Перевіряємо чи є слово 'завтра'
            is_tomorrow = "завтра" in text.lower()
            if is_tomorrow:
                summary_txt = re.sub(r"(?i)\bзавтра\b", "", summary_txt).strip()
                target_dt = now_dt + datetime.timedelta(days=1)
            else:
                target_dt = now_dt

            try:
                h, m = map(int, t_str.split(":"))
                if not (0 <= h <= 23 and 0 <= m <= 59):
                    raise ValueError("out of range")
            except ValueError:
                await self._api("sendMessage", {
                    "chat_id": chat_id,
                    "text": "❌ Некоректний формат часу. Вкажіть час від <code>00:00</code> до <code>23:59</code>, наприклад: <code>14:30 Зустріч</code>.",
                    "parse_mode": "HTML",
                })
                return
            event_dt = datetime.datetime(target_dt.year, target_dt.month, target_dt.day, h, m, tzinfo=now_dt.tzinfo)

            await google_calendar_service.create_event(
                summary=summary_txt,
                start_dt=event_dt,
                source="tg_bot",
            )
            from app.core.events import realtime_hub
            realtime_hub.emit_calendar_to_box(await google_calendar_service.get_next_event())
            cal_t, cal_k = await self._calendar_view(settings.PUBLIC_SERVER_URL, is_viewer=False)
            await self._api("sendMessage", {
                "chat_id": chat_id,
                "text": f"✅ <b>Подію додано до розкладу:</b>\n• <b>{t_str} ({event_dt.strftime('%d.%m')})</b> — {summary_txt}\n\nПодія автоматично синхронізована з екраном лампи!",
                "parse_mode": "HTML",
                "reply_markup": cal_k,
            })
            return

        # 6. Звичайні текстові повідомлення
        if is_girl:
            state_service.enqueue_raw({"sender": "Власниця", "msg": text[:110]})
            if state_service.admin_id and db_service.get_viewer_alerts_enabled():
                await self._api("sendMessage", {
                    "chat_id": state_service.admin_id,
                    "text": f"💬 <b>Повідомлення від власниці:</b>\n«{text}»",
                    "parse_mode": "HTML",
                    "reply_markup": self._admin_kb(),
                })
            await self._api("sendMessage", {
                "chat_id": chat_id,
                "text": f"📩 Повідомлення вже на екрані лампи.{online_note}",
                "reply_markup": self._girl_kb(),
            })
        else:
            state_service.enqueue_raw({"sender": sender[:28], "msg": text[:110]})
            if lamp_service.person_chat():
                await self._api("sendMessage", {
                    "chat_id": lamp_service.person_chat(),
                    "text": f"💬 <b>Повідомлення від {sender}:</b>\n«{text}»",
                    "parse_mode": "HTML",
                    "reply_markup": self._girl_kb(),
                })
            await self._api("sendMessage", {
                "chat_id": chat_id,
                "text": f"📩 Повідомлення виведено на екран лампи.{online_note}",
                "reply_markup": self._admin_kb(),
            })

    async def polling_loop(self) -> None:
        if not settings.SERVER_MANAGES_BOT or len(settings.TG_BOT_TOKEN) < 15:
            logger.warning(
                "⚠️ Telegram bot polling disabled (SERVER_MANAGES_BOT=%s, token_len=%d)",
                settings.SERVER_MANAGES_BOT,
                len(settings.TG_BOT_TOKEN),
            )
            return

        logger.info("🤖 Telegram bot polling active")

        try:
            if not self.webhook_cleared:
                await self._api("deleteWebhook", {"drop_pending_updates": False})
                self.webhook_cleared = True

                me = await self._api("getMe", {})
                self.username = ((me or {}).get("result") or {}).get("username")
                if self.username:
                    db_service.set_setting("bot_username", self.username)

                # Гарантоване встановлення кнопки 📱 Studio для меню
                try:
                    base_url = state_service.resolve_public_url(settings.PUBLIC_SERVER_URL)
                    app_url = f"{base_url.rstrip('/')}/?v={settings.VERSION}"
                    await self._api("setChatMenuButton", {
                        "menu_button": {"type": "web_app", "text": "📱 Studio", "web_app": {"url": app_url}}
                    })
                    for cid in set().union(*self._get_auth_sets()):
                        await self._api("setChatMenuButton", {
                            "chat_id": cid,
                            "menu_button": {"type": "web_app", "text": "📱 Studio", "web_app": {"url": app_url}}
                        })
                except Exception as _e:
                    logger.warning("Auto setChatMenuButton error: %s", _e)

            while True:
                offset = -1 if not self.synced else (self.last_update_id + 1)
                timeout_val = 0 if not self.synced else 25
                data = await self._api(
                    "getUpdates",
                    {"offset": offset, "limit": 8, "timeout": timeout_val},
                    timeout=32.0,
                )
                if data and data.get("ok"):
                    results = data.get("result", [])
                    if not self.synced:
                        if results:
                            self.last_update_id = results[-1]["update_id"]
                        self.synced = True
                        continue

                    for upd in results:
                        self.last_update_id = upd["update_id"]
                        try:
                            if "callback_query" in upd:
                                await self._for_chat(self._handle_callback, upd["callback_query"])
                            elif "message" in upd:
                                await self._for_chat(self._handle_message, upd["message"])
                        except Exception as upd_err:
                            logger.error("Error handling Telegram update %s: %s", upd.get("update_id"), upd_err)
                else:
                    await asyncio.sleep(3.0)
        except asyncio.CancelledError:
            return


bot_service = TelegramBotService()
