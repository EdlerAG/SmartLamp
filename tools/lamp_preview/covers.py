"""Вигадані обкладинки для сцен Spotify: яскрава, майже біла, темна й контрастна."""
import math

from PIL import Image, ImageDraw, ImageFilter

SIZE = 480


def _gradient(top, bottom):
    img = Image.new("RGB", (SIZE, SIZE))
    draw = ImageDraw.Draw(img)
    for y in range(SIZE):
        t = y / SIZE
        draw.line((0, y, SIZE, y), fill=tuple(int(a + (b - a) * t) for a, b in zip(top, bottom)))
    return img


def sunset():
    img = _gradient((250, 176, 96), (120, 40, 96))
    draw = ImageDraw.Draw(img)
    draw.ellipse((150, 110, 330, 290), fill=(255, 232, 170))
    for i in range(9):
        draw.rectangle((0, 300 + i * 20, SIZE, 304 + i * 22), fill=(70 + i * 4, 28, 78))
    draw.polygon([(0, 330), (120, 230), (210, 330)], fill=(64, 22, 60))
    draw.polygon([(270, 330), (400, 200), (SIZE, 330)], fill=(52, 18, 54))
    return img


def paper():
    img = Image.new("RGB", (SIZE, SIZE), (240, 236, 226))
    draw = ImageDraw.Draw(img)
    draw.rectangle((90, 90, 300, 300), fill=(214, 60, 44))
    draw.ellipse((210, 210, 390, 390), fill=(28, 62, 120))
    draw.line((60, 430, 420, 430), fill=(40, 38, 36), width=6)
    return img


def night():
    img = _gradient((10, 14, 34), (22, 30, 60))
    glow = Image.new("RGB", (SIZE, SIZE))
    ImageDraw.Draw(glow).ellipse((250, 60, 390, 200), fill=(120, 140, 200))
    img = Image.blend(img, glow.filter(ImageFilter.GaussianBlur(50)), 0.35)
    draw = ImageDraw.Draw(img)
    draw.ellipse((280, 90, 360, 170), fill=(226, 230, 246))
    for i in range(70):
        x, y = (i * 137) % SIZE, (i * 89) % 330
        draw.point((x, y), fill=(200, 206, 230))
    return img


def poster():
    img = Image.new("RGB", (SIZE, SIZE), (18, 120, 116))
    draw = ImageDraw.Draw(img)
    for i in range(24):
        a = i / 24 * 2 * math.pi
        draw.polygon([(240, 240), (240 + 400 * math.cos(a), 240 + 400 * math.sin(a)),
                      (240 + 400 * math.cos(a + 0.13), 240 + 400 * math.sin(a + 0.13))], fill=(14, 96, 100))
    draw.ellipse((130, 100, 350, 380), fill=(242, 190, 150))
    draw.pieslice((110, 70, 370, 330), 180, 360, fill=(200, 44, 60))
    draw.ellipse((185, 220, 215, 245), fill=(24, 22, 26))
    draw.ellipse((265, 220, 295, 245), fill=(24, 22, 26))
    draw.arc((195, 260, 285, 330), 20, 160, fill=(150, 40, 50), width=9)
    return img


def rgb565(img):
    """Той самий формат, що й у відповіді сервера /api/v5/spotify/cover.rgb565"""
    bayer = (0, 8, 2, 10, 12, 4, 14, 6, 3, 11, 1, 9, 15, 7, 13, 5)
    out = bytearray()
    small = img.resize((240, 240), Image.LANCZOS)
    for i, (r, g, b) in enumerate(small.getdata()):
        n = bayer[(i // 240 % 4) * 4 + i % 240 % 4]
        v = (min(255, r + n // 2) >> 3) << 11 | (min(255, g + n // 4) >> 2) << 5 | min(255, b + n // 2) >> 3
        out += v.to_bytes(2, "big")
    return bytes(out)


COVERS = {"sunset": sunset, "paper": paper, "night": night, "poster": poster}


def write_all(folder):
    for name, draw in COVERS.items():
        (folder / f"{name}.cover").write_bytes(rgb565(draw()))
