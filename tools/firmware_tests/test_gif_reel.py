"""Гіфка від сервера до екрана: сервер пакує кадри в JPEG, лампа їх розпаковує (gif_reel.cpp)."""
import os
import shutil
import subprocess
import sys

import pytest

pytest.importorskip("ziglang")
np = pytest.importorskip("numpy")

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
LIBS = os.path.join(ROOT, ".pio", "libdeps", "esp32-s3-devkitc-1", "LovyanGFX", "src")


@pytest.mark.skipif(not os.path.isdir(LIBS), reason="LovyanGFX не завантажено: pio pkg install")
def test_gif_reel(tmp_path):
    sys.path.insert(0, os.path.join(ROOT, "oracle_server"))
    from app.services import mbx

    y, x = np.mgrid[:240, :240]
    clip = [np.stack([128 + 100 * np.sin((x + i * 20) / 30), 128 + 100 * np.cos((y - i * 20) / 25), (x + y) / 2], -1).astype(np.uint8)
            for i in range(7)]
    clip.insert(3, clip[2])                                         # такий самий кадр двічі
    first = mbx.pack_jpeg(clip, 80, (1, 2, 3))
    (tmp_path / "a.mbx").write_bytes(first)
    (tmp_path / "b.mbx").write_bytes(mbx.pack_jpeg([255 - c for c in clip[:2]], 50, (1, 2, 3)))
    (tmp_path / "a.rgb").write_bytes(b"".join(a.tobytes() for a in mbx.arrays(first)))

    include = tmp_path / "include"
    shutil.copytree(os.path.join(ROOT, "include"), include, ignore=shutil.ignore_patterns("Secrets.h"))
    zig = [sys.executable, "-m", "ziglang"]
    target = ["-target", "x86_64-windows-gnu"] if os.name == "nt" else []
    obj, exe = str(tmp_path / "jpg.o"), str(tmp_path / ("reel.exe" if os.name == "nt" else "reel"))
    subprocess.run([*zig, "cc", *target, "-O1", "-w", "-c", os.path.join(LIBS, "lgfx", "utility", "lgfx_tjpgd.c"), "-o", obj], check=True)
    subprocess.run([*zig, "c++", *target, "-std=c++17", "-O1", "-w", f"-I{os.path.join(ROOT, 'tools', 'lamp_preview', 'stub')}",
                    f"-I{include}", f"-I{LIBS}", os.path.join(HERE, "gif_reel.cpp"), obj, "-o", exe], check=True)
    result = subprocess.run([exe, str(tmp_path / "a.mbx"), str(tmp_path / "b.mbx"), str(tmp_path / "a.rgb")],
                            capture_output=True, text=True, encoding="utf-8")
    assert result.returncode == 0, result.stdout
