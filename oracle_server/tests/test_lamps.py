"""Кілька ламп на одному сервері: ніхто не бачить чужих команд, показників та історії."""
import io
import os
import sqlite3
import tempfile
import time

import orjson
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app.api.endpoints_control import router as studio_router
from app.core.config import settings
from app.core.lamp import DEMO_LAMP, MAIN_LAMP, for_lamp
from app.core.security import _DEMO_ROUTES
from app.services.database_service import DatabaseService, db_service
from app.services.google_calendar_service import google_calendar_service
from app.services.lamp_service import ADMIN, MAX_LAMPS, lamp_service
from app.services.push_service import push_service
from app.services.routine_service import routine_service
from app.services.setup_service import setup_service
from app.services.state_service import state_service
from main import app

CHIP_A, CHIP_B = "a1b2c3d4e5f6", "0011223344aa"
HER = "424242"
TELEMETRY = {"m": 0, "t": 21.5, "h": 45, "p": 748.0, "scr": 0}


def device(key, chip=""):
    return {"X-Device-Key": key, **({"X-Lamp-Id": chip} if chip else {})}


@pytest.fixture()
def client():
    for lamp_id in lamp_service.ids():
        lamp_service.forget(lamp_id)
        state_service.forget_lamp(lamp_id)
    lamp_service._new_keys.clear()
    lamp_service._save({"id": MAIN_LAMP, "name": "Лампа", "chip": "", "key_hash": "", "created_at": 1.0})
    db_service.clear_pending_commands()
    return TestClient(app)


@pytest.fixture()
def admin():
    db_service.create_session("lamps-admin", role="admin", duration_sec=600)
    yield {"mb_session": "lamps-admin"}
    db_service.delete_session("lamps-admin")


