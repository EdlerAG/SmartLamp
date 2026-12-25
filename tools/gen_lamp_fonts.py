"""Генератор згладжених (VLW, 8-біт альфа) шрифтів для екрана лампи.

Запуск з кореня репозиторію (потрібен лише Pillow):
    python tools/gen_lamp_fonts.py

Результат: include/ui/LampFontData.h. Щоб спробувати інший шрифт, достатньо передати
--text/--digits зі шляхами до змінних TTF: код екранів міняти не треба.
"""
import argparse
import struct
from pathlib import Path

from PIL import ImageFont

FONTS = Path(__file__).resolve().parent / "fonts"

TEXT_CHARS = (
    [chr(c) for c in range(0x20, 0x7F)]
    + list("«»°·№–—‘’“”„•…−×←↑→↓♥☺♪")
    + [chr(c) for c in range(0x00C0, 0x0180)]          # é, ö, ß, ł, ş … у назвах треків
    + [chr(c) for c in range(0x0400, 0x0460)]
    + ["Ґ", "ґ"]
)
DIGIT_CHARS = list("0123456789:.,-−+%° ")

TEXT = FONTS / "Onest.ttf"
DIGITS = FONTS / "Onest.ttf"
CLOCK = FONTS / "Onest.ttf"
WEIGHTS = "500,500,600,600,500"
SIZES = "14,17,21,25,68"


def load(path, size, weight=None):
    font = ImageFont.truetype(str(path), size, layout_engine=ImageFont.Layout.BASIC)
    if weight:
        axes = font.get_variation_axes()
        font.set_variation_by_axes([
            weight if a["maximum"] >= 700 else a["default"] for a in axes
        ])
    return font


def build_vlw(font, chars, size, tabular=False, fallback=None, track=0):
    ascent, descent = font.getmetrics()
    missing = font.getmask("\uFFFF").getbbox(), bytes(font.getmask("\uFFFF"))
    glyphs = []
    digit_w = max(round(font.getlength(d)) for d in "0123456789")
    for ch in sorted(set(chars), key=ord):
        src = font
        mask, (ox, oy) = font.getmask2(ch, mode="L", anchor="ls")
        if fallback and ch != " " and (mask.getbbox(), bytes(mask)) == missing:
            src = fallback                              # ☺ і ♪ беремо із символьного шрифту
            mask, (ox, oy) = src.getmask2(ch, mode="L", anchor="ls")
        if ch == "−" and (mask.getbbox(), bytes(mask)) == missing:
            ch_src = "–"                                # немає мінуса: малюємо його з тире
            mask, (ox, oy) = font.getmask2(ch_src, mode="L", anchor="ls")
        else:
            ch_src = ch
        w, h = mask.size
        data = bytes(mask)
        if ch != " " and (mask.getbbox(), data) == missing:
            continue
        adv = round(src.getlength(ch_src))
        if tabular is True and ch.isdigit():                    # цифри не «стрибають» щосекунди
            ox += (digit_w - adv) // 2
            adv = digit_w
        if tabular == "clock":                          # великі цифри: щільніше, вузька «1» без дірок довкола
            adv += track
        if ch == " ":
            w = h = 0
            data = b""
        glyphs.append((ord(ch), h, w, adv, -oy, ox, data))
    head = struct.pack(">6i", len(glyphs), 11, size, 0, ascent, descent)
    table = b"".join(struct.pack(">7i", g[0], g[1], g[2], g[3], g[4], g[5], 0) for g in glyphs)
    return head + table + b"".join(g[6] for g in glyphs), len(glyphs)


def emit(name, blob):
    rows = (",".join(map(str, blob[i:i + 40])) for i in range(0, len(blob), 40))
    return f"static const uint8_t {name}[{len(blob)}] PROGMEM = {{\n" + ",\n".join(rows) + "\n};\n"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--text", default=TEXT)
    ap.add_argument("--digits", default=DIGITS)
    ap.add_argument("--clock", default=CLOCK)
    ap.add_argument("--track", type=int, default=-2)
    ap.add_argument("--symbols", default="C:/Windows/Fonts/seguisym.ttf")
    ap.add_argument("--weights", default=WEIGHTS, help="підпис,текст,заголовок,показник,час")
    ap.add_argument("--sizes", default=SIZES)
    ap.add_argument("--out", default="include/ui/LampFontData.h")
    a = ap.parse_args()
    wght = [int(x) for x in a.weights.split(",")]
    size = [int(x) for x in a.sizes.split(",")]
    plan = [
        ("LAMP_FONT_SMALL", a.text, TEXT_CHARS, False),
        ("LAMP_FONT_BODY", a.text, TEXT_CHARS, False),
        ("LAMP_FONT_TITLE", a.text, TEXT_CHARS, False),
        ("LAMP_FONT_METRIC", a.digits, DIGIT_CHARS, True),
        ("LAMP_FONT_CLOCK", a.clock, DIGIT_CHARS, "clock"),
    ]
    out = ["#pragma once", "#include <Arduino.h>", "",
           "// Згенеровано tools/gen_lamp_fonts.py, вручну не редагувати.", ""]
    for (name, path, chars, tab), px, w in zip(plan, size, wght):
        symbols = load(a.symbols, px) if chars is TEXT_CHARS and Path(a.symbols).exists() else None
        blob, n = build_vlw(load(path, px, w), chars, px, tab, symbols, a.track)
        print(f"{name}: {n} glyphs, {len(blob)} bytes")
        out.append(emit(name, blob))
    Path(a.out).write_text("\n".join(out), encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
