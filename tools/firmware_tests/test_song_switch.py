"""Чи змінюється пісня на лампі цілою: назва, платівка, обкладинка й кольори одним кроком (song_switch.cpp)."""
import os
import shutil
import subprocess
import sys

import pytest

pytest.importorskip("ziglang")

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))


def test_song_changes_as_a_whole(tmp_path):
    include = tmp_path / "include"
    shutil.copytree(os.path.join(ROOT, "include"), include, ignore=shutil.ignore_patterns("Secrets.h"))
    exe = tmp_path / ("switch.exe" if os.name == "nt" else "switch")
    target = ["-target", "x86_64-windows-gnu"] if os.name == "nt" else []
    subprocess.run([sys.executable, "-m", "ziglang", "c++", *target, "-std=c++17", "-O1", "-w",
                    f"-I{os.path.join(ROOT, 'tools', 'lamp_preview', 'stub')}", f"-I{include}",
                    os.path.join(HERE, "song_switch.cpp"), "-o", str(exe)], check=True)
    result = subprocess.run([str(exe)], capture_output=True, text=True, encoding="utf-8")
    assert result.returncode == 0, result.stdout