def sync(client, headers, **extra):
    r = client.post("/api/v5/box/sync", json={**TELEMETRY, **extra}, headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


def join_two(client):
    """Дві лампи знайомляться із загальним ключем і отримують кожна свій."""
    first = sync(client, device(settings.API_KEY, CHIP_A))["lamp_key"]
    second = sync(client, device(settings.API_KEY, CHIP_B))["lamp_key"]
    return first, second


def test_old_firmware_without_chip_id_stays_the_main_lamp(client):
    resp = sync(client, device(settings.API_KEY))
    assert "lamp_key" not in resp
    assert lamp_service.ids() == [MAIN_LAMP]
    assert state_service.latest_telemetry["t"] == 21.5


def test_second_lamp_joins_by_itself_and_gets_its_own_key(client):
    first, second = join_two(client)
    assert lamp_service.ids() == [MAIN_LAMP, CHIP_B]
    assert len({first, second, settings.API_KEY}) == 3
    # Доки лампа не перейшла на свій ключ, повторюємо той самий, а після цього більше не шлемо
    assert sync(client, device(settings.API_KEY, CHIP_B))["lamp_key"] == second
    assert "lamp_key" not in sync(client, device(second, CHIP_B), t=25.0)
    with for_lamp(CHIP_B):
        assert state_service.latest_telemetry["t"] == 25.0
    assert state_service.latest_telemetry["t"] == 21.5
    # У базі лише хеш
    assert second not in str(db_service.list_lamps())


def test_factory_reset_lamp_is_recognised_by_chip(client):
    _, second = join_two(client)
    sync(client, device(second))
    again = sync(client, device(settings.API_KEY, CHIP_B))["lamp_key"]
    assert again != second
    assert lamp_service.ids() == [MAIN_LAMP, CHIP_B]
    assert client.post("/api/v5/box/sync", json=TELEMETRY, headers=device(second)).status_code == 401


def test_number_of_lamps_is_limited(client):
    for i in range(MAX_LAMPS + 3):
        client.post("/api/v5/box/sync", json=TELEMETRY, headers=device(settings.API_KEY, f"{i:012x}"))
    assert len(lamp_service.ids()) == MAX_LAMPS


def test_command_reaches_only_the_chosen_lamp(client, admin):
    first, second = join_two(client)
    r = client.post("/api/v5/command", json={"set_mode": 6}, cookies=admin, headers={"X-Lamp": CHIP_B})
    assert r.status_code == 200
    assert "set_mode" not in sync(client, device(first))
    assert sync(client, device(second))["set_mode"] == 6
    # Невідома лампа не губить команду: вона йде першій
    client.post("/api/v5/command", json={"set_mode": 3}, cookies=admin, headers={"X-Lamp": "nope"})
    assert sync(client, device(first))["set_mode"] == 3


def test_queue_of_each_lamp_survives_restart(client):
    join_two(client)
    state_service.enqueue_raw({"set_mode": 1})
    with for_lamp(CHIP_B):
        state_service.enqueue_raw({"set_mode": 2})
        state_service.forget_lamp(MAIN_LAMP)
        state_service.forget_lamp(CHIP_B)
        assert [c["set_mode"] for c in state_service.command_queue] == [2]
    assert [c["set_mode"] for c in state_service.command_queue] == [1]


def test_websocket_of_second_lamp_does_not_replace_the_first(client):
    first, second = join_two(client)
    with client.websocket_connect("/ws/box", headers=device(first)) as a:
        assert orjson.loads(a.receive_text())["type"] == "hello"
        with client.websocket_connect("/ws/box", headers=device(second)) as b:
            assert orjson.loads(b.receive_text())["type"] == "hello"
            b.send_text(orjson.dumps({**TELEMETRY, "t": 30.0}).decode())
            assert "ts" in orjson.loads(b.receive_text())
            a.send_text(orjson.dumps({**TELEMETRY, "t": 10.0}).decode())
            assert "ts" in orjson.loads(a.receive_text())
    assert state_service.latest_telemetry["t"] == 10.0
    with for_lamp(CHIP_B):
        assert state_service.latest_telemetry["t"] == 30.0


def test_studio_tab_hears_only_its_lamp(client, admin):
    first, second = join_two(client)
    with client.websocket_connect(f"/ws/dashboard?lamp={CHIP_B}", cookies=admin) as tab:
        init = orjson.loads(tab.receive_text())["state"]
        assert init["lamp"] == CHIP_B and len(init["lamps"]) == 2
        sync(client, device(first), t=11.0)
        sync(client, device(second), t=33.0)
        for _ in range(8):
            msg = orjson.loads(tab.receive_text())
            if msg["type"] == "telemetry":
                assert msg["telemetry"]["t"] == 33.0
                break
        else:
            pytest.fail("no telemetry")


def test_history_and_own_settings_are_separate(client):
    join_two(client)
    now = int(time.time())
    row = {"ts": now, "hum": 40, "pres": 745.0, "light": 1}
    db_service.add_climate_batch([{**row, "temp": 20.0}])
    db_service.set_setting("active_saver_name", "cat")
    with for_lamp(CHIP_B):
        db_service.add_climate_batch([{**row, "temp": 28.0}])
        assert [p["t"] for p in db_service.get_climate_series()][-1] == 28.0
        assert db_service.get_setting("active_saver_name", "") == ""
        db_service.set_setting("quiet_hours_start", "22:15")
    assert [p["t"] for p in db_service.get_climate_series() if p["ts"] == now] == [20.0]
    assert db_service.get_setting("active_saver_name", "") == "cat"
    assert db_service.get_setting("quiet_hours_start", "23:00") != "22:15"
    db_service.set_setting("active_saver_name", "")


def test_night_mode_is_switched_for_one_lamp_only(client, admin):
    first, second = join_two(client)
    r = client.post("/api/v5/command", json={"night_dim": True}, headers={"X-Lamp": CHIP_B}, cookies=admin)
    assert r.status_code == 200, r.text
    assert "night_dim" not in sync(client, device(first, CHIP_A))
    assert sync(client, device(second, CHIP_B), n_dim=False)["night_dim"] is True
    sync(client, device(second, CHIP_B), n_dim=True)
    with for_lamp(CHIP_B):
        assert state_service.latest_telemetry["n_dim"] is True
    assert state_service.latest_telemetry["n_dim"] is False


def test_alarm_of_one_lamp_does_not_wake_the_other(client):
    join_two(client)
    now = routine_service.get_kyiv_now()
    with for_lamp(CHIP_B):
        routine_service.set_alarm_config(True, now.strftime("%H:%M"), list(range(7)))
        assert routine_service.check_alarm_state()["phase"] == "alarm_ring"
    assert not routine_service.get_alarm_config()["enabled"]
    routine_service.dismiss_alarm()
    with for_lamp(CHIP_B):
        assert routine_service.check_alarm_state()["phase"] == "alarm_ring"
        routine_service.dismiss_alarm()
        assert not routine_service.check_alarm_state()["active"]


def test_rename_and_forget(client, admin):
    _, second = join_two(client)
    assert client.post(f"/api/v5/lamps/{CHIP_B}/name", json={"name": "  Спальня "}, cookies=admin).json()["name"] == "Спальня"
    names = {lamp["id"]: lamp["name"] for lamp in client.get("/api/v5/lamps", cookies=admin).json()["lamps"]}
    assert names == {MAIN_LAMP: "Лампа", CHIP_B: "Спальня"}
    assert client.delete(f"/api/v5/lamps/{MAIN_LAMP}", cookies=admin).status_code == 400
    assert client.delete(f"/api/v5/lamps/{CHIP_B}", cookies=admin).status_code == 200
    assert client.post("/api/v5/box/sync", json=TELEMETRY, headers=device(second)).status_code == 401


def test_lamp_key_gives_no_admin_rights(client):
    first, _ = join_two(client)
    assert client.get("/api/v5/lamps", headers={"Authorization": f"Bearer {first}"}).status_code == 401
    assert client.delete(f"/api/v5/lamps/{CHIP_B}", headers=device(first)).status_code in (401, 403)


def test_database_of_single_lamp_is_migrated_without_losses():
    folder = tempfile.mkdtemp()
    path = os.path.join(folder, "old.db")
    old = sqlite3.connect(path)
    old.executescript("""
        CREATE TABLE climate_history (ts INTEGER PRIMARY KEY, temp FLOAT NOT NULL, hum FLOAT NOT NULL, pres FLOAT NOT NULL, light INTEGER DEFAULT 0);
        CREATE INDEX idx_climate_ts ON climate_history(ts);
        CREATE TABLE box_health_history (ts INTEGER PRIMARY KEY, rssi INTEGER NOT NULL, heap INTEGER NOT NULL, psram INTEGER NOT NULL, uptime INTEGER NOT NULL, reset_reason INTEGER DEFAULT 0);
        CREATE TABLE telemetry_rollups (date_str VARCHAR(10) PRIMARY KEY, temp_min FLOAT, temp_max FLOAT, temp_avg FLOAT, hum_avg FLOAT, pres_avg FLOAT, outage_count INTEGER DEFAULT 0, outage_sec FLOAT DEFAULT 0, pomo_sessions INTEGER DEFAULT 0, reboots_count INTEGER DEFAULT 0, created_at FLOAT NOT NULL);
        CREATE TABLE power_outages (id INTEGER PRIMARY KEY AUTOINCREMENT, disconnected_at FLOAT NOT NULL, restored_at FLOAT NOT NULL, duration_sec FLOAT NOT NULL);
        CREATE TABLE pending_commands (id INTEGER PRIMARY KEY AUTOINCREMENT, cmd_json TEXT NOT NULL, created_at FLOAT NOT NULL);
        CREATE TABLE calendar_events (id VARCHAR(64) PRIMARY KEY, summary TEXT NOT NULL, start_ts FLOAT NOT NULL, end_ts FLOAT DEFAULT 0, time_str VARCHAR(16) NOT NULL, date_str VARCHAR(16) NOT NULL, source VARCHAR(16) DEFAULT 'manual', created_at FLOAT NOT NULL);
    """)
    now = int(time.time())
    old.executemany("INSERT INTO climate_history VALUES (?, 21, 40, 745, 3)", [(now - i * 300,) for i in range(200)])
    old.execute("INSERT INTO box_health_history VALUES (?, -50, 1, 2, 3, 0)", (now,))
    old.execute("INSERT INTO telemetry_rollups (date_str, temp_avg, created_at) VALUES ('2026-01-01', 20, 1)")
    old.execute("INSERT INTO power_outages (disconnected_at, restored_at, duration_sec) VALUES (1, 2, 1)")
    old.execute("INSERT INTO pending_commands (cmd_json, created_at) VALUES ('{\"set_mode\": 4}', 1)")
    old.execute("CREATE TABLE setup_steps (step_id VARCHAR(32) PRIMARY KEY, status VARCHAR(16) NOT NULL, completed_at FLOAT, updated_at FLOAT NOT NULL)")
    old.execute("INSERT INTO setup_steps VALUES ('mood', 'done', 1, 1)")
    old.execute("CREATE TABLE lamps (id VARCHAR(16) PRIMARY KEY, name VARCHAR(32) NOT NULL, chip VARCHAR(12) DEFAULT '', key_hash VARCHAR(64) DEFAULT '', created_at FLOAT NOT NULL)")
    old.execute("INSERT INTO lamps VALUES ('main', 'Кухня', 'a1b2c3d4e5f6', 'hash', 1)")
    old.execute("INSERT INTO calendar_events VALUES ('ev_old', 'Стара справа', ?, 0, '12:00', '', 'manual', 1)", (now + 3600,))
    old.commit()
    old.close()
    for _ in range(2):                              # другий запуск не має нічого переробляти
        db = DatabaseService(path)
        assert len(db.get_climate_series(hours=24)) == 200
        assert db.get_box_health_series()[0]["ws_rec"] == 0
        assert db.get_daily_rollups()[0]["temp_avg"] == 20
        assert len(db.get_recent_outages()) == 1
        assert db.load_pending_commands() == [{"set_mode": 4}]
        assert [e["summary"] for e in db.list_upcoming_calendar_events()] == ["Стара справа"]
        assert db.get_setup_state()["mood"]["status"] == "done"
        assert db.list_lamps() == [{"id": "main", "name": "Кухня", "chip": "a1b2c3d4e5f6", "key_hash": "hash", "created_at": 1, "person": ""}]
        with for_lamp(CHIP_B):
            assert db.get_setup_state()["mood"]["status"] == "pending"
            assert db.list_upcoming_calendar_events() == [] and db.get_next_calendar_event() is None
        db.close()


def test_bot_talks_to_the_lamp_chosen_in_that_chat(client):
    """Адмін перемикається між лампами, а людина говорить лише зі своєю, хоч би що надіслала."""
    import asyncio
    from unittest.mock import patch

    from app.services.bot_service import TelegramBotService, bot_service

    join_two(client)
    db_service.clear_pending_commands()
    lamp_service.give(MAIN_LAMP, ADMIN)
    lamp_service.give(CHIP_B, HER)
    sent = []

    async def record(_self, method, payload, **_kwargs):
        sent.append((method, payload))
        return {"ok": True, "result": {"message_id": 1}}

    def press(chat, data):
        message = {"chat": {"id": int(chat)}, "message_id": 7}
        asyncio.run(bot_service._for_chat(bot_service._handle_callback, {"id": "1", "data": data, "message": message}))

    def waiting(lamp_id):
        with for_lamp(lamp_id):
            return [c.get("set_mode") for c in state_service.command_queue if "set_mode" in c]

    with patch.object(TelegramBotService, "_api", record):
        press(HER, f"lamp:{MAIN_LAMP}")                         # чужу лампу не вибрати
        press(HER, "setup_mood:ocean")
        assert (waiting(MAIN_LAMP), waiting(CHIP_B)) == ([], [7])
        shown = [b for method, p in sent if method == "editMessageText" for row in p["reply_markup"]["inline_keyboard"] for b in row]
        assert f"lamp:{CHIP_B}" in str(shown) and f"lamp:{MAIN_LAMP}" not in str(shown)

        press(settings.TG_ADMIN_ID, "setup_mood:sakura")        # у адміна спершу своя
        assert waiting(MAIN_LAMP) == [5]
        press(settings.TG_ADMIN_ID, f"lamp:{CHIP_B}")
        press(settings.TG_ADMIN_ID, "setup_mood:nordic")
        assert (waiting(MAIN_LAMP), waiting(CHIP_B)) == ([5], [6])

        # Лампу забрали: бот більше нічого не робить, а на слова пояснює, що далі
        lamp_service.give(CHIP_B, "")
        press(HER, "setup_mood:cozy")
        assert (waiting(MAIN_LAMP), waiting(CHIP_B)) == ([5], [6])


def test_secrets_saved_before_encryption_get_encrypted():
    path = os.path.join(tempfile.mkdtemp(), "old.db")
    DatabaseService(path).close()
    old = sqlite3.connect(path)
    old.execute("INSERT INTO kv_settings VALUES ('spotify_refresh_token', '\"plain-token-123\"')")
    old.execute("INSERT INTO kv_settings VALUES (?, '\"plain-token-456\"')", (f"{CHIP_B}/spotify_refresh_token",))
    old.execute("INSERT INTO kv_settings VALUES ('google_client_secret', '\"\"')")
    old.execute("INSERT INTO kv_settings VALUES ('alarm_time', '\"07:15\"')")
    old.commit()
    old.close()
    for _ in range(2):
        db = DatabaseService(path)
        assert db.get_setting("spotify_refresh_token") == "plain-token-123"
        with for_lamp(CHIP_B):
            assert db.get_setting("spotify_refresh_token") == "plain-token-456"
        assert db.get_setting("google_client_secret") == "" and db.get_setting("alarm_time") == "07:15"
        db.close()
        with open(path, "rb") as f:
            assert b"plain-token" not in f.read()


class _Google:
    """Google з двома людьми: код входу стає ключем, а ключ показує події саме цієї людини."""

    class _Answer:
        text = ""

        def __init__(self, body, status=200):
            self.status_code, self._body = status, body

        def json(self):
            return self._body

    async def post(self, _url, data, **_):
        who = data.get("code") or data["refresh_token"]
        return self._Answer({"access_token": who, "refresh_token": who, "expires_in": 3600})

    async def get(self, _url, headers, **_):
        who = headers["Authorization"].split()[1]
        start = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() + 7200))
        return self._Answer({"items": [{"id": f"id-{who}", "summary": f"Справа {who}", "start": {"dateTime": start}}]})


