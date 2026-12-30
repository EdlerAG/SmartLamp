"""Чи повертається лампа на попередню прошивку, коли нова падає або не бачить сервера (boot_guard.cpp)."""
import os
import shutil
import subprocess
import sys

import pytest

pytest.importorskip("ziglang")

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))


def test_falling_firmware_gives_way_to_previous(tmp_path):
    include = tmp_path / "include"
    shutil.copytree(os.path.join(ROOT, "include"), include, ignore=shutil.ignore_patterns("Secrets.h"))
    (include / "cloud" / "StandaloneOta.h").write_text("#pragma once\n")
    for name in ("Preferences.h", "esp_ota_ops.h", "esp_system.h"):       # усе потрібне оголошено в boot_guard.cpp
        (include / name).write_text("#pragma once\n")
    exe = tmp_path / ("guard.exe" if os.name == "nt" else "guard")
    target = ["-target", "x86_64-windows-gnu"] if os.name == "nt" else []
    subprocess.run([sys.executable, "-m", "ziglang", "c++", *target, "-std=c++17", "-O1", "-w",
                    f"-I{os.path.join(ROOT, 'tools', 'lamp_preview', 'stub')}", f"-I{include}",
                    os.path.join(HERE, "boot_guard.cpp"), "-o", str(exe)], check=True)
    result = subprocess.run([str(exe)], capture_output=True, text=True, encoding="utf-8")
    assert result.returncode == 0, result.stdout
