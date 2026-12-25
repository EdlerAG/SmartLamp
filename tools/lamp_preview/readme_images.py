"""Картинки для README: справжні екрани лампи, намальовані кодом прошивки.

    python tools/lamp_preview/readme_images.py      # docs/img: hero, screens, first-run, music
"""
import subprocess

from PIL import Image, ImageDraw, ImageFilter, ImageFont

import preview

IMG = preview.ROOT / "docs" / "img"
FONT = preview.ROOT / "tools" / "fonts" / "Onest.ttf"
NIGHT, CREAM, SAND, AMBER = (27, 23, 20), (250, 244, 234), (195, 182, 166), (238, 196, 143)


def font(size, weight):
    f = ImageFont.truetype(str(FONT), size)
    f.set_variation_by_axes([weight])
    return f


def card(width, height, radius=36, glow=()):
    """Темна картка із заокругленими кутами: однаково гарна на світлій і темній темі GitHub."""
    base = Image.new("RGB", (width, height), NIGHT)
    for x, y, r, colour in glow:
        light = Image.new("L", (width, height), 0)
        ImageDraw.Draw(light).ellipse((x - r, y - r, x + r, y + r), fill=150)
        base.paste(Image.new("RGB", (width, height), colour), (0, 0), light.filter(ImageFilter.GaussianBlur(r // 2)))
    mask = Image.new("L", (width * 2, height * 2), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, width * 2 - 1, height * 2 - 1), radius * 2, fill=255)
    return base, mask.resize((width, height), Image.LANCZOS)


def lamp(frame, size, rim=7):
    """Екран у чорному обідку, як на лампі."""
    full = size + rim * 2
    out = Image.new("RGBA", (full * 2, full * 2))
    ImageDraw.Draw(out).ellipse((0, 0, full * 2 - 1, full * 2 - 1), fill=(58, 50, 43, 255))
    ImageDraw.Draw(out).ellipse((3, 3, full * 2 - 4, full * 2 - 4), fill=(8, 7, 6, 255))
    out = out.resize((full, full), Image.LANCZOS)
    mask = Image.new("L", (size * 4, size * 4), 0)
    ImageDraw.Draw(mask).ellipse((0, 0, size * 4 - 1, size * 4 - 1), fill=255)
    out.paste(frame.resize((size, size), Image.LANCZOS), (rim, rim), mask.resize((size, size), Image.LANCZOS))
    return out


def finish(base, mask, name):
    base = base.convert("RGBA")
    base.putalpha(mask)
    base.save(IMG / name, optimize=True)


def hero(frame):
    base, mask = card(1600, 640, glow=((1010, 330, 330, (110, 58, 30)), (1420, 420, 240, (70, 34, 66))))
    draw = ImageDraw.Draw(base)
    draw.text((90, 214), "MagicBox", font=font(104, 650), fill=CREAM)
    draw.text((96, 350), "Лампа з круглим екраном:\nмузика, світло, погода в кімнаті\nй теплі повідомлення", font=font(33, 420), fill=SAND, spacing=14)
    for name, size, x, y in (("climate", 300, 712, 40), ("wiz1_sound", 230, 760, 372), ("sunset_2vinyl", 420, 996, 108), ("telegram", 224, 1338, 384), ("timer_run", 176, 1402, 34)):
        picture = lamp(frame(name), size, max(6, size // 42))
        base.paste(picture, (x, y), picture)
    finish(base, mask, "hero.png")


def row(frame, items, name, size=250):
    gap, label = 34, 62
    width = len(items) * (size + 14) + (len(items) + 1) * gap
    base, mask = card(width, size + 14 + gap + label + 14, radius=28)
    draw = ImageDraw.Draw(base)
    for i, (scene, text) in enumerate(items):
        x = gap + i * (size + 14 + gap)
        picture = lamp(frame(scene), size)
        base.paste(picture, (x, gap), picture)
        draw.text((x + (size + 14) / 2, gap + size + 14 + 34), text, font=font(24, 480), fill=CREAM, anchor="mm")
    finish(base, mask, name)


def music(frame, frames):
    """Гіфка: обкладинка нової пісні розкривається й лягає на платівку."""
    names = sorted(p.stem for p in frames.glob("film_*.ppm"))
    shots = []
    for name in names:
        shot = Image.new("RGB", (334, 334), NIGHT)
        picture = lamp(frame(name), 306)
        shot.paste(picture, (7, 7), picture)
        shots.append(shot)
    corners = Image.new("L", (334, 334), 0)
    ImageDraw.Draw(corners).rounded_rectangle((0, 0, 333, 333), 28, fill=255)
    out = []
    for shot in shots:
        image = shot.quantize(160, dither=Image.Dither.NONE)
        image.paste(255, mask=corners.point(lambda v: 255 - v))
        out.append(image)
    out[0].save(IMG / "music.gif", save_all=True, append_images=out[1:], duration=70, loop=0, transparency=255, disposal=1)


def main():
    exe, frames = preview.build()
    for mode in ([], ["film"]):
        subprocess.run([str(exe), str(frames), *mode], check=True, cwd=preview.HERE)
    IMG.mkdir(parents=True, exist_ok=True)

    def frame(name):
        return Image.open(frames / f"{name}.ppm").convert("RGB")

    hero(frame)
    row(frame, (("climate", "Годинник і клімат"), ("sunset_3cover", "Обкладинка пісні"), ("paper_2vinyl", "Платівка"),
                ("telegram", "Повідомлення"), ("timer_run", "Таймер")), "screens.png")
    row(frame, (("wiz1_sound", "1. Звук"), ("wiz2_wifi", "2. Wi-Fi через QR"), ("wiz3_bot", "3. Telegram"),
                ("wiz5_check", "4. За бажанням"), ("wiz6_done", "Готово")), "first-run.png")
    music(frame, frames)
    for p in sorted(IMG.iterdir()):
        print(p.name, p.stat().st_size // 1024, "KB")


if __name__ == "__main__":
    main()
