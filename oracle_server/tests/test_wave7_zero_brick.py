import asyncio
import os
import struct
import sys
import time
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

os.environ.setdefault("TG_BOT_TOKEN", "123456:TESTTOKEN_FOR_UNIT_TESTS")
os.environ.setdefault("DASHBOARD_PASSWORD", "strong-admin-password-test")
os.environ.setdefault("OWNER_PASSWORD", "owner-pass-wave7")

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
from fastapi import HTTPException
from fastapi.testclient import TestClient

from main import app
from app.core.config import settings
from app.services.database_service import db_service
from app.services.google_calendar_service import GoogleCalendarService
from app.services.media_service import MediaService
from app.services.ota_service import OtaService
from app.services.spotify_service import SpotifyService
from app.services.state_service import state_service
from app.services.weather_ai_service import WeatherAiService
from app.domain.schemas import BoxTelemetryPayload


def _make_valid_s3_firmware(size: int = 160_000, fill: int = 0x55) -> bytes:
    buf = bytearray([fill] * size)
    buf[0] = 0xE9
    struct.pack_into("<H", buf, 12, 0x0009)       # ESP32-S3 chip_id
    struct.pack_into("<I", buf, 32, 0xABCD5432)   # esp_app_desc_t magic
    return bytes(buf)


def _signed(image: bytes, key: ec.EllipticCurvePrivateKey) -> bytes:
    r, s = decode_dss_signature(key.sign(image, ec.ECDSA(hashes.SHA256())))
    return image + b"SLFWSIG1" + r.to_bytes(32, "big") + s.to_bytes(32, "big")


