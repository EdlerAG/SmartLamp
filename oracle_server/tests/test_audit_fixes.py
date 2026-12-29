# Файл: oracle_server/tests/test_audit_fixes.py
"""Регресійні тести на баги, знайдені під час аудиту: Spotify, календар, погода, будильник, медіа, доступи."""
import asyncio
import datetime
import io
import os
import time
import unittest
import zlib
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch
from zoneinfo import ZoneInfo

from fastapi.testclient import TestClient
from PIL import Image

from app.core.config import settings
from app.core.ical import parse_events
from app.core.lamp import lamp_file
from app.core.memory_guard import memory_guard
from app.domain.schemas import BoxTelemetryPayload, CommandPayload
from app.services import mbx
from app.services.database_service import db_service
from app.services.google_calendar_service import GoogleCalendarService
from app.services.media_service import MediaService
from app.services.routine_service import RoutineService
from app.services.spotify_service import SpotifyService
from app.services.state_service import MODES_UA, state_service
from app.services.weather_ai_service import WeatherAiService
from main import app

KYIV = ZoneInfo("Europe/Kyiv")


def reply(status=200, body=None, headers=None, content=b"x"):
    r = MagicMock()
    r.status_code = status
    r.headers = headers or {}
    r.content = content
    r.json.return_value = body if body is not None else {}
    r.text = body if isinstance(body, str) else ""
    return r


def pool(**methods):
    """Підставний http_pool: get/post/put повертають задані відповіді по черзі."""
    client = MagicMock()
    for name, answers in methods.items():
        setattr(client, name, AsyncMock(side_effect=answers) if isinstance(answers, list) else AsyncMock(return_value=answers))
    p = MagicMock()
    p.get.return_value = client
    return p, client


def track(tid="t1", progress=10_000, duration=200_000, playing=True, name="Обійми", images=()):
    return {
        "is_playing": playing, "progress_ms": progress,
        "item": {"id": tid, "name": name, "duration_ms": duration, "artists": [{"name": "Океан Ельзи"}],
                 "album": {"images": [{"url": u} for u in images]}},
    }


