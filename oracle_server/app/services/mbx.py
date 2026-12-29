"""Файл картинки чи гіфки для лампи, .mbx. Спільний заголовок на 16 байтів, далі кадри 240×240.

MBX5: кадри без стиснення (RGB565, по 115 200 байтів). Так зберігаються фото й так читають гіфки прошивки до v8.4.9.
MBX6: кадри в JPEG. Після заголовка таблиця: звідки починається кадр і скільки в ньому байтів. Однакові сусідні
кадри вказують на ті самі байти. Уся гіфка займає стільки, скільки раніше дванадцять кадрів, і влазить у пам'ять лампи.
"""
from __future__ import annotations

import io
import struct
import zlib
from typing import Iterator, List, Sequence, Tuple

SIZE = 240
FRAME_BYTES = SIZE * SIZE * 2
HEAD = struct.Struct("<4sBBBBBBBBI")  # назва, версія, кадрів, кадрів/с, крок у мс (лише MBX6), колір, 0, CRC32 решти файлу
SPAN = struct.Struct("<II")

MAX_FRAMES = 150        # у заголовку на кількість один байт
MAX_BYTES = 1_450_000   # лампа тримає гіфку і в пам'яті, і на диску 3,4 МБ поруч із попередньою
V5_MAX_FRAMES = 18

Color = Tuple[int, int, int]


def _pack(magic: bytes, frames: int, step_ms: int, ambi: Color, body: bytes) -> bytes:
    version = magic[3] - ord("0")
    fps = max(1, min(30, round(1000 / step_ms)))
    return HEAD.pack(magic, version, frames, fps, step_ms if version >= 6 else 0, *ambi, 0, zlib.crc32(body) & 0xFFFFFFFF) + body


def pack_raw(frames: Sequence[bytes], step_ms: int, ambi: Color) -> bytes:
    return _pack(b"MBX5", len(frames), step_ms, ambi, b"".join(frames))


def _jpeg(arr, quality: int) -> bytes:
    from PIL import Image
    buf = io.BytesIO()
    # Лампа розпаковує лише звичайний (не progressive) JPEG; колір удвічі рідший за яскравість: оку не видно, а роботи вдвічі менше
    Image.fromarray(arr, "RGB").save(buf, "JPEG", quality=quality, subsampling="4:2:0", optimize=True, progressive=False)
    return buf.getvalue()


def pack_jpeg(arrays: Sequence, step_ms: int, ambi: Color) -> bytes:
    """arrays: кадри (240, 240, 3) uint8. Якість найкраща, з якою файл ще влазить у лампу."""
    first = [i == 0 or not (arrays[i] == arrays[i - 1]).all() for i in range(len(arrays))]
    table = len(arrays) * SPAN.size
    spans: List[bytes] = []
    blob = b""
    for quality in (88, 80, 72, 62, 50, 36, 20, 8):
        spans, parts, at, size = [], [], HEAD.size + table, 0
        for arr, new in zip(arrays, first):
            if new:
                at += size
                parts.append(_jpeg(arr, quality))
                size = len(parts[-1])
            spans.append(SPAN.pack(at, size))
        blob = b"".join(parts)
        if HEAD.size + table + len(blob) <= MAX_BYTES:
            break
    return _pack(b"MBX6", len(arrays), step_ms, ambi, b"".join(spans) + blob)


def is_packed(raw: bytes) -> bool:
    return raw[:4] == b"MBX6"


def info(raw: bytes) -> Tuple[int, int, Color]:
    """Скільки кадрів, крок між ними в мс і колір підсвітки."""
    magic, _, frames, fps, step, r, g, b, _, _ = HEAD.unpack_from(raw)
    if magic == b"MBX6":
        return frames, step or 66, (r, g, b)
    if magic != b"MBX5":
        raise ValueError("Це не файл .mbx")
    return min(frames, (len(raw) - HEAD.size) // FRAME_BYTES), round(1000 / max(1, fps)), (r, g, b)


def arrays(raw: bytes, picks: Sequence[int] | None = None) -> Iterator:
    """Кадри файлу як (240, 240, 3) uint8."""
    import numpy as np
    from PIL import Image
    for i in range(info(raw)[0]) if picks is None else picks:
        if is_packed(raw):
            at, size = SPAN.unpack_from(raw, HEAD.size + i * SPAN.size)
            with Image.open(io.BytesIO(raw[at:at + size])) as img:
                yield np.asarray(img.convert("RGB"))
        else:
            px = np.frombuffer(raw, dtype=">u2", count=SIZE * SIZE, offset=HEAD.size + i * FRAME_BYTES).reshape(SIZE, SIZE)
            yield np.stack([(px >> 11) * 255 // 31, ((px >> 5) & 63) * 255 // 63, (px & 31) * 255 // 31], axis=-1).astype(np.uint8)


def for_lamp(raw: bytes, reads_jpeg: bool) -> bytes:
    """Той самий файл у форматі, який розуміє прошивка лампи. Фото лишається без стиснення."""
    frames, step, ambi = info(raw)
    if frames > 1 and reads_jpeg and not is_packed(raw):
        return pack_jpeg(list(arrays(raw)), step, ambi)
    if is_packed(raw) and not reads_jpeg:
        from app.services.media_service import MediaService
        count = min(frames, V5_MAX_FRAMES)
        picks = [i * frames // count for i in range(count)]
        return pack_raw([MediaService._rgb_array_to_rgb565_bytes(a) for a in arrays(raw, picks)], round(step * frames / count), ambi)
    return raw
