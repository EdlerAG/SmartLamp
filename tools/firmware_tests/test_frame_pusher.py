"""Передача кадрів другим ядром: без рваних кадрів і без нескінченного чекання (frame_pusher.cpp)."""
import os
import shutil
import subprocess
import sys

import pytest

pytest.importorskip("ziglang")

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))


def test_frame_pusher(tmp_path):
    # Екран, шрифти й FreeRTOS підмінено в самому тесті, тож справжні заголовки замінюємо порожніми
    for name in ("ui/DisplayDriver.h", "ui/Gfx.h", "freertos/FreeRTOS.h", "freertos/semphr.h", "freertos/task.h"):
        path = tmp_path / "stub" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("#pragma once\n", encoding="utf-8")
    shutil.copy(os.path.join(ROOT, "include", "ui", "FramePusher.h"), tmp_path / "stub" / "ui" / "FramePusher.h")
    exe = tmp_path / ("pusher.exe" if os.name == "nt" else "pusher")
    target = ["-target", "x86_64-windows-gnu"] if os.name == "nt" else ["-pthread"]
    subprocess.run([sys.executable, "-m", "ziglang", "c++", *target, "-std=c++17", "-O1", "-w", f"-I{tmp_path / 'stub'}",
                    os.path.join(HERE, "frame_pusher.cpp"), "-o", str(exe)], check=True)
    result = subprocess.run([str(exe)], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert result.returncode == 0, result.stdout