def test_each_lamp_has_its_own_calendar_and_admin_sees_both(client, admin, monkeypatch):
    import urllib.parse
    from types import SimpleNamespace

    from app.services import google_calendar_service as module
    from app.services.database_service import _ENC_PREFIX

    service = module.google_calendar_service
    monkeypatch.setattr(module, "http_pool", SimpleNamespace(get=lambda: _Google()))
    monkeypatch.setattr(module.GoogleCalendarService, "client_id", property(lambda _: "id"))
    monkeypatch.setattr(module.GoogleCalendarService, "client_secret", property(lambda _: "secret"))
    first, second = join_two(client)

    def state_for(lamp_id):
        url = client.get("/api/v5/calendar/login", cookies=admin, headers={"X-Lamp": lamp_id}).json()["auth_url"]
        return urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)["state"][0]

    def seen_by_admin(lamp_id):
        d = client.get("/api/v5/calendar/events", cookies=admin, headers={"X-Lamp": lamp_id}).json()
        return d["is_linked"], [e["summary"] for e in d["events"]]

    try:
        # Подарована лампа підключає свій календар: перша про нього не знає
        gift = state_for(CHIP_B)
        assert client.get("/api/v5/google/callback", params={"code": "mine", "state": gift.rsplit(".", 1)[0]}).status_code == 400
        assert client.get("/api/v5/google/callback", params={"code": "mine", "state": gift.replace(CHIP_B, "main")}).status_code == 400
        assert client.get("/api/v5/google/callback", params={"code": "gift", "state": gift}).status_code == 200
        assert seen_by_admin(CHIP_B) == (True, ["Справа gift"])
        assert seen_by_admin(MAIN_LAMP) == (False, [])
        assert client.get("/api/v5/google/callback", params={"code": "mine", "state": state_for(MAIN_LAMP)}).status_code == 200

        # Кожна лампа отримує лише свою подію, а адмін у Студії бачить обидві
        assert sync(client, device(first, CHIP_A))["cal_event"]["summary"] == "Справа mine"
        assert sync(client, device(second, CHIP_B))["cal_event"]["summary"] == "Справа gift"
        assert seen_by_admin(MAIN_LAMP) == (True, ["Справа mine"])
        assert seen_by_admin(CHIP_B) == (True, ["Справа gift"])

        # Ключ доступу другої лампи в базі зашифровано так само, як першої
        for key in ("google_calendar_tokens", f"{CHIP_B}/google_calendar_tokens"):
            raw = db_service._get_conn().execute("SELECT value FROM kv_settings WHERE key = ?", (key,)).fetchone()["value"]
            assert raw.startswith(_ENC_PREFIX) and "gift" not in raw and "mine" not in raw

        # Події, додані в Студії, теж не змішуються
        with for_lamp(CHIP_B):
            db_service.save_calendar_event("ev_test_gift", "Лише для подарунка", time.time() + 3600)
        assert "Лише для подарунка" in seen_by_admin(CHIP_B)[1] and "Лише для подарунка" not in seen_by_admin(MAIN_LAMP)[1]

        # Відключили один календар: другий працює. Прибрали лампу: від її календаря нічого не лишилось
        assert client.post("/api/v5/calendar/disconnect", cookies=admin).status_code == 200
        assert seen_by_admin(MAIN_LAMP) == (False, []) and seen_by_admin(CHIP_B)[0]
        assert client.delete(f"/api/v5/lamps/{CHIP_B}", cookies=admin).status_code == 200
        left = db_service._get_conn().execute("SELECT COUNT(*) FROM kv_settings WHERE key LIKE ?", (f"{CHIP_B}/%",)).fetchone()[0]
        left += db_service._get_conn().execute("SELECT COUNT(*) FROM calendar_events WHERE lamp = ?", (CHIP_B,)).fetchone()[0]
        assert left == 0 and CHIP_B not in service._lamps
    finally:
        for lamp_id in (MAIN_LAMP, CHIP_B):
            with for_lamp(lamp_id):
                service.disconnect()


