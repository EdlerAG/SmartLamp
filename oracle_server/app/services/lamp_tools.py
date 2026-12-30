# Файл: oracle_server/app/services/lamp_tools.py
"""
Що Claude може робити з лампами. Те саме, що й кнопки студії, але без небезпечного:
перезапуску, прошивки, ключів, відв'язування, гучності. Режиму «Не турбувати» теж немає: вимикаючись, він вмикає звук.
Подій календаря й назв пісень Claude не отримує: правила Google і Spotify не дозволяють передавати їх ШІ.
"""
import asyncio
import datetime
import time
from typing import Any, Awaitable, Callable, Dict, List, Optional, Tuple

from app.core.config import settings
from app.core.lamp import DEMO_LAMP, for_lamp
from app.services.database_service import db_service
from app.services.lamp_service import ADMIN, lamp_service
from app.services.media_service import media_service
from app.services.note_service import KYIV, moment_of, note_service, when_text
from app.services.routine_service import routine_service
from app.services.spotify_service import spotify_service
from app.services.state_service import state_service

DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
DAYS_UA = ("пн", "вт", "ср", "чт", "пт", "сб", "нд")
SCREENS = ("clock", "gif", "music")
SCREENS_UA = ("годинник", "гіфка", "музика", "таймер")
MUSIC_UA = {"play": "Музика грає", "pause": "Музика на паузі", "next": "Увімкнув наступну пісню", "previous": "Увімкнув попередню пісню"}
KEEP_OFFLINE_SEC = 86400.0

Answer = Tuple[str, Optional[Dict[str, Any]]]


class ToolError(Exception):
    """Пояснення, яке побачить Claude."""


def _pick(wanted: str) -> str:
    """Лампа за назвою. Без назви береться лампа адміна."""
    lamps = {lamp_id: lamp_service.name(lamp_id) for lamp_id in lamp_service.ids() if lamp_id != DEMO_LAMP}
    if not wanted.strip():
        return lamp_service.home(ADMIN)
    needle = wanted.strip().casefold()
    same = [i for i, name in lamps.items() if name.casefold() == needle] or [i for i, name in lamps.items() if needle in name.casefold()]
    if len(same) == 1:
        return same[0]
    raise ToolError(f"Не зрозуміло, яка лампа. Є такі: {', '.join(lamps.values())}")


async def _landed() -> bool:
    """Чи забрала лампа команду. Зазвичай це частки секунди."""
    for _ in range(15):
        if not state_service.command_queue:
            return True
        await asyncio.sleep(0.2)
    return False


async def _send(done: str, **command: Any) -> str:
    online = state_service.is_online()
    state_service.enqueue_raw(command)
    if not online:
        return f"{done}, щойно лампа з'явиться на зв'язку. Чекатиме добу"
    return done if await _landed() else f"{done}, але лампа ще не підтвердила, що отримала команду"


def _ago(seconds: Optional[float]) -> str:
    if seconds is None:
        return "ще не виходила на зв'язок після запуску сервера"
    minutes = round(seconds / 60)
    if minutes < 60:
        return f"остання вістка {max(1, minutes)} хв тому"
    return f"остання вістка {round(minutes / 60)} год тому" if minutes < 2880 else f"остання вістка {round(minutes / 1440)} дн. тому"


def _alarm_line(alarm: Dict[str, Any]) -> str:
    return f"{alarm['time']}, {', '.join(DAYS_UA[d] for d in alarm['days']) or 'жодного дня'}" if alarm["enabled"] else "вимкнено"


