"""Підпис прошивки лампи (ECDSA P-256, SHA-256).

Під час збірки PlatformIO викликає цей файл сам (extra_scripts у platformio.ini) і дописує підпис у кінець
firmware.bin. Лампа оновлюється по Wi-Fi лише підписаними файлами.

Вручну:
    python tools/ota_signing.py init          створити ключ (один раз)
    python tools/ota_signing.py sign FILE     підписати файл
    python tools/ota_signing.py check FILE    перевірити підпис

Приватний ключ лежить поза проєктом: ~/.smartlamp/ota_signing_key.pem (або шлях у SMARTLAMP_OTA_KEY).
Без нього нову прошивку можна залити лише кабелем або через точку доступу самої лампи, тож збережи копію.
"""
import glob
import hashlib
import os
import sys

MAGIC = b"SLFWSIG1"
TRAILER = len(MAGIC) + 64
KEY_PATH = os.environ.get("SMARTLAMP_OTA_KEY") or os.path.join(os.path.expanduser("~"), ".smartlamp", "ota_signing_key.pem")


def _ecdsa():
    """Бібліотека ecdsa йде разом із PlatformIO, окремо ставити нічого не треба."""
    try:
        import ecdsa
    except ImportError:
        core = os.environ.get("PLATFORMIO_CORE_DIR") or os.path.join(os.path.expanduser("~"), ".platformio")
        sys.path += [os.path.join(core, "packages", "tool-esptoolpy", "_contrib"),
                     *glob.glob(os.path.join(core, "penv", "Lib", "site-packages")),
                     *glob.glob(os.path.join(core, "penv", "lib", "python*", "site-packages"))]
        import ecdsa
    return ecdsa


def _paths(root):
    return (
        os.path.join(root, "include", "cloud", "OtaPublicKey.h"),
        os.path.join(root, "oracle_server", "app", "core", "ota_public_key.txt"),
    )


def init(root):
    ecdsa = _ecdsa()
    if os.path.exists(KEY_PATH):
        with open(KEY_PATH, encoding="ascii") as f:
            key = ecdsa.SigningKey.from_pem(f.read())
        print("Ключ уже є:", KEY_PATH)
    else:
        key = ecdsa.SigningKey.generate(curve=ecdsa.NIST256p)
        os.makedirs(os.path.dirname(KEY_PATH), exist_ok=True)
        fd = os.open(KEY_PATH, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(key.to_pem())
        print("Створено ключ:", KEY_PATH)
    public = b"\x04" + key.get_verifying_key().to_string()
    header, server = _paths(root)
    rows = [", ".join(f"0x{b:02x}" for b in public[i:i + 13]) for i in range(0, 65, 13)]
    with open(header, "w", encoding="utf-8", newline="\n") as f:
        f.write("#pragma once\n#include <stdint.h>\n\n"
                "// Відкритий ключ для перевірки прошивки. Створює tools/ota_signing.py, це не секрет.\n"
                "constexpr uint8_t OTA_PUBLIC_KEY[65] = {\n    " + ",\n    ".join(rows) + "\n};\n")
    with open(server, "w", encoding="ascii", newline="\n") as f:
        f.write(public.hex() + "\n")


def split(data):
    """(образ, підпис або None)"""
    if len(data) > TRAILER and data[-TRAILER:-64] == MAGIC:
        return data[:-TRAILER], data[-64:]
    return data, None


def sign(path):
    ecdsa = _ecdsa()
    with open(KEY_PATH, encoding="ascii") as f:
        key = ecdsa.SigningKey.from_pem(f.read())
    with open(path, "rb") as f:
        image, _ = split(f.read())
    signature = key.sign_digest_deterministic(hashlib.sha256(image).digest(), hashfunc=hashlib.sha256)
    with open(path, "wb") as f:
        f.write(image + MAGIC + signature)


def check(path, root):
    ecdsa = _ecdsa()
    with open(_paths(root)[1], encoding="ascii") as f:
        public = bytes.fromhex(f.read().strip())
    with open(path, "rb") as f:
        image, signature = split(f.read())
    if signature is None:
        return False
    key = ecdsa.VerifyingKey.from_string(public[1:], curve=ecdsa.NIST256p)
    try:
        return key.verify_digest(signature, hashlib.sha256(image).digest())
    except ecdsa.BadSignatureError:
        return False


def _platformio(env):
    root = env["PROJECT_DIR"]

    def after_build(source, target, env):
        path = target[0].get_abspath()
        if not os.path.exists(_paths(root)[0]):
            print("Підпис: ключа ще немає. Створи його: python tools/ota_signing.py init")
        elif not os.path.exists(KEY_PATH):
            print("Підпис: приватного ключа на цьому комп'ютері немає, тож по Wi-Fi лампа цей файл не прийме.")
        else:
            sign(path)
            if not check(path, root):
                print("Підпис: приватний ключ не підходить до OtaPublicKey.h")
                return 1
            print("Підпис: прошивку підписано")
        return 0

    env.AddPostAction("$BUILD_DIR/${PROGNAME}.bin", after_build)


try:
    Import("env")  # noqa: F821  (викликає PlatformIO)
except NameError:
    if __name__ == "__main__":
        if hasattr(sys.stdout, "reconfigure"):
            sys.stdout.reconfigure(encoding="utf-8")
        project = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        command = sys.argv[1] if len(sys.argv) > 1 else ""
        if command == "init":
            init(project)
        elif command == "sign" and len(sys.argv) == 3:
            sign(sys.argv[2])
        elif command == "check" and len(sys.argv) == 3:
            ok = check(sys.argv[2], project)
            print("Підпис правильний" if ok else "Підпису немає або він чужий")
            sys.exit(0 if ok else 1)
        else:
            sys.exit(__doc__)
else:
    _platformio(env)  # noqa: F821
