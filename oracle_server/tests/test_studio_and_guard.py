"""Обкладинка на весь екран, вигляд музики на лампі та перевірка захисту у студії."""
import dataclasses
import io
import time
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app.core.config import settings
from app.core.events import realtime_hub
from app.services.database_service import db_service
from app.services.spotify_service import spotify_service
from app.services.state_service import state_service
from main import app

LAMP = {"X-Device-Key": settings.API_KEY}
TELEMETRY = {"t": 21.5, "h": 45, "p": 748.0, "m": 0, "scr": 0}


@pytest.fixture()
def client():
    state_service.clear_queue()
    return TestClient(app)


def session(role):
    db_service.create_session(f"guard-{role}", role=role, duration_sec=600)
    return {"Cookie": f"mb_session=guard-{role}"}


def picture(colour):
    out = io.BytesIO()
    Image.new("RGB", (64, 64), colour).save(out, "PNG")
    return out.getvalue()


def test_cover_fills_the_round_screen_in_the_lamps_colour_format():
    raw = spotify_service._create_cover_bytes(picture((255, 0, 0)))
    assert len(raw) == 240 * 240 * 2
    middle = (120 * 240 + 120) * 2
    assert raw[middle] >> 3 == 31 and raw[middle + 1] & 31 == 0      # RGB565, старший байт перший: чистий червоний


def test_cover_is_only_for_the_lamp(client):
    assert client.get("/api/v5/spotify/cover.rgb565?t=x").status_code in (401, 403)


def test_music_view_is_remembered_and_repeated_to_the_lamp(client):
    try:
        assert client.post("/api/v5/command", json={"sp_view": 1}, headers=LAMP).status_code == 200
        assert client.post("/api/v5/box/sync", json=TELEMETRY, headers=LAMP).json()["sp_view"] == 1
        assert client.get("/api/v5/state", headers=session("owner")).json()["spotify_view"] == 1
        # Лампа перезапустилася й нічого не пам'ятає: сервер нагадає
        assert client.post("/api/v5/box/sync", json=TELEMETRY, headers=LAMP).json()["sp_view"] == 1
    finally:
        db_service.set_setting("spotify_view", 0)
    assert client.post("/api/v5/command", json={"sp_view": 7}, headers=LAMP).status_code == 422


def test_guard_names_weak_spots_only_to_the_admin(client, monkeypatch):
    assert client.get("/api/v5/admin/security", headers=session("owner")).status_code == 403
    monkeypatch.setattr("app.api.endpoints_control.weak_secrets", lambda: (False, True))
    client.post("/api/v5/box/sync", json={**TELEMETRY, "sig": 0}, headers=LAMP)
    checks = client.get("/api/v5/admin/security", headers=session("admin")).json()["checks"]
    bad = {c["text"] for c in checks if not c["ok"]}
    assert {"Пароль студії простий", "Лампа прийме будь-яку прошивку", "Студія відкрита без HTTPS"} <= bad
    assert all(c["hint"] for c in checks if not c["ok"])

    monkeypatch.setattr("app.api.endpoints_control.weak_secrets", lambda: (False, False))
    client.post("/api/v5/box/sync", json={**TELEMETRY, "sig": 1}, headers=LAMP)
    good = {c["text"] for c in client.get("/api/v5/admin/security", headers=session("admin")).json()["checks"] if c["ok"]}
    assert {"Пароль студії надійний", "Лампа приймає лише підписану прошивку"} <= good


def test_guard_never_shows_the_secrets_themselves(client):
    text = client.get("/api/v5/admin/security", headers=session("admin")).text
    assert settings.API_KEY not in text and settings.DASHBOARD_PASSWORD not in text


def test_guard_knows_whether_the_lamp_line_is_encrypted(client):
    with client.websocket_connect("/ws/box", headers=LAMP) as ws:
        ws.receive_text()
        assert realtime_hub.link.secure is False
    with client.websocket_connect("/ws/box", headers={**LAMP, "X-Forwarded-Proto": "https"}) as ws:
        ws.receive_text()
        assert realtime_hub.link.secure is True


def test_setup_card_hides_when_asked(client):
    owner = session("owner")
    db_service.update_setup_step("portal_tour", "pending")
    assert client.get("/api/v5/state", headers=owner).json()["setup"]["hidden"] is False
    client.post("/api/v5/setup/step/portal_tour", json={"status": "done"}, headers=owner)
    assert client.get("/api/v5/state", headers=owner).json()["setup"]["hidden"] is True


def test_password_may_be_ukrainian(client, monkeypatch):
    """compare_digest не приймає кирилиці: раніше такий пароль давав помилку сервера замість відповіді."""
    login = "/api/v5/auth/login"
    monkeypatch.setattr("app.api.endpoints_control.settings", dataclasses.replace(settings, DASHBOARD_PASSWORD="тепле світло"))
    assert client.post(login, json={"password": "не той"}).status_code == 401
    assert client.post(login, json={"password": "тепле світло"}).status_code == 200
    client.cookies.clear()
    assert client.get("/api/v5/state", headers={"X-Device-Key": "ключ".encode()}).status_code == 401