class _Spotify:
    """Spotify з двома людьми: ключ відкриває музику саме цієї людини."""

    def __init__(self):
        self.asked = []
        self.strangers = set()          # кого не додали в User Management

    async def post(self, url, data=None, headers=None, **_):
        if url.endswith("/api/token"):
            who = data.get("code") or data["refresh_token"]
            return _Google._Answer({"access_token": who, "refresh_token": who, "expires_in": 3600})
        self.asked.append((url.rsplit("/", 1)[-1], headers["Authorization"].split()[1]))
        return _Google._Answer({}, 204)

    async def get(self, url, headers=None, **_):
        answer = _Google._Answer({"queue": []})
        if headers and url.split("?")[0].endswith("/me/player"):
            who = headers["Authorization"].split()[1]
            if who in self.strangers:
                answer = _Google._Answer({}, 403)
                answer.text = "Check settings on https://developer.spotify.com/dashboard, the user may not be registered."
                answer.content, answer.headers = b"x", {}
                return answer
            answer = _Google._Answer({"is_playing": True, "progress_ms": 1000, "item": {
                "id": f"track-{who}", "name": f"Пісня {who}", "artists": [{"name": who}], "duration_ms": 200000,
                "album": {"images": [{"url": f"https://i.scdn.co/{who}"}]},
            }})
        elif "i.scdn.co" in url:
            buf = io.BytesIO()
            Image.new("RGB", (300, 300), (200, 30, 30) if url.endswith("mine") else (30, 30, 200)).save(buf, "PNG")
            answer = _Google._Answer({})
            answer.content, answer.headers = buf.getvalue(), {}
        answer.__dict__.setdefault("content", b"{}")
        answer.__dict__.setdefault("headers", {})
        return answer