class TestWave7ZeroBrick(unittest.TestCase):
    def setUp(self) -> None:
        self.client = TestClient(app)
        self.admin_headers = {"Authorization": f"Bearer {settings.DASHBOARD_PASSWORD}"}
        self.owner_token = "wave7-owner-session-token"
        db_service.create_session(self.owner_token, role="owner", duration_sec=3600)
        self.owner_cookies = {"mb_session": self.owner_token}

    def tearDown(self) -> None:
        db_service.delete_session(self.owner_token)

    def test_ota_rejects_wrong_chip_and_archives_previous(self) -> None:
        svc = OtaService()
        signing_key = ec.generate_private_key(ec.SECP256R1())
        svc.public_key = signing_key.public_key()

        # Non-S3 firmware (e.g. ESP32 original chip_id = 0x0000) must be rejected
        bad_chip = bytearray(_make_valid_s3_firmware())
        struct.pack_into("<H", bad_chip, 12, 0x0000)
        with self.assertRaises(HTTPException) as ctx:
            svc.save_binary_bytes(bytes(bad_chip), "https://box.example.com")
        self.assertEqual(ctx.exception.status_code, 400)
        self.assertIn("ESP32-S3", ctx.exception.detail)

        # Invalid esp_app_desc_t magic must be rejected
        bad_desc = bytearray(_make_valid_s3_firmware())
        struct.pack_into("<I", bad_desc, 32, 0xDEADBEEF)
        with self.assertRaises(HTTPException) as ctx2:
            svc.save_binary_bytes(bytes(bad_desc), "https://box.example.com")
        self.assertEqual(ctx2.exception.status_code, 400)

        # Unsigned, foreign-signed and altered images must be rejected before they reach the lamp
        unsigned = _make_valid_s3_firmware(fill=0x11)
        foreign = _signed(unsigned, ec.generate_private_key(ec.SECP256R1()))
        altered = bytearray(_signed(unsigned, signing_key))
        altered[100_000] ^= 1
        for bad in (unsigned, foreign, bytes(altered)):
            with self.assertRaises(HTTPException) as refused:
                svc.save_binary_bytes(bad, "https://box.example.com")
            self.assertEqual(refused.exception.status_code, 400)
            self.assertIn("підпис", refused.exception.detail.lower())

        # Valid S3 firmware 1 & 2 -> archives previous_firmware.bin
        fw1 = _signed(unsigned, signing_key)
        fw2 = _signed(_make_valid_s3_firmware(fill=0x22), signing_key)
        res1 = svc.save_binary_bytes(fw1, "https://box.example.com")
        self.assertTrue(res1["ok"])
        res2 = svc.save_binary_bytes(fw2, "https://box.example.com")
        self.assertTrue(res2["ok"])
        self.assertTrue(res2["previous_archived"])
        meta = svc.get_metadata("https://box.example.com")
        self.assertTrue(meta["previous_available"])

    def test_media_corrupt_bytes_does_not_recurse_infinitely(self) -> None:
        corrupt = b"not-an-image-and-not-a-valid-mp4-stream-0123456789"
        with self.assertRaises(ValueError):
            MediaService._process_media_sync(corrupt, save_name="corrupt_test")

    def test_rbac_blocks_owner_from_privileged_commands_and_system_actions(self) -> None:
        # Owner attempting to inject ota_url via /api/v5/command must get 403
        r1 = self.client.post(
            "/api/v5/command",
            json={"ota_url": "https://evil.example/fw.bin"},
            cookies=self.owner_cookies,
        )
        self.assertEqual(r1.status_code, 403)

        # Owner attempting sys_cmd via /api/v5/command must get 403
        r2 = self.client.post(
            "/api/v5/command",
            json={"sys_cmd": "factory_reset"},
            cookies=self.owner_cookies,
        )
        self.assertEqual(r2.status_code, 403)

        # Owner attempting /api/v5/system/action must get 403
        r3 = self.client.post(
            "/api/v5/system/action",
            json={"action": "rollback"},
            cookies=self.owner_cookies,
        )
        self.assertEqual(r3.status_code, 403)

        # Admin CAN enqueue rollback and brt_pct + dual-zone LED fields
        r4 = self.client.post(
            "/api/v5/system/action",
            json={"action": "rollback"},
            headers=self.admin_headers,
        )
        self.assertEqual(r4.status_code, 200)
        self.assertEqual(r4.json()["action"], "rollback")

        r5 = self.client.post(
            "/api/v5/command",
            json={"brt_pct": 72, "set_mode": 5},
            cookies=self.owner_cookies,
        )
        self.assertEqual(r5.status_code, 200)
        self.assertTrue(r5.json()["ok"])

        # Owner cannot mutate LED topology via /api/v5/command, Admin CAN
        r5_block = self.client.post(
            "/api/v5/command",
            json={"bottom_count": 36, "back_count": 24, "set_led_topology": True},
            cookies=self.owner_cookies,
        )
        self.assertEqual(r5_block.status_code, 403)
        r5_adm = self.client.post(
            "/api/v5/command",
            json={"bottom_count": 36, "back_count": 24, "set_led_topology": True},
            headers=self.admin_headers,
        )
        self.assertEqual(r5_adm.status_code, 200)

    def test_media_thumbnail_requires_authentication(self) -> None:
        r_unauth = self.client.get("/api/v5/media/thumb/nonexistent")
        self.assertEqual(r_unauth.status_code, 401)
        r_auth = self.client.get("/api/v5/media/thumb/nonexistent", headers=self.admin_headers)
        self.assertEqual(r_auth.status_code, 404)

    def test_morning_brief_no_import_error(self) -> None:
        from app.services.routine_service import RoutineService
        from app.services.bot_service import TelegramBotService
        with patch.object(RoutineService, "generate_morning_brief", new=AsyncMock(return_value="Доброго ранку!")), \
             patch.object(TelegramBotService, "_api", new=AsyncMock(return_value={"ok": True})):
            r = self.client.post("/api/v5/routine/morning-brief", headers=self.admin_headers)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["brief"], "Доброго ранку!")

    def test_calendar_ssrf_validation_rejects_metadata_and_loopback(self) -> None:
        for bad_url in (
            "http://169.254.169.254/latest/meta-data/",
            "http://127.0.0.1:8000/api/v5/state",
            "http://localhost/secret.ics",
            "http://10.0.0.1/cal.ics",
            "file:///etc/passwd",
        ):
            with self.assertRaises(ValueError, msg=f"Should reject SSRF URL: {bad_url}"):
                GoogleCalendarService.validate_ical_url(bad_url)

        # Endpoint also returns 400 on SSRF URL
        r = self.client.post(
            "/api/v5/calendar/ical",
            json={"url": "http://169.254.169.254/latest/meta-data/"},
            headers=self.admin_headers,
        )
        self.assertEqual(r.status_code, 400)

    def test_climate_accepts_real_750_mmhg_and_recovers_after_blackout_jump(self) -> None:
        from app.services.database_service import DatabaseService
        # Reset sampling state
        state_service.last_history_sample = 0.0
        state_service._last_saved_pres = 740.0

        # Real 750.0 mmHg with non-stub temperature/humidity after long gap (>600s) MUST save!
        p1 = BoxTelemetryPayload(t=23.4, h=46.0, p=750.0, l=120)
        with patch.object(DatabaseService, "add_climate_sample") as mock_add:
            state_service.update_telemetry(p1)
            mock_add.assert_called_once_with(23.4, 46.0, 750.0, 120)
            self.assertEqual(state_service._last_saved_pres, 750.0)

        # Simulate short-term 5-minute glitch spike (+8 mmHg) -> rejected
        state_service.last_history_sample = time.time() - 310.0
        p_spike = BoxTelemetryPayload(t=23.5, h=46.0, p=758.0, l=120)
        with patch.object(DatabaseService, "add_climate_sample") as mock_add2:
            state_service.update_telemetry(p_spike)
            mock_add2.assert_not_called()

        # Simulate recovery after blackout gap (>600s) with 10 mmHg change -> accepted!
        state_service.last_history_sample = time.time() - 900.0
        p_after = BoxTelemetryPayload(t=21.2, h=48.0, p=760.0, l=120)
        with patch.object(DatabaseService, "add_climate_sample") as mock_add3:
            state_service.update_telemetry(p_after)
            mock_add3.assert_called_once_with(21.2, 48.0, 760.0, 120)

    def test_kv_cache_does_not_leak_mutation_or_cache_miss_default(self) -> None:
        key = "_wave7_nonexistent_key"
        d1 = db_service.get_setting(key, {"a": 1})
        self.assertEqual(d1, {"a": 1})
        # Second call with different default must return the new default, NOT cached d1!
        d2 = db_service.get_setting(key, {"b": 2})
        self.assertEqual(d2, {"b": 2})

        # Stored dict mutation must not corrupt cached copy
        db_service.set_setting("_wave7_mut_test", {"x": 10})
        got1 = db_service.get_setting("_wave7_mut_test", {})
        got1["x"] = 999
        got2 = db_service.get_setting("_wave7_mut_test", {})
        self.assertEqual(got2["x"], 10)

    def test_weather_rain_prob_slices_from_current_kyiv_hour(self) -> None:
        svc = WeatherAiService()
        probs = [0] * 48
        # Put 90% rain at hour 20..22, 0% at midnight..06:00
        probs[20] = 90
        fake_resp = MagicMock()
        fake_resp.status_code = 200
        fake_resp.json.return_value = {
            "current": {"temperature_2m": 12.0, "relative_humidity_2m": 70, "weather_code": 61, "wind_speed_10m": 10.0},
            "hourly": {"precipitation_probability": probs},
        }
        fake_client = MagicMock()
        fake_client.get = AsyncMock(return_value=fake_resp)

        from datetime import datetime
        from app.core.http_client import SharedHttpClient
        from app.services.google_calendar_service import KYIV_TZ

        fixed_dt = datetime(2026, 12, 5, 18, 0, tzinfo=KYIV_TZ)
        with patch.object(SharedHttpClient, "get", return_value=fake_client), \
             patch("datetime.datetime") as mock_dt:
            mock_dt.now.return_value = fixed_dt
            res = asyncio.run(svc.get_combined_weather())
        self.assertEqual(res["rain_prob_6h"], 90)

    def test_deploy_script_shebang_ffmpeg_and_memory_limits(self) -> None:
        deploy_path = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "deploy_native.sh"))
        with open(deploy_path, "r", encoding="utf-8") as f:
            content = f.read()
        self.assertTrue(content.startswith("#!/usr/bin/env bash"), "Shebang must be on line 1")
        self.assertIn("ffmpeg", content)
        self.assertIn("MemoryHigh=240M", content)
        self.assertIn("MemoryMax=360M", content)

    def test_spotify_ensure_vinyl_ready_regenerates_missing_ram_file(self) -> None:
        import io
        from PIL import Image
        from app.core.http_client import SharedHttpClient

        sp = SpotifyService()
        sp._cached_state["track_id"] = "test_wave8_cover"
        sp._cached_state["cover_url"] = "https://i.scdn.co/image/wave8test"

        # Remove RAM & disk vinyl so ensure_vinyl_ready must regenerate from cover_url
        for p in (settings.SPOTIFY_VINYL_PATH, sp._persisted_vinyl_path()):
            if os.path.exists(p):
                os.remove(p)

        img = Image.new("RGB", (300, 300), color=(40, 180, 230))
        buf = io.BytesIO()
        img.save(buf, format="JPEG")

        fake_resp = MagicMock()
        fake_resp.status_code = 200
        fake_resp.content = buf.getvalue()
        fake_client = MagicMock()
        fake_client.get = AsyncMock(return_value=fake_resp)

        with patch.object(SharedHttpClient, "get", return_value=fake_client):
            raw = asyncio.run(sp.ensure_vinyl_ready())

        self.assertIsNotNone(raw)
        self.assertEqual(len(raw), 36992)
        self.assertTrue(os.path.isfile(settings.SPOTIFY_VINYL_PATH))
        self.assertTrue(os.path.isfile(sp._persisted_vinyl_path()))


if __name__ == "__main__":
    unittest.main()