def _one_status() -> Answer:
    t, online = state_service.latest_telemetry, state_service.is_online()
    timer, alarm, quiet = routine_service.get_timer(), routine_service.get_alarm_config(), routine_service.get_quiet_hours()
    data: Dict[str, Any] = {
        "name": lamp_service.name(), "online": online, "last_seen_sec": state_service.seconds_since_seen(),
        "alarm": {"enabled": alarm["enabled"], "time": alarm["time"], "days": [DAYS[d] for d in alarm["days"]]},
        "quiet_hours": quiet, "music_playing": bool(spotify_service.get_cached_state().get("playing")),
        "gifs": [m["title"] or m["name"] for m in db_service.list_custom_media()],
        "waiting_commands": len(state_service.command_queue),
        "reminders": [{"id": n["id"], "when": when_text(n["at"]), "text": n["text"]} for n in note_service.list()],
    }
    link = "на зв'язку" if online else f"не на зв'язку, {_ago(data['last_seen_sec'])}"
    lines = [f"{data['name']}: {link}"]
    if online and t:
        screen = int(t.get("scr", 0))
        data.update(temperature_c=t.get("t"), humidity_percent=t.get("h"), pressure_mmhg=t.get("p"), brightness_percent=t.get("b_pct"),
                    screen=(*SCREENS, "timer")[screen] if 0 <= screen < 4 else None, muted=bool(t.get("muted")), firmware=t.get("fw", ""), timer=timer)
        lines += [f"У кімнаті {t.get('t')}°C, вологість {t.get('h')}%, тиск {t.get('p')} мм рт. ст.",
                  f"Екран: {SCREENS_UA[screen] if 0 <= screen < 4 else 'невідомо'}, яскравість {t.get('b_pct')}%",
                  "Звук вимкнено" if t.get("muted") else "Звук увімкнено"]
        if timer["active"]:
            lines.append(f"Таймер: лишилось {max(1, round(timer['remaining_sec'] / 60))} хв" + (" (на паузі)" if timer["paused"] else ""))
    lines += [f"Будильник: {_alarm_line(alarm)}", f"Тихі години: {quiet['start']}–{quiet['end']}" if quiet["enabled"] else "Тихі години: вимкнено"]
    lines += [f"Нагадування {n['id']}: {n['when']}, «{n['text']}»" for n in data["reminders"]]
    if data["gifs"]:
        lines.append(f"Гіфки: {', '.join(data['gifs'])}")
    return "\n".join(lines), data


async def lamp_status(args: Dict[str, Any]) -> Answer:
    wanted = [_pick(args["lamp"])] if args.get("lamp") else [i for i in lamp_service.ids() if i != DEMO_LAMP]
    found: List[Answer] = []
    for lamp_id in wanted:
        with for_lamp(lamp_id):
            found.append(_one_status())
    return "\n\n".join(text for text, _ in found), {"lamps": [data for _, data in found]}


async def send_message(args: Dict[str, Any]) -> Answer:
    quiet = routine_service.is_quiet_hours_now()
    text = " ".join(args["text"].split())
    done = await _send("Повідомлення покажеться" if not state_service.is_online() else "Повідомлення на екрані",
                       sender=args.get("from") or "Claude", msg=text, ttl_sec=KEEP_OFFLINE_SEC, **({"silent": True} if quiet else {}))
    return done, None


async def remind(args: Dict[str, Any]) -> Answer:
    if ("time" in args) == ("in_minutes" in args):
        raise ToolError("Вкажи або time, або in_minutes")
    if "date" in args and "time" not in args:
        raise ToolError("До дати вкажи ще time")
    text = " ".join(args["text"].split())
    try:
        at = time.time() + args["in_minutes"] * 60 if "in_minutes" in args else moment_of(args["time"], args.get("date", ""))
        note_id = note_service.add(at, text, args.get("from") or "Нагадування")
    except ValueError as err:
        raise ToolError(str(err)) from None
    return f"Нагадаю {when_text(at)}: «{text}»", {"id": note_id, "at": datetime.datetime.fromtimestamp(at, KYIV).isoformat()}


async def cancel_reminder(args: Dict[str, Any]) -> Answer:
    if not note_service.remove(args["id"]):
        raise ToolError("Такого нагадування немає. Номери є у lamp_status")
    return "Нагадування скасовано", None


async def set_timer(args: Dict[str, Any]) -> Answer:
    if not state_service.is_online():
        raise ToolError(f"Лампа не на зв'язку, {_ago(state_service.seconds_since_seen())}. Таймер не змінено")
    minutes = args["minutes"]
    routine_service.start_timer(minutes) if minutes else routine_service.stop_timer()
    done = f"Таймер на {minutes} хв запущено" if minutes else "Таймер зупинено"
    return done if await _landed() else f"{done}, але лампа ще не підтвердила, що отримала команду", None


async def set_screen(args: Dict[str, Any]) -> Answer:
    command, parts = {}, []
    if "screen" in args:
        command["set_screen"] = SCREENS.index(args["screen"])
        parts.append(f"екран «{SCREENS_UA[command['set_screen']]}»")
    if "brightness" in args:
        command["brt_pct"] = args["brightness"]
        parts.append(f"яскравість {args['brightness']}%")
    if not command:
        raise ToolError("Вкажи screen або brightness")
    return await _send("Буде " + " і ".join(parts) if not state_service.is_online() else "Готово: " + ", ".join(parts), **command), None