class SpotifyTests(unittest.TestCase):
    def setUp(self):
        for key, val in (("spotify_client_id", "id"), ("spotify_client_secret", "sec"), ("spotify_refresh_token", "rt")):
            db_service.set_setting(key, val)
        self.sp = SpotifyService()
        self.sp.disconnect()
        db_service.set_setting("spotify_refresh_token", "rt")
        self.sp._access_token = "tok"
        self.sp._token_expires_at = time.time() + 3000

    def tearDown(self):
        self.sp.disconnect()
        db_service.set_setting("spotify_client_id", "")
        db_service.set_setting("spotify_client_secret", "")

    def poll(self, *answers, **kw):
        p, client = pool(get=list(answers), **kw)

        async def run():
            with patch("app.services.spotify_service.http_pool", p):
                st = await self.sp.fetch_current_playback(force=True)
                await asyncio.sleep(0)
            return st
        with patch.object(SpotifyService, "_prefetch_next_queue_track", new=AsyncMock()):
            return asyncio.run(run()), client

    def test_progress_is_not_reset_by_a_failed_poll(self):
        st, _ = self.poll(reply(body=track(progress=50_000)))
        self.sp._progress_ts -= 10  # минуло 10 секунд
        st, _ = self.poll(reply(status=502))
        self.assertTrue(st["playing"])
        self.assertGreaterEqual(st["progress_ms"], 59_000)

    def test_end_of_track_does_not_flash_pause(self):
        self.poll(reply(body=track(progress=199_000, duration=200_000)))
        self.sp._progress_ts -= 3
        st = self.sp.get_cached_state()
        self.assertTrue(st["playing"])
        self.assertEqual(st["progress_ms"], 200_000)
        self.sp._progress_ts -= 30
        self.assertFalse(self.sp.get_cached_state()["playing"])

    def test_rate_limit_keeps_music_playing(self):
        self.poll(reply(body=track()))
        st, _ = self.poll(reply(status=429, headers={"Retry-After": "30"}))
        self.assertTrue(st["playing"])
        _, client = self.poll(reply(body=track()))
        client.get.assert_not_called()

    def test_expired_token_is_refreshed_once(self):
        st, client = self.poll(reply(status=401), reply(body=track()),
                               post=reply(body={"access_token": "new", "expires_in": 3600}))
        self.assertEqual(st["title"], "Обійми")
        self.assertEqual(client.post.await_count, 1)
        self.assertEqual(self.sp._access_token, "new")

    def test_revoked_access_shows_as_not_linked(self):
        self.sp._token_expires_at = 0
        self.poll(reply(), post=reply(status=400, body={"error": "invalid_grant"}))
        self.assertFalse(self.sp.is_linked())

    def test_parallel_refresh_goes_out_once(self):
        self.sp._token_expires_at = 0
        p, client = pool(post=reply(body={"access_token": "new", "expires_in": 3600}))

        async def run():
            with patch("app.services.spotify_service.http_pool", p):
                return await asyncio.gather(*(self.sp._ensure_access_token() for _ in range(5)))
        self.assertEqual(asyncio.run(run()), ["new"] * 5)
        self.assertEqual(client.post.await_count, 1)

    def test_cover_of_previous_track_is_never_served(self):
        self.sp._write_vinyl_atomic(b"\1" * 36992)
        self.sp._vinyl_track_id = "old"
        self.sp._cached_state.update({"track_id": "new", "cover_url": ""})
        self.assertIsNone(asyncio.run(self.sp.ensure_vinyl_ready()))
        self.sp._vinyl_track_id = "new"
        self.assertEqual(asyncio.run(self.sp.ensure_vinyl_ready()), b"\1" * 36992)

    def test_missing_cover_is_retried_with_a_pause(self):
        with patch.object(SpotifyService, "_download_cover_image", new=AsyncMock(return_value=None)) as dl, \
             patch.object(SpotifyService, "_fetch_track_bpm", new=AsyncMock(return_value=120)):
            for _ in range(4):
                self.poll(reply(body=track(images=["https://i.scdn.co/a"])))
        self.assertEqual(dl.await_count, 1)

    def test_disconnect_leaves_nothing_behind(self):
        self.poll(reply(body=track()))
        self.sp._write_vinyl_atomic(b"\1" * 36992)
        self.sp.disconnect()
        self.assertFalse(os.path.exists(self.sp._persisted_vinyl_path()))
        self.assertEqual(SpotifyService().get_cached_state()["title"], "")
        self.assertIn("cover_url", self.sp.get_cached_state())

    def test_action_error_is_explained(self):
        p, _ = pool(put=reply(status=403), get=reply(body=track(playing=True)))

        async def run():
            with patch("app.services.spotify_service.http_pool", p):
                return await self.sp.player_action("pause")
        with patch.object(SpotifyService, "_prefetch_next_queue_track", new=AsyncMock()):
            self.assertFalse(asyncio.run(run()))
        self.assertIn("Premium", self.sp.last_action_error)
        self.assertTrue(self.sp.get_cached_state()["playing"])  # невдала пауза не лишається на екрані

    def test_podcast_and_local_files(self):
        ep = {"is_playing": True, "progress_ms": 1, "item": {
            "id": "e1", "name": "Випуск", "duration_ms": 5, "images": [{"url": "u"}], "show": {"name": "Подкаст"}}}
        cur = SpotifyService._parse_player(ep)
        self.assertEqual((cur["artist"], cur["cover_url"]), ("Подкаст", "u"))
        local = SpotifyService._parse_player({"item": {"id": None, "uri": "spotify:local:x", "name": "Файл"}})
        self.assertTrue(local["track_id"].startswith("local"))


