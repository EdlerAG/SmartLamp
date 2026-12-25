# Файл: oracle_server/tests/test_song_delivery.py
"""Пісня для лампи: назва без чужих кольорів, наступна наперед, обкладинка одним пакетом."""
import asyncio
import io
import time
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app.core.config import settings
from app.services.database_service import db_service
from app.services.spotify_service import SpotifyService, spotify_service
from main import app
from tests.test_audit_fixes import reply, track

LAMP = {"X-Device-Key": settings.API_KEY}
WIRE = 64 + 136 * 136 * 2 + 240 * 240 * 2


def jpeg(color):
    buf = io.BytesIO()
    Image.new("RGB", (300, 300), color).save(buf, "JPEG")
    return buf.getvalue()


RED, BLUE = jpeg((220, 30, 40)), jpeg((20, 60, 230))


@pytest.fixture
def sp():
    keys = ("spotify_client_id", "spotify_client_secret", "spotify_refresh_token")
    for key in keys:
        db_service.set_setting(key, "x")
    service = spotify_service
    service.disconnect()
    db_service.set_setting("spotify_refresh_token", "x")
    service._access_token, service._token_expires_at = "tok", time.time() + 3000
    yield service
    service.disconnect()
    for key in keys:
        db_service.set_setting(key, "")


def poll(service, body, queue=None, art=RED):
    """Одне опитування Spotify. Повертає стани, які пішли на лампу, у порядку надсилання."""
    sent = []

    async def api(method, url, **kw):
        return reply(body={"queue": queue or []}) if url.endswith("/queue") else reply(body=body)

    async def run():
        with patch.object(SpotifyService, "_api", new=AsyncMock(side_effect=api)), \
             patch.object(SpotifyService, "_download_cover_image", new=AsyncMock(return_value=art)), \
             patch.object(SpotifyService, "_fetch_track_bpm", new=AsyncMock(return_value=120)), \
             patch("app.core.events.RealtimeHub.emit_spotify_to_box", lambda self, st: sent.append(dict(st))):
            service._last_poll_time = 0
            await service.fetch_current_playback(force=True)
            for _ in range(100):
                await asyncio.sleep(0.01)
                if len(asyncio.all_tasks()) == 1:
                    break
    asyncio.run(run())
    return sent


def test_new_title_never_carries_old_colors(sp):
    poll(sp, track("one", images=["u"]))
    sent = poll(sp, track("two", name="Друга", images=["u"]), art=BLUE)
    assert [s["track_id"] for s in sent] == ["two"] * len(sent)
    assert "ambi_rgb" not in sent[0] and sent[0]["title"] == "Друга"
    assert sent[-1]["ambi_rgb"][2] > 200                                    # а згодом уже свої, сині
    assert "cover_url" not in sent[-1]


def test_next_song_is_announced_only_with_its_art(sp):
    following = track("two", name="Друга", images=["u"])["item"]
    sent = poll(sp, track("one", images=["u"]), queue=[following])
    assert "next" not in sent[0]
    assert sent[-1]["next"] == {"track_id": "two", "title": "Друга", "artist": "Океан Ельзи", "duration_ms": 200_000}
    assert len(asyncio.run(sp.art_for_lamp("two"))) == WIRE

    sent = poll(sp, track("two", name="Друга", images=["u"]))              # вона й зазвучала: кольори одразу, без «next»
    assert sent[0]["ambi_rgb"][0] > 200 and "next" not in sent[0]


def test_no_next_song_while_one_is_repeated(sp):
    following = track("two", images=["u"])["item"]
    sent = poll(sp, {**track("one", images=["u"]), "repeat_state": "track"}, queue=[following])
    assert all("next" not in s for s in sent)


def test_queue_is_read_again_before_the_end(sp):
    poll(sp, track("one", progress=1000, images=["u"]), queue=[track("two", images=["u"])["item"]])
    sent = poll(sp, track("one", progress=190_000, images=["u"]), queue=[track("three", images=["u"])["item"]])
    assert sent[-1]["next"]["track_id"] == "three"