def test_frame_rate_command_and_restart_journal(client):
    """Частоту кадрів музики можна змінити командою, а журнал запусків лампи доходить до студії."""
    for fps in (30, 45, 60):
        assert client.post("/api/v5/command", json={"music_fps": fps}, headers=LAMP).status_code == 200
    assert client.post("/api/v5/command", json={"music_fps": 90}, headers=LAMP).status_code == 422
    with client.websocket_connect("/ws/box", headers=LAMP) as ws:
        ws.send_json({**TELEMETRY, "f_gap": 34, "mus_fps": 45, "stk_push": 900, "boots": "S0B0B0B3"})
        for _ in range(50):
            tele = client.get("/api/v5/state", headers=LAMP).json()["telemetry"]
            if tele.get("boots"):
                break
            time.sleep(0.02)
    assert (tele["boots"], tele["f_gap"], tele["mus_fps"], tele["stk_push"]) == ("S0B0B0B3", 34, 45, 900)


def test_crash_dump_is_kept_private_and_limited(client):
    import os
    folder = os.path.join(settings.STORAGE_DIR, "crash")
    assert client.post("/api/v5/box/crash", content=b"x" * 500).status_code in (401, 403)
    assert client.post("/api/v5/box/crash", content=b"x" * (65 * 1024), headers=LAMP).status_code == 413
    assert client.post("/api/v5/box/crash", content=b"", headers=LAMP).status_code == 400
    for i in range(7):
        assert client.post("/api/v5/box/crash?fw=../../v8.4.1", content=bytes([i]) * 500, headers=LAMP).status_code == 200
    names = sorted(os.listdir(folder))
    assert len(names) == 5 and all("/" not in n and n.endswith("v8.4.1.bin") for n in names)
    with open(os.path.join(folder, names[-1]), "rb") as f:
        assert f.read() == bytes([6]) * 500                          # лишилися найновіші


def test_google_sign_in_cancel_and_refusals_are_explained(client, monkeypatch):
    from app.core.security import generate_oauth_state
    from app.services import google_calendar_service as module
    service = module.google_calendar_service

    class Answer:
        def __init__(self, status, body):
            self.status_code, self._body, self.text = status, body, ""

        def json(self):
            return self._body

    class Google:
        reason = ""

        async def post(self, *_, **__):
            return Answer(200, {"access_token": "a", "refresh_token": "r", "expires_in": 3600})

        async def get(self, *_, **__):
            return Answer(403, {"error": {"errors": [{"reason": self.reason}]}}) if self.reason else Answer(200, {"items": []})

    google = Google()
    monkeypatch.setattr(module, "http_pool", SimpleNamespace(get=lambda: google))
    monkeypatch.setattr(module.GoogleCalendarService, "client_id", property(lambda _: "id"))
    monkeypatch.setattr(module.GoogleCalendarService, "client_secret", property(lambda _: "secret"))

    def back(name="google", **params):
        return client.get(f"/api/v5/{name}/callback", params={"state": generate_oauth_state(name, "main"), **params})

    try:
        for name in ("google", "spotify"):                           # «Повернутися» на сторінці входу
            page = back(name, error="access_denied")
            assert page.status_code == 400 and "Доступ не надано" in page.text
        google.reason = "insufficientPermissions"
        assert "залиш позначку" in back(code="x").text and not service.is_linked()
        google.reason = "accessNotConfigured"
        assert "Google Calendar API" in back(code="x").text and service.is_linked()
        google.reason = ""
        assert back(code="x").status_code == 200 and service.is_linked()
    finally:
        service.disconnect()


def test_studio_script_is_packed_once_and_kept_by_the_browser(client):
    import gzip
    from pathlib import Path
    from unittest.mock import patch

    source = (Path(__file__).resolve().parents[1] / "app/web/static/portal.js").read_bytes()
    client.get("/static/portal.js?v=1")
    with patch("main.gzip.compress", side_effect=AssertionError("стискає вдруге")):
        got = client.get("/static/portal.js?v=1", headers={"Accept-Encoding": "gzip"})
    assert got.content == source and got.headers["content-encoding"] == "gzip"
    assert int(got.headers["content-length"]) == len(gzip.compress(source, 9)) and "javascript" in got.headers["content-type"]
    assert "immutable" in got.headers["cache-control"] and got.headers["vary"] == "Accept-Encoding"
    plain = client.get("/static/portal.js", headers={"Accept-Encoding": "identity"})
    assert plain.content == source and "content-encoding" not in plain.headers and "immutable" not in plain.headers["cache-control"]
    assert client.get("/static/portal.js", headers={"If-None-Match": got.headers["etag"]}).status_code == 304
    assert client.get("/static/no.js").status_code == 404


@pytest.mark.parametrize("path", ["/docs", "/redoc", "/openapi.json"])
def test_list_of_addresses_is_not_public(client, path):
    assert client.get(path).status_code == 404


def test_server_starts_without_the_push_library():
    """pywebpush тягне aiohttp і requests: зайві мегабайти й секунди запуску, поки сповіщень немає."""
    import subprocess
    import sys
    from pathlib import Path
    code = "import sys, main; print([m for m in ('pywebpush', 'aiohttp', 'requests') if m in sys.modules])"
    out = subprocess.run([sys.executable, "-c", code], cwd=Path(__file__).resolve().parents[1], capture_output=True, text=True, timeout=90)
    assert out.stdout.strip().endswith("[]"), out.stdout + out.stderr[-500:]