class ICalTests(unittest.TestCase):
    NOW = datetime.datetime(2026, 12, 23, 12, 0, tzinfo=KYIV)

    def parse(self, *events):
        body = "BEGIN:VCALENDAR\r\n" + "".join(f"BEGIN:VEVENT\r\n{e}\r\nEND:VEVENT\r\n" for e in events) + "END:VCALENDAR\r\n"
        return [(e["summary"], e["start"].strftime("%d.%m %H:%M"), e["all_day"]) for e in parse_events(body, self.NOW, KYIV, 10)]

    def test_weekly_repeat_with_exception_and_moved_instance(self):
        got = self.parse(
            "UID:a\r\nSUMMARY:Йога\r\nDTSTART;TZID=Europe/Kyiv:20260901T180000\r\nRRULE:FREQ=WEEKLY;BYDAY=WE,FR,MO\r\n"
            "EXDATE;TZID=Europe/Kyiv:20261225T180000",
            "UID:a\r\nRECURRENCE-ID;TZID=Europe/Kyiv:20261228T180000\r\nSUMMARY:Йога зранку\r\n"
            "DTSTART;TZID=Europe/Kyiv:20261228T090000",
        )
        self.assertEqual([x[:2] for x in got], [
            ("Йога", "23.12 18:00"), ("Йога зранку", "28.12 09:00"), ("Йога", "30.12 18:00"), ("Йога", "01.01 18:00")])

    def test_time_zones_and_escaped_text(self):
        got = self.parse(
            "UID:b\r\nSUMMARY;LANGUAGE=uk:Обід\\, кава\\nі прогуля\r\n нка\r\nDTSTART;TZID=America/New_York:20261224T080000",
            "UID:c\r\nSUMMARY:Дзвінок\r\nDTSTART;TZID=\"FLE Standard Time\":20261224T100000",
        )
        self.assertEqual(got, [("Дзвінок", "24.12 10:00", False), ("Обід, кава і прогулянка", "24.12 15:00", False)])

    def test_all_day_today_cancelled_and_nested_alarm(self):
        got = self.parse(
            "UID:d\r\nSUMMARY:Свято\r\nDTSTART;VALUE=DATE:20261223",
            "UID:e\r\nSUMMARY:Скасовано\r\nSTATUS:CANCELLED\r\nDTSTART:20261224T100000Z",
            "UID:f\r\nDTSTART:20261224T100000Z\r\nSUMMARY:Лікар\r\nBEGIN:VALARM\r\nSUMMARY:Нагадування\r\nEND:VALARM",
        )
        self.assertEqual(got, [("Свято", "23.12 00:00", True), ("Лікар", "24.12 12:00", False)])

    def test_monthly_last_friday_and_count(self):
        got = self.parse(
            "UID:g\r\nSUMMARY:Звіт\r\nDTSTART;TZID=Europe/Kyiv:20260130T170000\r\nRRULE:FREQ=MONTHLY;BYDAY=-1FR",
            "UID:h\r\nSUMMARY:Курс\r\nDTSTART;TZID=Europe/Kyiv:20261221T100000\r\nRRULE:FREQ=DAILY;COUNT=5",
        )
        self.assertEqual([x[:2] for x in got], [("Курс", "24.12 10:00"), ("Курс", "25.12 10:00"), ("Звіт", "25.12 17:00")])


class CalendarServiceTests(unittest.TestCase):
    def test_empty_result_is_cached_and_failure_keeps_events(self):
        svc = GoogleCalendarService()
        start = datetime.datetime.now(KYIV) + datetime.timedelta(hours=2)
        ev = svc._make_event("x1", "Зустріч", start, False, "google")
        fetch = AsyncMock(side_effect=[[ev], None])
        with patch.object(GoogleCalendarService, "ical_url", new_callable=lambda: property(lambda s: "https://cal.example/x.ics")), \
             patch.object(GoogleCalendarService, "_fetch_ical_events", new=fetch), \
             patch.object(type(db_service), "get_next_calendar_event", return_value=None):
            self.assertEqual(asyncio.run(svc.get_next_event())["summary"], "Зустріч")
            svc.invalidate()
            self.assertEqual(asyncio.run(svc.get_next_event())["id"], "x1")  # календар не відповів, подія лишилась
            self.assertEqual(fetch.await_count, 2)
        empty = GoogleCalendarService()
        with patch.object(GoogleCalendarService, "is_linked", return_value=False), \
             patch.object(type(db_service), "get_next_calendar_event", return_value=None) as db:
            for _ in range(3):
                self.assertIsNone(asyncio.run(empty.get_next_event()))
            self.assertEqual(db.call_count, 1)

    def test_webcal_links_are_accepted(self):
        with patch("socket.getaddrinfo", return_value=[(0, 0, 0, "", ("93.184.216.34", 443))]):
            self.assertEqual(GoogleCalendarService.validate_ical_url("webcal://cal.example/a"), "https://cal.example/a")


