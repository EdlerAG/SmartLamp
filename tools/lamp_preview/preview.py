"""Показує екрани лампи на комп'ютері: той самий код малювання, що й у прошивці.

    pip install ziglang pillow
    pio pkg install                     # завантажує LovyanGFX
    python tools/lamp_preview/preview.py                    # усі сцени в .pio/lamp_preview/sheet.png
    python tools/lamp_preview/preview.py climate spotify_play
    python tools/lamp_preview/preview.py bench              # що в кадрі малюється найдовше

Сцени описано в scenes.h. include/Secrets.h не копіюється й не читається.
"""
import math
import os
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from PIL import Image, ImageDraw

import covers

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
OUT = ROOT / ".pio" / "lamp_preview"
SKIP = ("esp", "sdl", "opencv", "framebuffer", "rp", "samd", "stm", "spres")


def build():
    """Збирає програму перегляду. Повертає її шлях і папку для кадрів."""
    lib = next(ROOT.glob(".pio/libdeps/*/LovyanGFX/src"), None)
    if lib is None:
        sys.exit("LovyanGFX не знайдено: виконай «pio pkg install» у корені проєкту")
    inc, obj, frames = OUT / "inc", OUT / "obj", OUT / "frames"
    shutil.rmtree(inc, ignore_errors=True)
    shutil.copytree(ROOT / "include", inc, ignore=shutil.ignore_patterns("Secrets.h"))
    obj.mkdir(parents=True, exist_ok=True)
    frames.mkdir(parents=True, exist_ok=True)

    zig = [sys.executable, "-m", "ziglang"]
    target = ["-target", "x86_64-windows-gnu"] if os.name == "nt" else []
    flags = [*target, "-O2", "-w", "-DARDUINO=10800", "-DLGFX_USE_V1",
             f"-I{HERE / 'stub'}", f"-I{inc}", f"-I{HERE}", f"-I{lib}"]

    def compile_one(src):
        out = obj / (str(src.relative_to(lib)).replace("\\", "_").replace("/", "_") + ".o")
        if not out.exists():
            cc = ["cc"] if src.suffix == ".c" else ["c++", "-std=c++17"]
            subprocess.run([*zig, *cc, *flags, "-c", str(src), "-o", str(out)], check=True)
        return str(out)

    sources = [p for p in (lib / "lgfx").rglob("*") if p.suffix in (".c", ".cpp")
               and not (p.parent.parts[-2:-1] == ("platforms",) and p.parent.name.startswith(SKIP))
               and not any(a == "platforms" and b.startswith(SKIP) for a, b in zip(p.parts, p.parts[1:]))]
    with ThreadPoolExecutor(8) as pool:
        objects = list(pool.map(compile_one, sources))

    exe = OUT / ("preview.exe" if os.name == "nt" else "preview")
    subprocess.run([*zig, "c++", "-std=c++17", *flags, str(HERE / "main.cpp"), *objects, "-o", str(exe)], check=True)
    for old in frames.glob("*.ppm"):
        old.unlink()
    covers.write_all(frames)
    return exe, frames


def main():
    exe, frames = build()
    if sys.argv[1:] == ["bench"]:
        subprocess.run([str(exe), str(frames), "bench"], check=True, cwd=HERE)
        return
    subprocess.run([str(exe), str(frames)], check=True, cwd=HERE)

    names = sys.argv[1:] or sorted(p.stem for p in frames.glob("*.ppm"))
    size, pad, cols = 360, 16, min(4, len(names))
    sheet = Image.new("RGB", (cols * (size + pad) + pad, math.ceil(len(names) / cols) * (size + pad + 18) + pad), (118, 116, 114))
    draw = ImageDraw.Draw(sheet)
    mask = Image.new("L", (size * 4, size * 4), 0)
    ImageDraw.Draw(mask).ellipse((0, 0, size * 4 - 1, size * 4 - 1), fill=255)
    mask = mask.resize((size, size), Image.LANCZOS)
    for i, name in enumerate(names):
        x, y = pad + i % cols * (size + pad), pad + i // cols * (size + pad + 18)
        sheet.paste(Image.open(frames / f"{name}.ppm").resize((size, size), Image.LANCZOS), (x, y), mask)
        draw.text((x + 4, y + size + 3), name, fill="white")
    sheet.save(OUT / "sheet.png")
    print(OUT / "sheet.png")


if __name__ == "__main__":
    main()
