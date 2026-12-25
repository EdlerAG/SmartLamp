"""Плавна яскравість і нерухомий екран, який не передають удруге (frame_pace.cpp)."""
import os
import subprocess
import sys

import pytest

pytest.importorskip("ziglang")

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))


def test_frame_pace(tmp_path):
    exe = tmp_path / ("pace.exe" if os.name == "nt" else "pace")
    target = ["-target", "x86_64-windows-gnu"] if os.name == "nt" else []
    subprocess.run([sys.executable, "-m", "ziglang", "c++", *target, "-std=c++17", "-O1", "-w", f"-I{os.path.join(ROOT, 'include')}",
                    os.path.join(HERE, "frame_pace.cpp"), "-o", str(exe)], check=True)
    result = subprocess.run([str(exe)], capture_output=True, text=True, encoding="utf-8", timeout=30)
    assert result.returncode == 0, result.stdout