class WeatherTests(unittest.TestCase):
    def test_no_invented_temperature_and_backoff(self):
        svc = WeatherAiService()
        p, client = pool(get=reply(status=500))
        with patch("app.services.weather_ai_service.http_pool", p):
            for _ in range(3):
                res = asyncio.run(svc.get_combined_weather())
        self.assertFalse(res["outdoor_available"])
        self.assertIsNone(res["outdoor_temp"])
        self.assertEqual(client.get.await_count, 1)

    def test_lamp_weather_keeps_refreshing(self):
        svc = WeatherAiService()
        body = {"current": {"temperature_2m": -4.0, "weather_code": 75, "wind_speed_10m": 3}, "hourly": {}}
        p, client = pool(get=reply(body=body))

        async def run():
            self.assertEqual(svc.get_outdoor_nowait(), {})
            await svc._fetch_task
            first = svc.get_outdoor_nowait()
            svc._last_weather_fetch -= 2000
            svc._next_try = 0
            svc.get_outdoor_nowait()
            await svc._fetch_task
            return first
        with patch("app.services.weather_ai_service.http_pool", p):
            self.assertEqual(asyncio.run(run())["outdoor_temp"], -4.0)
        self.assertEqual(client.get.await_count, 2)

    def test_snow_is_not_rain(self):
        from app.api.endpoints_box import _short_weather
        from app.services.weather_ai_service import WMO_CODES_UA
        self.assertEqual(_short_weather(WMO_CODES_UA[75]), "Сніг")
        self.assertEqual(_short_weather(WMO_CODES_UA[99]), "Гроза")
        self.assertEqual(_short_weather(WMO_CODES_UA[82]), "Злива")
        w = {"outdoor_available": True, "outdoor_temp": -2.0, "weather_desc": WMO_CODES_UA[73],
             "weather_code": 73, "wind_kmh": 5, "rain_prob_6h": 90}
        with patch.object(WeatherAiService, "get_combined_weather", new=AsyncMock(return_value=w)):
            text = asyncio.run(RoutineService().generate_morning_brief())
        self.assertNotIn("парасольк", text)
        self.assertIn("сніг", text)


class AlarmTests(unittest.TestCase):
    def setUp(self):
        db_service.set_setting("alarm_last_fired", "")
        db_service.set_setting("alarm_last_dismissed", "")
        self.rs = RoutineService()

    def tearDown(self):
        self.rs.set_alarm_config(False, "07:30", [0, 1, 2, 3, 4])

    def at(self, *ymdhm):
        with patch.object(RoutineService, "get_kyiv_now", return_value=datetime.datetime(*ymdhm, tzinfo=KYIV)):
            return self.rs.check_alarm_state()

    def test_rings_until_delivered_even_if_lamp_was_late(self):
        self.rs.set_alarm_config(True, "7:30", [2])
        self.assertEqual(self.at(2026, 12, 23, 7, 20)["phase"], "sunrise")
        self.assertEqual(self.at(2026, 12, 23, 7, 30)["phase"], "alarm_ring")
        late = self.at(2026, 12, 23, 7, 34)
        self.assertEqual(late["phase"], "alarm_ring")
        self.rs.confirm_alarm_delivered(late["key"])
        self.assertFalse(self.at(2026, 12, 23, 7, 35)["active"])
        self.rs = RoutineService()  # перезапуск сервера не дзвонить удруге
        self.assertFalse(self.at(2026, 12, 23, 7, 35)["active"])
        self.assertFalse(self.at(2026, 12, 24, 7, 30)["active"])

    def test_sunrise_starts_before_midnight(self):
        self.rs.set_alarm_config(True, "00:10", [3])  # четвер
        self.assertEqual(self.at(2026, 12, 23, 23, 55)["phase"], "sunrise")
        self.assertEqual(self.at(2026, 12, 24, 0, 10)["phase"], "alarm_ring")

    def test_wrong_time_is_rejected(self):
        for bad in ("25:00", "abc", "", "7"):
            with self.assertRaises(ValueError):
                self.rs.set_alarm_config(True, bad, [1])

    def test_built_in_sound_exists(self):
        from app.services.chimes import chime_url
        with patch.object(type(state_service), "resolve_public_url", return_value="https://lamp.example"):
            url = chime_url("alarm")
        self.assertIn("/api/v1/media/sound/alarm.", url)
        self.assertGreater(os.path.getsize(os.path.join(settings.SOUNDS_DIR, "alarm.wav")), 100_000)