def test_art_is_one_package(sp):
    poll(sp, track("one", images=["u"]))
    art = asyncio.run(sp.art_for_lamp("one"))
    disc, colors, _, _, is_mono = sp._vinyl_cache["one"]
    assert len(art) == WIRE and art[:4] == b"ART1" and art[4:40].rstrip(b"\0") == b"one"
    assert list(art[40:43]) == list(colors) and art[49] == is_mono and art[50:64] == bytes(14)
    assert art[64:64 + len(disc)] == disc and art[64 + len(disc):] == sp._cover_cache["one"]
    assert asyncio.run(sp.art_for_lamp("two")) is None
    assert asyncio.run(sp.art_for_lamp("")) is None


def test_art_survives_a_server_restart(sp):
    poll(sp, track("one", images=["https://i.scdn.co/a"]))
    sp._vinyl_cache.clear()
    sp._cover_cache.clear()
    with patch.object(SpotifyService, "_download_cover_image", new=AsyncMock(return_value=RED)):
        assert len(asyncio.run(sp.art_for_lamp("one"))) == WIRE


def test_lamp_gets_art_over_websocket_and_http(sp):
    poll(sp, track("one", images=["u"]))
    client = TestClient(app)
    with client.websocket_connect("/ws/box", headers=LAMP) as ws:
        ws.send_json({"type": "get_art", "t": "one"})
        message = ws.receive()
        while message.get("bytes") is None:
            message = ws.receive()
        assert len(message["bytes"]) == WIRE
        ws.send_json({"type": "get_art", "t": "nobody"})
        answer = ws.receive_json()
        while "no_art" not in answer:
            answer = ws.receive_json()
        assert answer["no_art"] == "nobody"
    assert len(client.get("/api/v5/spotify/art.bin?t=one", headers=LAMP).content) == WIRE
    assert client.get("/api/v5/spotify/art.bin?t=nobody", headers=LAMP).status_code == 404
    assert client.get("/api/v5/spotify/art.bin?t=one").status_code in (401, 403)


def test_poll_is_faster_while_music_is_watched(sp):
    poll(sp, track("one", progress=60_000, images=["u"]))
    sp._hub_active, sp._last_poll_time = False, 0.0
    assert sp.next_poll_delay() == 3.5 and not sp.is_near_end()
    sp._hub_active = True
    assert sp.next_poll_delay() == 2.5 and not sp.is_near_end()
    poll(sp, track("one", progress=198_500, images=["u"]))
    assert sp.is_near_end() and 1.0 <= sp.next_poll_delay() < 2.1
    poll(sp, track("one", progress=198_500, playing=False, images=["u"]))
    sp._last_poll_time = 0.0
    assert sp.next_poll_delay() == 1.5 and not sp.is_near_end()
    sp._hub_active = False
    assert sp.next_poll_delay() == 7.0


def test_play_after_a_pause_is_noticed_fast(sp, monkeypatch):
    """Питає і власна задача сервера, і звіт лампи раз на 3 с. Разом вони не мають ні спізнюватись, ні питати вдвічі частіше."""
    clock = {"now": 1_000_000.0}
    monkeypatch.setattr(time, "time", lambda: clock["now"])
    asked = []

    async def ask(*_args, **_kwargs):
        asked.append(clock["now"])
        return None

    monkeypatch.setattr(SpotifyService, "_api", ask)
    sp._cached_state.update(playing=False, track_id="one")
    sp._hub_active, sp._rate_limited_until, sp._last_poll_time = False, 0.0, 0.0
    start = clock["now"]

    async def live(seconds):
        end, wake, report = clock["now"] + seconds, clock["now"], clock["now"]
        while clock["now"] < end:
            clock["now"] = min(wake, report)
            if clock["now"] >= report:
                await sp.get_sync_state(box_screen=2, box_unread=False, box_led_mode=0)
                report += 3.0
            if clock["now"] >= wake:
                await sp.fetch_current_playback()
                wake = clock["now"] + sp.next_poll_delay()

    asyncio.run(live(7200))
    gaps = {limit: [b - a for a, b in zip(asked, asked[1:]) if low <= a - start < limit] for low, limit in ((0, 170), (200, 1700), (1900, 7100))}
    assert max(gaps[170]) < 1.9 and min(gaps[170]) >= 1.49
    assert max(gaps[1700]) < 3.0 and min(gaps[1700]) >= 2.49
    assert max(gaps[7100]) < 5.5 and min(gaps[7100]) >= 4.99
