"""Журнал запусків лампи й повнота її звіту (boot_journal.cpp)."""
import json
import os
import shutil
import subprocess
import sys

import pytest

pytest.importorskip("ziglang")

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))


def test_boot_journal_and_status(tmp_path):
    include = tmp_path / "include"
    shutil.copytree(os.path.join(ROOT, "include"), include, ignore=shutil.ignore_patterns("Secrets.h"))
    exe = tmp_path / ("journal.exe" if os.name == "nt" else "journal")
    target = ["-target", "x86_64-windows-gnu"] if os.name == "nt" else []
    subprocess.run([sys.executable, "-m", "ziglang", "c++", *target, "-std=c++17", "-O1", "-w",
                    f"-I{os.path.join(ROOT, 'tools', 'lamp_preview', 'stub')}", f"-I{include}",
                    os.path.join(HERE, "boot_journal.cpp"), "-o", str(exe)], check=True)
    result = subprocess.run([str(exe)], capture_output=True, text=True, encoding="utf-8")
    assert result.returncode == 0, result.stdout
    status = json.loads(result.stdout.strip().splitlines()[-1])
    assert status["boots"].startswith("C4") and status["mus_fps"] == 30 and status["f_gap"] == 65535