class DeliveryTests(unittest.TestCase):
    def test_push_accepts_stored_key(self):
        from app.services import push_service as mod
        svc = mod.PushService()
        with patch.object(mod, "webpush") as send:
            self.assertTrue(asyncio.run(svc._send_single_push({"endpoint": "https://push.example/1"}, "{}")))
        key = send.call_args.kwargs["vapid_private_key"]
        self.assertTrue(key.sign({"sub": "mailto:a@example.com", "aud": "https://push.example"})["Authorization"])

    def test_weekly_backup_is_sent(self):
        from app.services.maintenance_service import maintenance_service
        p, client = pool(post=reply())
        with patch("app.core.http_client.http_pool", p), \
             patch("app.services.maintenance_service.settings",
                   SimpleNamespace(TG_BOT_TOKEN="1:t", STORAGE_DIR=settings.STORAGE_DIR, DB_PATH=settings.DB_PATH)), \
             patch.object(state_service, "admin_id", "42"):
            self.assertTrue(asyncio.run(maintenance_service.send_weekly_backup_to_admin()))
        self.assertEqual(client.post.await_count, 1)

    def test_read_receipt_ignores_technical_mute(self):
        from app.services.blackout_service import BlackoutService
        svc = BlackoutService()
        p, client = pool(post=reply())
        with patch("app.services.blackout_service.http_pool", p), \
             patch("app.services.blackout_service.settings", SimpleNamespace(TG_BOT_TOKEN="1:t", BLACKOUT_TIMEOUT_SEC=60)), \
             patch.object(state_service, "admin_id", "42"), \
             patch.object(type(db_service), "get_viewer_alerts_enabled", return_value=False):
            asyncio.run(svc.send_tg_alert("технічне"))
            self.assertEqual(client.post.await_count, 0)
            asyncio.run(svc.on_box_ping(0.0, ack=True))
            self.assertEqual(client.post.await_count, 1)


def gif(frames, ms):
    imgs = [Image.new("RGB", (24, 24), (i * 5 % 256, 40, 90)) for i in range(frames)]
    buf = io.BytesIO()
    imgs[0].save(buf, "GIF", save_all=True, append_images=imgs[1:], duration=ms, loop=0)
    return buf.getvalue()


class MediaTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(app)
        cls.admin = {"Authorization": f"Bearer {settings.API_KEY}"}

    def test_long_gif_keeps_its_length_and_speed(self):
        meta = MediaService._process_media_sync(gif(50, 80))  # 4 секунди
        self.assertEqual((meta["frames"], meta["fps"]), (50, 12))
        short = MediaService._process_media_sync(gif(10, 100))
        self.assertEqual((short["frames"], short["fps"]), (10, 10))
        # Швидше, ніж устигає лампа: лишаємо кожен другий кадр, а не викидаємо їх через нерівні проміжки
        quick = int(settings.GIF_STEP_MS * 0.6 // 10 * 10)
        with open(lamp_file(MediaService.RAM_ANIM_PATH), "rb") as f:
            self.assertEqual(mbx.info(f.read())[:2], (10, 100))
        self.assertEqual(MediaService._gif_step_ms(quick, 3000), 2 * quick)
        # Довга вміщується цілком, лише з меншою частотою
        self.assertGreaterEqual(MediaService._gif_step_ms(50, 20000), 20000 / mbx.MAX_FRAMES)

    def test_frames_of_different_length_stay_in_place(self):
        imgs = [Image.new("RGB", (24, 24), c) for c in ((250, 0, 0), (0, 250, 0), (0, 0, 250))]
        buf = io.BytesIO()
        imgs[0].save(buf, "GIF", save_all=True, append_images=imgs[1:], duration=[100, 700, 200], loop=0)
        MediaService._process_media_sync(buf.getvalue())
        with open(lamp_file(MediaService.RAM_ANIM_PATH), "rb") as f:
            raw = f.read()
        seen = ["RGB"[int(a[120, 120].argmax())] for a in mbx.arrays(raw)]
        self.assertEqual("".join(seen), "R" + "G" * 7 + "B" * 2)
        spans = [mbx.SPAN.unpack_from(raw, 16 + i * 8) for i in range(10)]
        self.assertEqual(len(set(spans)), 3)                       # однакові кадри не дублюються у файлі
        self.assertEqual(spans[-1][0] + spans[-1][1], len(raw))

    def test_heavy_gif_fits_the_lamp(self):
        import numpy as np
        rng = np.random.default_rng(1)
        noise = [rng.integers(0, 255, (240, 240, 3), dtype=np.uint8) for _ in range(6)]
        self.assertLessEqual(len(mbx.pack_jpeg([noise[i % 6] for i in range(mbx.MAX_FRAMES)], 66, (1, 2, 3))), mbx.MAX_BYTES)

    def test_every_firmware_gets_a_format_it_reads(self):
        r = self.client.post("/api/v5/media/upload?save_name=formats", headers=self.admin,
                             files={"file": ("a.gif", gif(40, 100), "image/gif")})
        name = r.json()["name"]
        url = f"/api/v5/media/{name}.mbx"
        try:
            new = self.client.get(url, headers={**self.admin, "X-Gif-Format": "jpeg"}).content
            old = self.client.get(url, headers=self.admin).content
            self.assertEqual((new[:4], mbx.info(new)[:2]), (b"MBX6", (40, 100)))
            self.assertEqual((old[:4], old[5], len(old)), (b"MBX5", 18, 16 + 18 * 115200))
            self.assertAlmostEqual(old[5] / old[6], 4.0, delta=0.6)
            for raw in (new, old):
                self.assertEqual(int.from_bytes(raw[12:16], "little"), zlib.crc32(raw[16:]))
            # Гіфка, збережена ще старим сервером, для нової прошивки стискається
            again = mbx.for_lamp(old, True)
            self.assertEqual((again[:4], again[5]), (b"MBX6", 18))
            for path in ("thumb", "preview"):
                self.assertEqual(self.client.get(f"/api/v5/media/{path}/{name}", headers=self.admin).status_code, 200)
        finally:
            self.client.delete(f"/api/v5/media/{name}", headers=self.admin)

    def test_nameless_screensaver_survives_restart(self):
        r = self.client.post("/api/v5/media/upload?set_as_saver=true", headers=self.admin,
                             files={"file": ("a.gif", gif(4, 100), "image/gif")})
        self.assertEqual(r.status_code, 200, r.text)
        name = r.json()["name"]
        self.assertEqual(db_service.get_active_saver()["name"], name)
        self.client.delete(f"/api/v5/media/{name}", headers=self.admin)
        self.assertEqual(db_service.get_setting("active_saver_name", ""), "")
        self.assertTrue(any(c.get("clear_saver") for c in state_service.command_queue))

    def test_too_large_upload_is_refused(self):
        r = self.client.post("/api/v5/media/upload", headers=self.admin,
                             files={"file": ("a.gif", b"\0" * (10 * 1024 * 1024 + 5), "image/gif")})
        self.assertEqual(r.status_code, 413)

    def test_quota_never_touches_backups_firmware_or_sounds(self):
        keep = [os.path.join(settings.STORAGE_DIR, "backups", "b.db"),
                os.path.join(settings.STORAGE_DIR, "previous_firmware.bin"),
                os.path.join(settings.SOUNDS_DIR, "voice_mom.mp3")]
        orphan = os.path.join(settings.STICKERS_DIR, "orphan.mbx")
        for path in [*keep, orphan]:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "wb") as f:
                f.write(b"1" * 5000)
        with patch("app.core.memory_guard.settings", SimpleNamespace(
                STORAGE_DIR=settings.STORAGE_DIR, STICKERS_DIR=settings.STICKERS_DIR, MAX_STORAGE_BYTES=10)):
            memory_guard.enforce_quota()
        self.assertTrue(all(os.path.exists(p) for p in keep))
        self.assertFalse(os.path.exists(orphan))
        for path in keep:
            os.remove(path)
        memory_guard.recalculate_disk_usage()