@pytest.fixture()
def her():
    """Вхід людини, якій подарували другу лампу."""
    db_service.create_session("lamps-her", role="owner", duration_sec=600, person=HER)
    yield {"mb_session": "lamps-her"}
    db_service.delete_session("lamps-her")


def test_each_lamp_plays_the_spotify_of_its_person(client, admin, her, monkeypatch):
    import urllib.parse
    from types import SimpleNamespace

    from app.services import spotify_service as module
    from app.services.database_service import _ENC_PREFIX

    service, spotify = module.spotify_service, _Spotify()
    monkeypatch.setattr(module, "http_pool", SimpleNamespace(get=lambda: spotify))
    monkeypatch.setattr(module.SpotifyService, "client_id", property(lambda _: "id"))
    monkeypatch.setattr(module.SpotifyService, "client_secret", property(lambda _: "secret"))
    first, second = join_two(client)
    lamp_service.give(MAIN_LAMP, ADMIN)
    lamp_service.give(CHIP_B, HER)

    def connect(cookies, code, **headers):
        url = client.get("/api/v5/spotify/login", cookies=cookies, headers=headers).json()["auth_url"]
        state = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)["state"][0]
        return state, client.get("/api/v5/spotify/callback", params={"code": code, "state": state}).status_code

    def playing(cookies, **headers):
        d = client.get("/api/v5/spotify/state", cookies=cookies, headers=headers).json()["spotify"]
        return d["linked"], d["title"]

    try:
        assert connect(admin, "mine")[1] == 200
        assert playing(her) == (False, "")
        # Spotify впустив, але акаунту немає у списку додатка: кажемо це одразу, а не показуємо «підключено» й тишу
        spotify.strangers = {"hers"}
        assert connect(her, "hers")[1] == 400 and playing(her) == (False, "") and playing(admin)[0]
        spotify.strangers = set()
        # Навіть якщо вона назве чужу лампу, підключить Spotify до своєї
        state, status = connect(her, "hers", **{"X-Lamp": MAIN_LAMP})
        assert status == 200 and state.endswith(CHIP_B)
        assert client.get("/api/v5/spotify/callback", params={"code": "x", "state": state.replace(CHIP_B, MAIN_LAMP)}).status_code == 400

        assert playing(her) == playing(her, **{"X-Lamp": MAIN_LAMP}) == (True, "Пісня hers")
        assert playing(admin) == (True, "Пісня mine") and playing(admin, **{"X-Lamp": CHIP_B}) == (True, "Пісня hers")

        # Кожна лампа отримує свою пісню й свою обкладинку, а чужої не дістане
        a, b = sync(client, device(first, CHIP_A)), sync(client, device(second, CHIP_B))
        assert (a["spotify"]["track_id"], b["spotify"]["track_id"]) == ("track-mine", "track-hers")
        art = {key: client.get("/api/v5/spotify/art.bin", params={"t": f"track-{who}"}, headers=device(key)) for key, who in ((first, "mine"), (second, "hers"))}
        assert [r.status_code for r in art.values()] == [200, 200] and art[first].content != art[second].content
        assert client.get("/api/v5/spotify/art.bin", params={"t": "track-mine"}, headers=device(second)).status_code == 404
        assert client.get("/api/v5/spotify/vinyl.rgb565", headers=device(first)).content != client.get("/api/v5/spotify/vinyl.rgb565", headers=device(second)).content

        # Кнопка на лампі керує музикою своєї людини
        spotify.asked.clear()
        sync(client, device(second, CHIP_B), sp_act=1)
        for _ in range(50):
            if spotify.asked:
                break
            time.sleep(0.02)
        assert spotify.asked == [("next", "hers")]

        for key in ("spotify_refresh_token", f"{CHIP_B}/spotify_refresh_token"):
            raw = db_service._get_conn().execute("SELECT value FROM kv_settings WHERE key = ?", (key,)).fetchone()["value"]
            assert raw.startswith(_ENC_PREFIX) and "hers" not in raw and "mine" not in raw

        # Відключила своє: у першої лампи музика лишилась. Прибрали лампу: від її Spotify нічого не лишилось
        with for_lamp(CHIP_B):
            files = service.vinyl_path(), service._persisted_vinyl_path()
        assert all(os.path.isfile(f) for f in files)
        assert client.delete(f"/api/v5/lamps/{CHIP_B}", cookies=admin).status_code == 200
        assert not any(os.path.exists(f) for f in files) and playing(admin) == (True, "Пісня mine")
        assert db_service._get_conn().execute("SELECT COUNT(*) FROM kv_settings WHERE key LIKE ?", (f"{CHIP_B}/%",)).fetchone()[0] == 0
        assert client.get("/api/v5/spotify/state", cookies=her).status_code == 403
    finally:
        for lamp_id in (MAIN_LAMP, CHIP_B):
            with for_lamp(lamp_id):
                service.disconnect()