async def show_gif(args: Dict[str, Any]) -> Answer:
    needle, gifs = args["name"].strip().casefold(), db_service.list_custom_media()
    found = next((m for m in gifs if needle in (m["name"].casefold(), (m["title"] or "").casefold())), None)
    if not found:
        raise ToolError(f"Такої гіфки немає. Є: {', '.join(m['title'] or m['name'] for m in gifs) or 'жодної, їх додають у студії'}")
    online = state_service.is_online()
    media_service.trigger_saved_media(found["name"], settings.PUBLIC_SERVER_URL, media_timer_min=args.get("minutes"))
    name = found["title"] or found["name"]
    if not online:
        return f"Гіфка «{name}» покажеться, щойно лампа з'явиться на зв'язку. Чекатиме добу", None
    return f"Гіфка «{name}» на екрані" if await _landed() else f"Гіфку «{name}» надіслано, але лампа ще не підтвердила", None


async def stop_gif(args: Dict[str, Any]) -> Answer:
    if not state_service.is_online():
        raise ToolError("Лампа не на зв'язку, на екрані нічого не показується")
    return await _send("Гіфку прибрано", stop_media=True), None


async def music(args: Dict[str, Any]) -> Answer:
    if not spotify_service.is_linked():
        raise ToolError("До цієї лампи не підключено Spotify")
    if not await spotify_service.player_action(args["action"]):
        raise ToolError(spotify_service.last_action_error or "Spotify не відповів")
    return MUSIC_UA[args["action"]], None


async def set_alarm(args: Dict[str, Any]) -> Answer:
    now = routine_service.get_alarm_config()
    if args["enabled"] and "time" not in args and not now["enabled"]:
        raise ToolError("Вкажи час, на який поставити будильник")
    days = [DAYS.index(d) for d in args["days"]] if args.get("days") else now["days"]
    routine_service.set_alarm_config(args["enabled"], args.get("time", now["time"]), days)
    alarm = routine_service.get_alarm_config()
    text = f"Будильник: {_alarm_line(alarm)}"
    if alarm["enabled"] and state_service.latest_telemetry.get("muted"):
        text += ". Звук лампи зараз вимкнено, тож вона не задзвонить, лише покаже «Доброго ранку» на екрані"
    return text, {"enabled": alarm["enabled"], "time": alarm["time"], "days": [DAYS[d] for d in alarm["days"]]}


async def set_quiet_hours(args: Dict[str, Any]) -> Answer:
    now = routine_service.get_quiet_hours()
    routine_service.set_quiet_hours(args["enabled"], args.get("start", now["start"]), args.get("end", now["end"]))
    quiet = routine_service.get_quiet_hours()
    return f"Тихі години: {quiet['start']}–{quiet['end']}" if quiet["enabled"] else "Тихі години вимкнено", quiet


_TIME = {"type": "string", "pattern": "^([01][0-9]|2[0-3]):[0-5][0-9]$"}
_LAMP = {"type": "string", "maxLength": 32, "description": "Назва лампи. Без неї береться лампа власника. Чужу лампу називай, лише коли про неї просять"}


def _tool(run: Callable[[Dict[str, Any]], Awaitable[Answer]], title: str, text: str, props: Optional[Dict[str, Any]] = None,
          required: Tuple[str, ...] = (), read: bool = False, repeat: bool = True, outside: bool = False) -> Dict[str, Any]:
    schema: Dict[str, Any] = {"type": "object", "properties": {**(props or {}), "lamp": _LAMP}, "additionalProperties": False}
    if required:
        schema["required"] = list(required)
    return {"run": run, "card": {
        "name": run.__name__, "title": title, "description": text, "inputSchema": schema,
        "annotations": {"title": title, "readOnlyHint": read, "destructiveHint": False, "idempotentHint": repeat, "openWorldHint": outside},
    }}


