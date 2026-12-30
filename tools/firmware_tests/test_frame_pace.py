"""Плавна яскравість і нерухомий екран (frame_pace.cpp), потужність Wi-Fi (radio_power.cpp), клімат кімнати (room_climate.cpp)."""
import os
import subprocess
import sys

import pytest

pytest.importorskip("ziglang")

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))


@pytest.mark.parametrize("name", ["frame_pace", "radio_power", "room_climate"])
def test_small_rules(tmp_path, name):
    exe = tmp_path / (f"{name}.exe" if os.name == "nt" else name)
    target = ["-target", "x86_64-windows-gnu"] if os.name == "nt" else []
    subprocess.run([sys.executable, "-m", "ziglang", "c++", *target, "-std=c++17", "-O1", "-w", f"-I{os.path.join(ROOT, 'include')}",
                    os.path.join(HERE, f"{name}.cpp"), "-o", str(exe)], check=True)
    result = subprocess.run([str(exe)], capture_output=True, text=True, encoding="utf-8", timeout=30)
    assert result.returncode == 0, result.stdout