def test_person_sees_only_their_lamp(client, admin, her):
    first, second = join_two(client)
    sync(client, device(first), t=11.0)
    sync(client, device(second), t=33.0)
    lamp_service.give(MAIN_LAMP, ADMIN)

    # Лампу ще не віддали: студія пояснює, що робити
    r = client.get("/api/v5/state", cookies=her)
    assert r.status_code == 403 and "ще не вибрано" in r.json()["detail"]

    lamp_service.give(CHIP_B, HER)
    for headers in ({}, {"X-Lamp": MAIN_LAMP}, {"X-Lamp": CHIP_B}):
        state = client.get("/api/v5/state", cookies=her, headers=headers).json()
        assert state["lamp"] == CHIP_B and [lamp["id"] for lamp in state["lamps"]] == [CHIP_B]
        assert state["telemetry"]["t"] == 33.0
    mine = client.get("/api/v5/lamps", cookies=her).json()
    assert [lamp["id"] for lamp in mine["lamps"]] == [CHIP_B] and "people" not in mine and "person" not in mine["lamps"][0]

    # Команда з чужим номером лампи йде на свою, назвати чужу або роздавати лампи не можна
    client.post("/api/v5/command", json={"set_mode": 6}, cookies=her, headers={"X-Lamp": MAIN_LAMP})
    assert "set_mode" not in sync(client, device(first)) and sync(client, device(second))["set_mode"] == 6
    assert client.post(f"/api/v5/lamps/{MAIN_LAMP}/name", json={"name": "Моя"}, cookies=her).status_code == 400
    assert client.post(f"/api/v5/lamps/{CHIP_B}/name", json={"name": "Моя"}, cookies=her).status_code == 200
    for path in (f"/api/v5/lamps/{MAIN_LAMP}/person", f"/api/v5/lamps/{MAIN_LAMP}/unlink", "/api/v5/spotify/credentials"):
        assert client.post(path, json={"person": HER}, cookies=her).status_code == 403

    # Сокет студії теж показує лише свою
    with client.websocket_connect(f"/ws/dashboard?lamp={MAIN_LAMP}", headers={"Cookie": "mb_session=lamps-her"}) as tab:
        hello = orjson.loads(tab.receive_text())["state"]
        assert hello["lamp"] == CHIP_B and len(hello["lamps"]) == 1

    # Адмін бачить обидві й знає, чия яка
    seen = client.get("/api/v5/lamps", cookies=admin).json()
    assert {lamp["id"]: lamp["person"] for lamp in seen["lamps"]} == {MAIN_LAMP: ADMIN, CHIP_B: HER}
    assert HER in [p["id"] for p in seen["people"]]