class CalendarDeleteTests(unittest.TestCase):
    def test_expired_key_is_renewed_before_deleting(self):
        """Ключ Google живе годину. З простроченим подія мала б зникнути і в Google, а не лише в нас."""
        from app.services import google_calendar_service as module
        svc = module.GoogleCalendarService()
        svc._access_token, svc._token_expires_at = "old", time.time() - 5
        sent = []

        async def renew(_self):
            svc._access_token, svc._token_expires_at = "fresh", time.time() + 3000
            return True

        class Http:
            async def delete(self, url, headers=None, timeout=None):
                sent.append((url.rsplit("/", 1)[-1], headers["Authorization"]))
                return SimpleNamespace(status_code=204)

        with patch.object(module.GoogleCalendarService, "get_link_type", return_value="oauth"), \
                patch.object(module.GoogleCalendarService, "_refresh_access_token", renew), \
                patch.object(module, "http_pool", SimpleNamespace(get=Http)):
            asyncio.run(svc.delete_event("abc123"))
            asyncio.run(svc.delete_event("ev_local_only"))
        self.assertEqual(sent, [("abc123", "Bearer fresh")])


class AccessAndProtocolTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(app)

    def owner(self):
        db_service.create_session("owner-test-session", role="owner", duration_sec=600)
        return {"Cookie": "mb_session=owner-test-session"}

    def test_reactions_are_gone_but_old_firmware_still_syncs(self):
        self.assertNotIn("react", CommandPayload.model_fields)
        self.assertNotIn("ping", BoxTelemetryPayload.model_fields)
        r = self.client.post("/api/v5/box/sync", headers={"X-Device-Key": settings.API_KEY},
                             json={"t": 21.0, "h": 45, "p": 748, "m": 12, "ping": 4, "pomo": True, "pomo_p": True})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertNotIn("_alarm_key", r.json())
        self.assertEqual(state_service.latest_telemetry["m_name"], MODES_UA[12])

    def test_custom_colour_mode_is_accepted(self):
        self.assertEqual(CommandPayload(set_mode=12).set_mode, 12)
        self.assertEqual(len(MODES_UA), 13)

    def test_led_topology_is_admin_only(self):
        r = self.client.post("/api/v5/led/topology", headers=self.owner(), json={"led_count": 30})
        self.assertEqual(r.status_code, 403)
        r = self.client.post("/api/v5/command", headers=self.owner(), json={"birthday_celebrate": True})
        self.assertEqual(r.status_code, 403)

    def test_bad_times_get_a_clear_answer(self):
        for url in ("/api/v5/routine/alarm", "/api/v5/routine/quiet-hours"):
            r = self.client.post(url, headers=self.owner(), json={"time": "99:99", "start": "99:99"})
            self.assertEqual(r.status_code, 400, url)


if __name__ == "__main__":
    unittest.main()
