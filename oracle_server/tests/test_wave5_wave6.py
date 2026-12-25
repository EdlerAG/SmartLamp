import asyncio
import datetime
import os
import sys
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from fastapi.testclient import TestClient

from main import app
from app.core.config import settings
from app.services.database_service import db_service
from app.services.google_calendar_service import GoogleCalendarService, KYIV_TZ
from app.services.state_service import state_service


class Wave5And6Tests(unittest.TestCase):
    def setUp(self) -> None:
        self.client = TestClient(app)

    def test_01_dnd_saves_and_restores_user_brightness_without_100pct_bug(self) -> None:
        state_service.clear_queue()
        state_service.latest_telemetry["dnd"] = False
        state_service.latest_telemetry["b_pct"] = 72

        res_on = state_service.toggle_dnd(enabled=True)
        self.assertTrue(res_on["dnd"])
        self.assertEqual(res_on["brt_pct"], 10)
        self.assertEqual(int(db_service.get_setting("pre_dnd_brt_pct", 0)), 72)

        cmd_on = state_service.pop_next_sync_response()
        self.assertTrue(cmd_on.get("dnd"))
        self.assertEqual(cmd_on.get("brt_pct"), 10)
        self.assertNotIn("set_brt", cmd_on)

        res_off = state_service.toggle_dnd(enabled=False)
        self.assertFalse(res_off["dnd"])
        self.assertEqual(res_off["brt_pct"], 72)

        cmd_off = state_service.pop_next_sync_response()
        self.assertFalse(cmd_off.get("dnd"))
        self.assertEqual(cmd_off.get("brt_pct"), 72)

    def test_02_google_calendar_dst_kyiv_winter_and_summer(self) -> None:
        # Winter (January) -> UTC+2, Summer (July) -> UTC+3
        winter_utc = datetime.datetime(2026, 1, 15, 10, 0, tzinfo=datetime.timezone.utc)
        summer_utc = datetime.datetime(2026, 7, 15, 10, 0, tzinfo=datetime.timezone.utc)
        self.assertEqual(winter_utc.astimezone(KYIV_TZ).strftime("%H:%M"), "12:00")
        self.assertEqual(summer_utc.astimezone(KYIV_TZ).strftime("%H:%M"), "13:00")

    def test_03_google_oauth_next_event_indentation_fixed(self) -> None:
        soon = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(days=2)
        soon = soon.replace(hour=10, minute=0, second=0, microsecond=0)
        svc = GoogleCalendarService()
        svc._access_token = "fake_token"
        svc._token_expires_at = 9999999999.0

        fake_resp = MagicMock()
        fake_resp.status_code = 200
        fake_resp.json.return_value = {
            "items": [{
                "id": "ev_oauth_1",
                "summary": "Зустріч у Києві",
                "start": {"dateTime": soon.strftime("%Y-%m-%dT%H:%M:%SZ")},
            }]
        }
        fake_client = MagicMock()
        fake_client.get = AsyncMock(return_value=fake_resp)

        fake_pool = MagicMock()
        fake_pool.get.return_value = fake_client

        with patch.object(GoogleCalendarService, "is_linked", return_value=True), \
             patch.object(GoogleCalendarService, "ical_url", new_callable=lambda: property(lambda self: "")), \
             patch("app.services.google_calendar_service.http_pool", fake_pool):
            ev = asyncio.run(svc.get_next_event())
            self.assertIsNotNone(ev)
            self.assertEqual(ev["id"], "ev_oauth_1")
            self.assertEqual(ev["summary"], "Зустріч у Києві")
            self.assertEqual(ev["time"], soon.astimezone(KYIV_TZ).strftime("%H:%M"))

    def test_04_sw_js_and_portal_html_dynamic_version_and_no_qrserver(self) -> None:
        r_sw = self.client.get("/sw.js")
        self.assertEqual(r_sw.status_code, 200)
        self.assertIn(settings.VERSION, r_sw.text)
        self.assertNotIn("{{APP_VERSION}}", r_sw.text)
        self.assertIn("/static/icon-192.png", r_sw.text)

        r_root = self.client.get("/")
        self.assertEqual(r_root.status_code, 200)
        self.assertNotIn("hellcatModal", r_root.text)
        self.assertNotIn("qrserver.com", r_root.text)
        self.assertIn('id="ledRingCanvas"', r_root.text)
        self.assertIn('id="queueBanner"', r_root.text)
        self.assertIn('id="otaBanner"', r_root.text)
        self.assertIn("<dialog id=\"loginModal\"", r_root.text)

        r_manifest = self.client.get("/manifest.json")
        self.assertEqual(r_manifest.status_code, 200)
        manifest = r_manifest.json()
        srcs = [ic["src"] for ic in manifest.get("icons", [])]
        self.assertIn("/static/icon-192.png", srcs)
        self.assertIn("/static/icon-512.png", srcs)


if __name__ == "__main__":
    unittest.main()
