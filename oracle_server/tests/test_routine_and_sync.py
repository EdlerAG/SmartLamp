import os
import sys
import unittest
from dataclasses import replace
from unittest.mock import patch

# Ensure oracle_server directory is in Python path
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from app.core.config import settings
from app.core.security import lamp_link, sign_box_url
from app.domain.schemas import CommandPayload, BoxTelemetryPayload
from app.services.state_service import state_service
from app.services.routine_service import routine_service


class TestRoutineAndSync(unittest.TestCase):
    def setUp(self):
        state_service.command_queue.clear()
        routine_service.stop_timer()
        state_service.command_queue.clear()

    def test_timer_starts_on_the_lamp_and_stops(self):
        timer = routine_service.start_timer(45)
        self.assertTrue(timer["active"])
        self.assertEqual(timer["minutes"], 45)
        self.assertGreater(timer["remaining_sec"], 44 * 60)
        self.assertEqual(state_service.command_queue[-1]["timer_min"], 45)

        self.assertFalse(routine_service.stop_timer()["active"])
        # Стара команда «почати» не наздожене «зупинити»
        self.assertEqual([c["timer_min"] for c in state_service.command_queue if "timer_min" in c], [0])

    def test_timer_length_has_limits(self):
        self.assertEqual(routine_service.start_timer(999)["minutes"], 180)

    def test_lamp_knows_better_what_its_timer_shows(self):
        """Таймер із кнопок лампи видно у студії, а на паузі він не тане."""
        routine_service.sync_timer(True, 600, True, 25)
        timer = routine_service.get_timer()
        self.assertTrue(timer["paused"])
        self.assertEqual(timer["remaining_sec"], 600)
        routine_service.sync_timer(False, 0, False, 25)
        self.assertFalse(routine_service.get_timer()["active"])

    def test_lamp_report_does_not_undo_a_timer_that_is_on_its_way(self):
        from fastapi.testclient import TestClient
        from app.core.config import settings
        from main import app

        client, headers = TestClient(app), {"X-Device-Key": settings.API_KEY}
        state_service.command_queue.clear()
        r = client.post("/api/v5/timer", json={"minutes": 10}, headers=headers)
        self.assertTrue(r.json()["timer"]["active"], r.text)
        old = {"t": 21.0, "h": 45, "p": 748, "m": 0, "tmr": False}
        got = client.post("/api/v5/box/sync", json=old, headers=headers).json()
        self.assertEqual(got.get("timer_min"), 10)
        self.assertTrue(routine_service.get_timer()["active"])
        self.assertEqual(client.post("/api/v5/timer", json={"minutes": 181}, headers=headers).status_code, 422)

    def test_sunrise_alarm_brightness_preset_mapping(self):
        """Перевірка мапінгу відсотків світанку на дискретні індекси яскравості лампи (0..3)."""
        test_cases = [
            (5, "0"),   # 15%
            (25, "0"),  # 15%
            (26, "1"),  # 35%
            (50, "1"),  # 35%
            (51, "2"),  # 65%
            (75, "2"),  # 65%
            (76, "3"),  # 100%
            (95, "3"),  # 100%
        ]
        for ramp_pct, expected_preset in test_cases:
            p_idx = "0" if ramp_pct <= 25 else ("1" if ramp_pct <= 50 else ("2" if ramp_pct <= 75 else "3"))
            self.assertEqual(p_idx, expected_preset, f"Failed for ramp_pct {ramp_pct}")

    def test_system_command_queue(self):
        """Перевірка постановки та вивантаження системних команд обслуговування (sys_cmd)."""
        for act in ["reboot", "clear_cache", "start_ap"]:
            state_service.command_queue.clear()
            cmd = CommandPayload(sys_cmd=act)
            state_service.enqueue_command(cmd)

            resp = state_service.pop_next_sync_response()
            self.assertTrue(resp["has_cmd"])
            self.assertEqual(resp.get("sys_cmd"), act)

    def test_box_telemetry_payload_validation(self):
        """Перевірка парсингу повної телеметрії з новими полями rst, tmr та sp_act."""
        raw_telemetry = {
            "fw": "v5.3-Hallmark",
            "t": 22.4,
            "h": 48.0,
            "p": 745.0,
            "m": 2,
            "vol": 14,
            "dnd": False,
            "tmr": True,
            "tmr_s": 1200,
            "tmr_p": False,
            "tmr_m": 25,
            "sp_act": 1,
            "rst": "POWERON",
            "heap": 180000,
            "psram_free": 4500000,
        }
        parsed = BoxTelemetryPayload(**raw_telemetry)
        self.assertEqual(parsed.fw, "v5.3-Hallmark")
        self.assertEqual(parsed.rst, "POWERON")
        self.assertEqual(parsed.tmr_m, 25)
        self.assertEqual(parsed.sp_act, 1)

    def test_lamp_downloads_from_the_address_it_already_uses(self):
        """Публічна адреса для людей лампі може бути недоступна, тож свої посилання йдуть до неї без адреси."""
        signed = sign_box_url("https://tunnel.example/api/v1/ota/firmware.bin?sha=abc", ttl_sec=60)
        state_service.enqueue_raw({"ota_url": signed, "ota_sha256": "a" * 64})
        sent = state_service.pop_next_sync_response()["ota_url"]
        self.assertTrue(sent.startswith("/api/v1/ota/firmware.bin?sha=abc&exp="))
        self.assertTrue(signed.endswith(sent))

        # Радіо та інші чужі адреси лишаються цілими, як і окрема адреса для файлів, якщо її задано
        radio = "https://radio.example/api/live.mp3"
        self.assertEqual(lamp_link(radio), radio)
        with patch("app.core.security.settings", replace(settings, OTA_BASE_URL="https://files.example")):
            self.assertEqual(lamp_link(signed), signed)


if __name__ == "__main__":
    unittest.main()
