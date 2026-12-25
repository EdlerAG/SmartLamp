"""Кілька ламп на одному сервері: ніхто не бачить чужих команд, показників та історії."""
import os
import sqlite3
import tempfile
import time

import orjson
import pytest
from fastapi.testclient import TestClient

from app.core.config import settings
from app.core.lamp import MAIN_LAMP, for_lamp
from app.services.database_service import DatabaseService, db_service
from app.services.lamp_service import MAX_LAMPS, lamp_service
from app.services.routine_service import routine_service
from app.services.state_service import state_service
from main import app

CHIP_A, CHIP_B = "a1b2c3d4e5f6", "0011223344aa"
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
        db_service.set_setting("quiet_hours_start", "22:15")           # спільне для дому
    assert [p["t"] for p in db_service.get_climate_series() if p["ts"] == now] == [20.0]
    assert db_service.get_setting("active_saver_name", "") == "cat"
    assert db_service.get_setting("quiet_hours_start") == "22:15"
    db_service.set_setting("active_saver_name", "")


def test_alarm_rings_on_every_lamp_but_one_touch_stops_it(client):
    join_two(client)
    now = routine_service.get_kyiv_now()
    routine_service.set_alarm_config(True, now.strftime("%H:%M"), list(range(7)))
    try:
        key = routine_service.check_alarm_state()["key"]
        routine_service.confirm_alarm_delivered(key)
        assert not routine_service.check_alarm_state()["active"]
        with for_lamp(CHIP_B):
            assert routine_service.check_alarm_state()["phase"] == "alarm_ring"
            db_service.set_setting("alarm_last_fired", "")
        routine_service.dismiss_alarm()
        with for_lamp(CHIP_B):
            assert not routine_service.check_alarm_state()["active"]
    finally:
        routine_service.set_alarm_config(False, "07:30", [0])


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
        with for_lamp(CHIP_B):
            assert db.list_upcoming_calendar_events() == [] and db.get_next_calendar_event() is None
        db.close()


def test_bot_talks_to_the_lamp_chosen_in_that_chat(client):
    """Кожен чат керує своєю лампою; якщо її прибрали, бот вертається до першої."""
    import asyncio
    from unittest.mock import patch

    from app.services.bot_service import TelegramBotService, bot_service

    join_two(client)
    db_service.clear_pending_commands()
    owner = "424242"
    state_service.save_auth_ids(girl_id=owner)

    async def silent(*_args, **_kwargs):
        return {"ok": True, "result": {"message_id": 1}}

    async def press(data):
        message = {"chat": {"id": int(owner)}, "message_id": 7}
        await bot_service._for_chat(bot_service._handle_callback, {"id": "1", "data": data, "message": message})

    def waiting(lamp_id):
        with for_lamp(lamp_id):
            return [c.get("set_mode") for c in state_service.command_queue if "set_mode" in c]

    with patch.object(TelegramBotService, "_api", silent):
        asyncio.run(press(f"lamp:{CHIP_B}"))
        asyncio.run(press("setup_mood:ocean"))
        assert (waiting(MAIN_LAMP), waiting(CHIP_B)) == ([], [7])
        lamp_service.forget(CHIP_B)
        state_service.forget_lamp(CHIP_B)
        asyncio.run(press("setup_mood:sakura"))
        assert waiting(MAIN_LAMP) == [5]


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
    monkeypatch.setattr(type(service), "client_id", property(lambda _: "id"))
    monkeypatch.setattr(type(service), "client_secret", property(lambda _: "secret"))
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