def test_admin_chooses_whose_lamp_it_is(client, admin, her):
    from starlette.websockets import WebSocketDisconnect

    join_two(client)
    assert client.post(f"/api/v5/lamps/{CHIP_B}/person", json={"person": HER}, cookies=admin).json() == {"ok": True, "linked": []}
    with client.websocket_connect("/ws/dashboard", headers={"Cookie": "mb_session=lamps-her"}) as tab:
        assert orjson.loads(tab.receive_text())["type"] == "init"
        # Забрали лампу: відкрита вкладка закривається одразу, а не після перезавантаження
        assert client.post(f"/api/v5/lamps/{CHIP_B}/person", json={"person": ADMIN}, cookies=admin).status_code == 200
        with pytest.raises(WebSocketDisconnect):
            while True:
                tab.receive_text()
    assert client.get("/api/v5/state", cookies=her).status_code == 403
    assert client.post(f"/api/v5/lamps/{CHIP_B}/person", json={"person": "хтось"}, cookies=admin).status_code == 400
    assert client.post("/api/v5/lamps/nope/person", json={"person": HER}, cookies=admin).status_code == 400


def test_code_on_the_screen_gives_that_very_lamp(client):
    """Людина навела камеру на свою лампу: саме вона й стає її, а помилково приписана раніше зникає."""
    first, second = join_two(client)
    lamp_service.give(MAIN_LAMP, HER)
    sync(client, device(first), claim="CODE-FIRST")
    sync(client, device(second), claim="CODE-SECOND")
    assert lamp_service.claim("CODE-SECOND", HER) == CHIP_B
    assert (lamp_service.person(MAIN_LAMP), lamp_service.lamps_of(HER)) == ("", [CHIP_B])
    assert lamp_service.claim("CODE-SECOND", "999888") is None            # чужий код уже не діє
    lamp_service.give(MAIN_LAMP, "777888")
    assert lamp_service.claim("CODE-FIRST", "999888") is None             # лампу вже віддали іншій людині
    lamp_service.give(MAIN_LAMP, "999888")
    assert lamp_service.claim("CODE-FIRST", "999888") == MAIN_LAMP
    lamp_service.give(MAIN_LAMP, "777888")                                # адмін передав лампу далі: той самий код пускає нову людину
    assert lamp_service.claim("CODE-FIRST", "777888") == MAIN_LAMP
    assert lamp_service.claim("CODE-FIRST", settings.TG_ADMIN_ID, is_admin=True) == MAIN_LAMP
    assert lamp_service.person(MAIN_LAMP) == ADMIN
    # Кожна лампа сама знає, чи відкрили її код
    with for_lamp(CHIP_B):
        assert setup_service.summary()["telegram"]
        db_service.purge_sandbox_test_data()
        assert not setup_service.summary()["telegram"]
    assert db_service.claimed_by() == {settings.TG_ADMIN_ID}


def test_password_for_the_gift_opens_only_the_given_lamp(client):
    """OWNER_PASSWORD не каже, хто саме увійшов: він відкриває лампу, яку подарували, і тільки якщо вона одна."""
    assert lamp_service.lamps_of("") == [MAIN_LAMP]
    join_two(client)
    assert lamp_service.lamps_of("") == []
    lamp_service.give(MAIN_LAMP, ADMIN)
    assert lamp_service.lamps_of("") == []
    lamp_service.give(CHIP_B, HER)
    assert lamp_service.lamps_of("") == [CHIP_B]
    lamp_service.give(MAIN_LAMP, "777888")
    assert lamp_service.lamps_of("") == []


def test_gallery_and_push_belong_to_the_lamp(client, admin, her):
    join_two(client)
    lamp_service.give(MAIN_LAMP, ADMIN)
    lamp_service.give(CHIP_B, HER)

    def upload(cookies, color):
        buf = io.BytesIO()
        Image.new("RGB", (64, 64), color).save(buf, "PNG")
        r = client.post("/api/v5/media/upload?save_name=photo", files={"file": ("p.png", buf.getvalue(), "image/png")}, cookies=cookies)
        assert r.status_code == 200, r.text
        return r.json()["name"]

    def gallery(cookies, **headers):
        return [m["name"] for m in client.get("/api/v5/state", cookies=cookies, headers=headers).json()["custom_media"]]

    mine, hers = upload(admin, (255, 0, 0)), upload(her, (0, 0, 255))
    try:
        assert mine == "photo" and hers != mine                  # однакова назва чужого фото не переписує
        assert gallery(admin) == [mine] and gallery(her) == gallery(admin, **{"X-Lamp": CHIP_B}) == [hers]
        for path in (f"/api/v5/media/thumb/{mine}", f"/api/v5/media/preview/{mine}", f"/api/v5/media/{mine}.mbx"):
            assert client.get(path, cookies=her).status_code == 404, path
            assert client.get(path, cookies=admin).status_code == 200, path
        client.delete(f"/api/v5/media/{mine}", cookies=her)
        assert gallery(admin) == [mine]

        for who, name in ((admin, "a"), (her, "h")):
            client.post("/api/v5/push/subscribe", json={"endpoint": f"https://push.test/{name}"}, cookies=who)
        hears = {}
        for lamp_id in (MAIN_LAMP, CHIP_B):
            with for_lamp(lamp_id):
                hears[lamp_id] = {s["endpoint"][-1] for s in db_service.get_push_subscriptions(push_service.wants_to_know)}
        assert hears == {MAIN_LAMP: {"a"}, CHIP_B: {"a", "h"}}
    finally:
        client.delete(f"/api/v5/media/{mine}", cookies=admin)
        client.delete(f"/api/v5/media/{hers}", cookies=her)
        for name in "ah":
            db_service.delete_push_subscription(f"https://push.test/{name}")