TOOLS: Dict[str, Dict[str, Any]] = {t["card"]["name"]: t for t in (
    _tool(lamp_status, "Стан лампи", "Чи лампа на зв'язку, температура, вологість і тиск у кімнаті, що на екрані, таймер, будильник, тихі години, нагадування, список гіфок. "
          "Без назви показує всі лампи.", read=True),
    _tool(send_message, "Повідомлення на екран", "Показує текст на екрані лампи. Якщо лампа вимкнена, повідомлення чекає на неї добу. У тихі години приходить без звуку.",
          {"text": {"type": "string", "minLength": 1, "maxLength": 300, "description": "Текст повідомлення"},
           "from": {"type": "string", "minLength": 1, "maxLength": 28, "description": "Від кого, буде підписом над текстом. Типово «Claude»"}}, ("text",), repeat=False),
    _tool(remind, "Нагадати", "Показує текст на лампі у вказаний час. Дає або time, або in_minutes. Без дати береться найближчий такий час. "
          "Якщо лампа тоді не на зв'язку, нагадування прийде власнику в Telegram.",
          {"text": {"type": "string", "minLength": 1, "maxLength": 300, "description": "Про що нагадати"},
           "time": {**_TIME, "description": "Час за Києвом, HH:MM"},
           "date": {"type": "string", "pattern": "^20[0-9]{2}-[01][0-9]-[0-3][0-9]$", "description": "День, YYYY-MM-DD. Лише разом із time"},
           "in_minutes": {"type": "integer", "minimum": 1, "maximum": 10080, "description": "Через скільки хвилин"}}, ("text",), repeat=False),
    _tool(cancel_reminder, "Скасувати нагадування", "Скасовує нагадування за номером із lamp_status.",
          {"id": {"type": "integer", "minimum": 1, "maximum": 2**53, "description": "Номер нагадування"}}, ("id",)),
    _tool(set_timer, "Таймер", "Запускає таймер на лампі або зупиняє його. Новий таймер замінює попередній.",
          {"minutes": {"type": "integer", "minimum": 0, "maximum": routine_service.TIMER_MAX_MIN, "description": "Скільки хвилин. 0 зупиняє таймер"}}, ("minutes",), repeat=False),
    _tool(set_screen, "Екран і яскравість", "Перемикає екран лампи або змінює його яскравість.",
          {"screen": {"type": "string", "enum": list(SCREENS), "description": "clock: годинник і клімат, gif: гіфка, music: музика"},
           "brightness": {"type": "integer", "minimum": 1, "maximum": 100, "description": "Яскравість у відсотках"}}),
    _tool(show_gif, "Показати гіфку", "Показує на лампі гіфку, збережену в студії. Назви є у lamp_status.",
          {"name": {"type": "string", "minLength": 1, "maxLength": 80, "description": "Назва гіфки"},
           "minutes": {"type": "integer", "minimum": 0, "maximum": 1440, "description": "Скільки хвилин показувати. 0: доки не приберуть"}}, ("name",)),
    _tool(stop_gif, "Прибрати гіфку", "Прибирає гіфку з екрана й повертає попередній екран."),
    _tool(music, "Керування музикою", "Керує музикою у Spotify, підключеному до лампи. Викликай, лише коли людина прямо просить.",
          {"action": {"type": "string", "enum": list(MUSIC_UA), "description": "Що зробити"}}, ("action",), repeat=False, outside=True),
    _tool(set_alarm, "Будильник", "Вмикає, переставляє або вимикає будильник лампи. Не вказані час і дні лишаються, як були.",
          {"enabled": {"type": "boolean", "description": "Увімкнути чи вимкнути"}, "time": {**_TIME, "description": "Час за Києвом, HH:MM"},
           "days": {"type": "array", "minItems": 1, "maxItems": 7, "items": {"type": "string", "enum": list(DAYS)}, "description": "Дні тижня"}}, ("enabled",)),
    _tool(set_quiet_hours, "Тихі години", "Години, коли лампа мовчить. Не вказаний час лишається, як був.",
          {"enabled": {"type": "boolean", "description": "Увімкнути чи вимкнути"}, "start": {**_TIME, "description": "Початок за Києвом, HH:MM"},
           "end": {**_TIME, "description": "Кінець за Києвом, HH:MM"}}, ("enabled",)),
)}


async def call(name: str, args: Dict[str, Any]) -> Answer:
    """Виконує інструмент для вибраної лампи й записує це в журнал, без тексту повідомлень."""
    tool = TOOLS[name]
    if tool["run"] is lamp_status:
        return await lamp_status(args)
    with for_lamp(_pick(args.get("lamp", ""))):
        started = time.monotonic()
        text, data = await tool["run"](args)
        db_service.log_event("claude", "mcp", name, {"ms": round((time.monotonic() - started) * 1000)})
        return lamp_service.label(text), data
