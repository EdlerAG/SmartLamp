"""Інструмент підпису: свій файл проходить перевірку, змінений чи чужий ні."""
import importlib.util
import os

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))


@pytest.fixture
def tool(tmp_path, monkeypatch):
    """Працює з власним тимчасовим ключем, справжній не чіпає."""
    monkeypatch.setenv("SMARTLAMP_OTA_KEY", str(tmp_path / "key.pem"))
    spec = importlib.util.spec_from_file_location("ota_signing", os.path.join(HERE, "..", "ota_signing.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    (tmp_path / "include" / "cloud").mkdir(parents=True)
    (tmp_path / "oracle_server" / "app" / "core").mkdir(parents=True)
    module.init(str(tmp_path))
    return module


def test_sign_and_check(tool, tmp_path):
    firmware = tmp_path / "firmware.bin"
    firmware.write_bytes(b"\xe9" + os.urandom(50_000))
    root = str(tmp_path)
    assert not tool.check(str(firmware), root), "без підпису"

    tool.sign(str(firmware))
    once = firmware.read_bytes()
    assert tool.check(str(firmware), root)
    tool.sign(str(firmware))
    assert firmware.read_bytes() == once, "повторний підпис не дописується вдруге"

    broken = bytearray(once)
    broken[25_000] ^= 1
    firmware.write_bytes(bytes(broken))
    assert not tool.check(str(firmware), root)


def test_init_keeps_the_existing_key(tool, tmp_path):
    key = (tmp_path / "key.pem").read_bytes()
    tool.init(str(tmp_path))
    assert (tmp_path / "key.pem").read_bytes() == key


def test_foreign_key_is_refused(tool, tmp_path):
    firmware = tmp_path / "firmware.bin"
    firmware.write_bytes(os.urandom(5_000))
    tool.sign(str(firmware))
    (tmp_path / "key.pem").unlink()
    tool.init(str(tmp_path))          # новий ключ, старий підпис
    assert not tool.check(str(firmware), str(tmp_path))