def test_person_chosen_before_the_split_keeps_the_first_lamp(client):
    lamp_service.give(MAIN_LAMP, "")
    db_service.set_setting("girl_id", HER)
    db_service.set_setting("owner_chat_id", "111222")
    lamp_service.reload()
    assert lamp_service.person(MAIN_LAMP) == HER and lamp_service.guests() == {HER}
    lamp_service.give(MAIN_LAMP, "")
    lamp_service.reload()                                        # вибір адміна старі записи більше не перебивають
    assert lamp_service.person(MAIN_LAMP) == ""


@pytest.fixture()
def demo(client):
    """Вхід за DEMO_PASSWORD, як у того, хто перевіряє додаток."""
    object.__setattr__(settings, "DEMO_PASSWORD", "demo-pass-for-tests")
    r = client.post("/api/v5/auth/login", json={"password": "demo-pass-for-tests"})
    assert r.status_code == 200, r.text
    client.cookies.clear()
    yield {"mb_session": r.json()["token"]}
    object.__setattr__(settings, "DEMO_PASSWORD", "")
    lamp_service.reload()
    for service in (state_service, google_calendar_service):
        service.forget_lamp(DEMO_LAMP)


def test_demo_password_opens_only_the_demo_lamp(client, demo):
    join_two(client)
    lamp_service.give(CHIP_B, HER)
    for lamp_id in (MAIN_LAMP, CHIP_B):
        with for_lamp(lamp_id):
            db_service.set_setting("spotify_refresh_token", "real")
            db_service.set_setting("google_calendar_tokens", {"refresh_token": "real"})
    for asked in ({}, {"X-Lamp": MAIN_LAMP}, {"X-Lamp": CHIP_B}):
        state = client.get("/api/v5/state", cookies=demo, headers=asked).json()
        assert state["lamp"] == DEMO_LAMP and state["is_online"] and state["user_role"] == "owner"
        assert [lamp["id"] for lamp in state["lamps"]] == [DEMO_LAMP]
        assert state["telemetry"]["fw"] == "demo" and not state["spotify"].get("linked") and not state["google_calendar_linked"]
    assert [lamp["id"] for lamp in client.get("/api/v5/lamps", cookies=demo).json()["lamps"]] == [DEMO_LAMP]
    ticket = client.post("/api/v5/auth/ws-ticket", cookies=demo).json()["ticket"]
    with client.websocket_connect(f"/ws/dashboard?ticket={ticket}&lamp={CHIP_B}") as ws:
        assert ws.receive_json()["state"]["lamp"] == DEMO_LAMP


def test_demo_lamp_runs_calendar_and_light_and_nothing_else(client, demo):
    r = client.post("/api/v5/calendar/events", json={"summary": "Review", "time_str": "23:59"}, cookies=demo)
    assert r.status_code == 200, r.text
    events = client.get("/api/v5/calendar/events", cookies=demo).json()["events"]
    assert [e["summary"] for e in events] == ["Review"]
    assert client.delete(f"/api/v5/calendar/events/{events[0]['id']}", cookies=demo).json()["ok"]
    assert client.get("/api/v5/calendar/login", cookies=demo).status_code == 200

    waiting = len(state_service.command_queue)
    client.post("/api/v5/command", json={"set_mode": 5, "msg": "hi"}, cookies=demo)
    assert client.get("/api/v5/state?fast=true", cookies=demo).json()["telemetry"]["m"] == 5
    with for_lamp(DEMO_LAMP):
        assert not state_service.command_queue
        assert lamp_service.person_chat("1") == ""
        assert lamp_service.label("Готово") == "Демо: Готово"
    assert len(state_service.command_queue) == waiting

    allowed = set()
    for route in studio_router.routes:
        for method in getattr(route, "methods", None) or ():
            path = route.path.replace("{lamp_id}", MAIN_LAMP)
            if path.startswith("/api/") and "/box/" not in path and "auth/" not in path and "callback" not in path and method != "HEAD":
                r = client.request(method, path.replace("{", "").replace("}", ""), cookies=demo, json={})
                if r.status_code != 403:
                    allowed.add(f"{method} {route.path}")
    assert "GET /api/v5/state" in allowed and allowed <= _DEMO_ROUTES, allowed - _DEMO_ROUTES


def test_admin_and_people_do_not_notice_the_demo_lamp(client, admin, demo):
    client.get("/api/v5/state", cookies=demo)
    assert lamp_service.ids() == [MAIN_LAMP]
    state = client.get("/api/v5/state", cookies=admin).json()
    assert state["lamp"] == MAIN_LAMP and [lamp["id"] for lamp in state["lamps"]] == [MAIN_LAMP]
    assert lamp_service.label("Готово") == "Готово"


def test_demo_login_ends_with_its_password(client, demo):
    client.post("/api/v5/calendar/events", json={"summary": "Review", "time_str": "23:59"}, cookies=demo)
    with for_lamp(DEMO_LAMP):
        db_service.set_setting("google_calendar_tokens", {"refresh_token": "x"})
    object.__setattr__(settings, "DEMO_PASSWORD", "")
    assert client.get("/api/v5/state", cookies=demo).status_code == 403
    assert client.post("/api/v5/auth/login", json={"password": ""}).status_code == 401
    lamp_service.reload()
    with for_lamp(DEMO_LAMP):
        assert not db_service.get_setting("google_calendar_tokens", {})
        google_calendar_service.forget_lamp(DEMO_LAMP)
        assert not google_calendar_service.is_linked()
