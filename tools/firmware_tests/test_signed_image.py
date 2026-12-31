"""Чи пропустить лампа чужу, обрізану або непідписану прошивку.

    python -m pytest tools/firmware_tests        (потрібні ziglang і cryptography)
"""
import ctypes
import hashlib
import os
import shutil
import subprocess
import sys

import pytest

pytest.importorskip("ziglang")
from cryptography.exceptions import InvalidSignature  # noqa: E402
from cryptography.hazmat.primitives import hashes  # noqa: E402
from cryptography.hazmat.primitives.asymmetric import ec, utils  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
MAGIC = b"SLFWSIG1"
KEY = ec.derive_private_key(0x1234567890ABCDEF, ec.SECP256R1())
PREHASHED = ec.ECDSA(utils.Prehashed(hashes.SHA256()))
HASH = ctypes.CFUNCTYPE(None, ctypes.POINTER(ctypes.c_uint8), ctypes.c_size_t, ctypes.POINTER(ctypes.c_uint8))
VERIFY = ctypes.CFUNCTYPE(ctypes.c_int, *[ctypes.POINTER(ctypes.c_uint8)] * 4)


def public_bytes(key):
    n = key.public_key().public_numbers()
    return b"\x04" + n.x.to_bytes(32, "big") + n.y.to_bytes(32, "big")


def signed(image, key=KEY):
    r, s = utils.decode_dss_signature(key.sign(hashlib.sha256(image).digest(), PREHASHED))
    return image + MAGIC + r.to_bytes(32, "big") + s.to_bytes(32, "big")


@HASH
def py_hash(data, size, out):
    ctypes.memmove(out, hashlib.sha256(ctypes.string_at(data, size)).digest(), 32)


@VERIFY
def py_verify(digest, point, r, s):
    key = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), ctypes.string_at(point, 65))
    der = utils.encode_dss_signature(int.from_bytes(ctypes.string_at(r, 32), "big"), int.from_bytes(ctypes.string_at(s, 32), "big"))
    try:
        key.verify(der, ctypes.string_at(digest, 32), PREHASHED)
        return 1
    except InvalidSignature:
        return 0


@pytest.fixture(scope="module")
def lamp(tmp_path_factory):
    build = tmp_path_factory.mktemp("lamp")
    (build / "cloud").mkdir()
    for header in ("SignedImage.h", "OtaTrust.h"):
        shutil.copy(os.path.join(ROOT, "include", "cloud", header), build / "cloud")
    (build / "cloud" / "OtaPublicKey.h").write_text(
        "#pragma once\n#include <stdint.h>\nconstexpr uint8_t OTA_PUBLIC_KEY[65] = {%s};\n" % ",".join(map(str, public_bytes(KEY))))
    lib = build / "lamp.dll"
    subprocess.run([sys.executable, "-m", "ziglang", "c++", "-shared", *([] if os.name == "nt" else ["-fPIC"]), "-std=c++17", "-O1", "-I", str(build),
                    "-I", os.path.join(HERE, "stub"), os.path.join(HERE, "signed_image.cpp"), "-o", str(lib)], check=True)
    dll = ctypes.CDLL(str(lib))

    def flash(data, chunk=1436, rescue=False):
        out, size = ctypes.create_string_buffer(len(data) + 1), ctypes.c_size_t()
        error, sha = ctypes.create_string_buffer(200), ctypes.create_string_buffer(65)
        code = dll.flash(data, ctypes.c_size_t(len(data)), ctypes.c_size_t(chunk), int(rescue), py_hash, py_verify,
                         out, ctypes.byref(size), error, sha)
        return {"ok": bool(code & 1), "bootable": bool(code & 2), "flash": out.raw[:size.value],
                "error": error.value.decode(), "sha": sha.value.decode()}

    return flash


@pytest.fixture(scope="module")
def image():
    head = bytearray(os.urandom(200_123))
    head[0], head[12], head[13] = 0xE9, 0x09, 0x00
    return bytes(head)


@pytest.mark.parametrize("chunk", [1, 7, 71, 72, 73, 1436, 4096, 65536])
def test_signed_image_is_written_without_trailer(lamp, image, chunk):
    data = signed(image)
    res = lamp(data, chunk)
    assert res["ok"] and res["bootable"], res["error"]
    assert res["flash"] == image
    assert res["sha"] == hashlib.sha256(data).hexdigest()


def test_unsigned_is_refused_from_network_but_works_next_to_the_lamp(lamp, image):
    res = lamp(image)
    assert not res["ok"] and not res["bootable"] and "без підпису" in res["error"]
    rescue = lamp(image, rescue=True)
    assert rescue["ok"] and rescue["flash"] == image


def test_foreign_key_and_changed_bytes_never_boot(lamp, image):
    stranger = lamp(signed(image, ec.generate_private_key(ec.SECP256R1())))
    assert not stranger["ok"] and not stranger["bootable"]
    data = bytearray(signed(image))
    for at in (14, 100_000, len(image) - 1, len(data) - 1, len(data) - 40):
        broken = bytearray(data)
        broken[at] ^= 1
        res = lamp(bytes(broken))
        assert not res["ok"] and not res["bootable"], at


def test_truncated_and_foreign_files(lamp, image):
    data = signed(image)
    for bad in (data[:-1], data[:-72], data[:100_000], b"", b"\xe9", b"PK\x03\x04" + data):
        res = lamp(bad)
        assert not res["ok"] and not res["bootable"]
    other_chip = bytearray(image)
    other_chip[12] = 0x05
    assert not lamp(signed(bytes(other_chip)))["ok"]
