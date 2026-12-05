import asyncio
import os
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, patch

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from app.core.config import settings
from app.services.audio_service import AudioService


class Wave4AudioPipelineTests(unittest.TestCase):
    def setUp(self) -> None:
        self.svc = AudioService()

    def test_01_ram_ring_uses_8_distinct_lru_slots(self) -> None:
        seen = []
        for _ in range(8):
            fname, _ = self.svc._next_ram_slot_path("tts", "mp3")
            seen.append(fname)
        self.assertEqual(len(set(seen)), 8)
        self.assertEqual(seen, [f"tts_{i}.mp3" for i in range(8)])

        # 9th & 10th calls wrap cleanly in strict LRU order without repeating slot 0 twice
        next_two = [
            self.svc._next_ram_slot_path("tts", "mp3")[0],
            self.svc._next_ram_slot_path("tts", "mp3")[0],
        ]
        self.assertEqual(next_two, ["tts_0.mp3", "tts_1.mp3"])

    def test_02_transcode_ogg_to_mp3_success(self) -> None:
        fake_mp3 = b"ID3" + (b"\x00" * 400)
        completed = subprocess.CompletedProcess(
            args=["ffmpeg"], returncode=0, stdout=fake_mp3, stderr=b""
        )
        with patch("app.services.audio_service.shutil.which", return_value="/usr/bin/ffmpeg"), \
             patch("app.services.audio_service.subprocess.run", return_value=completed) as run_mock:
            out_bytes, out_ext = self.svc._transcode_ogg_to_mp3_sync(b"OggS_payload_data", "ogg")
            self.assertEqual(out_ext, "mp3")
            self.assertEqual(out_bytes, fake_mp3)
            cmd = run_mock.call_args[0][0]
            self.assertIn("-ac", cmd)
            self.assertIn("1", cmd)
            self.assertIn("44100", cmd)
            self.assertIn("loudnorm=I=-16:TP=-1.5:LRA=11", cmd)

    def test_03_transcode_ogg_fallback_when_ffmpeg_missing_or_fails(self) -> None:
        raw = b"OggS_original"
        with patch("app.services.audio_service.shutil.which", return_value=None):
            out_bytes, out_ext = self.svc._transcode_ogg_to_mp3_sync(raw, "ogg")
            self.assertEqual((out_bytes, out_ext), (raw, "ogg"))

        failed = subprocess.CompletedProcess(args=["ffmpeg"], returncode=1, stdout=b"", stderr=b"err")
        with patch("app.services.audio_service.shutil.which", return_value="/usr/bin/ffmpeg"), \
             patch("app.services.audio_service.subprocess.run", return_value=failed):
            out_bytes, out_ext = self.svc._transcode_ogg_to_mp3_sync(raw, "ogg")
            self.assertEqual((out_bytes, out_ext), (raw, "ogg"))

    def test_04_write_bytes_sync_is_atomic_without_tmp_leftover(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            target = os.path.join(tmpdir, "sample.mp3")
            self.svc._write_bytes_sync(target, b"hello_mp3")
            self.assertTrue(os.path.exists(target))
            self.assertFalse(os.path.exists(target + ".tmp"))
            with open(target, "rb") as f:
                self.assertEqual(f.read(), b"hello_mp3")

    def test_05_speak_text_handles_edge_tts_failure_cleanly(self) -> None:
        class FailingCommunicate:
            def __init__(self, text: str, voice: str) -> None:
                self.text = text
                self.voice = voice

            async def save(self, path: str) -> None:
                with open(path, "wb") as f:
                    f.write(b"partial")
                raise RuntimeError("Edge-TTS websocket down")

        fake_edge = MagicMock()
        fake_edge.Communicate = FailingCommunicate

        with tempfile.TemporaryDirectory() as tmpdir:
            out_path = os.path.join(tmpdir, "tts_0.mp3")
            with patch.object(AudioService, "get_configured_tts_provider", return_value="edge"), \
                 patch.object(AudioService, "_next_ram_slot_path", return_value=("tts_0.mp3", out_path)), \
                 patch.dict(sys.modules, {"edge_tts": fake_edge}):
                res = asyncio.run(self.svc.speak_text("Привіт сонечко", enqueue=False))
                self.assertFalse(res["ok"])
                self.assertIn("TTS unavailable", res["error"])
                self.assertEqual(os.listdir(tmpdir), [])


if __name__ == "__main__":
    unittest.main()
