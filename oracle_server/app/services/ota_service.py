# Файл: oracle_server/app/services/ota_service.py
import hashlib
import os
import struct
import threading
import time
from typing import Any, Dict

from fastapi import HTTPException, UploadFile

from app.core.config import settings
from app.core.memory_guard import memory_guard
from app.core.security import sign_box_url
from app.services.state_service import state_service


class OtaService:
    __slots__ = ("last_uploaded_at", "last_sha256", "last_size", "_upload_lock")

    MIN_FW_SIZE = 150_000
    STREAM_CHUNK_SIZE = 65_536
    ESP32S3_CHIP_ID = 0x0009
    ESP_APP_DESC_MAGIC = 0xABCD5432

    def __init__(self) -> None:
        self.last_uploaded_at: float = 0.0
        self.last_sha256: str = ""
        self.last_size: int = 0
        self._upload_lock = threading.Lock()
        self._restore_existing_metadata()

    @classmethod
    def _validate_esp32s3_header(cls, header: bytes) -> None:
        if len(header) < 36:
            raise HTTPException(
                status_code=400,
                detail="Файл замалий для заголовка прошивки ESP32-S3",
            )
        if header[0] != 0xE9:
            raise HTTPException(
                status_code=400,
                detail="Невірний бінарний файл ESP32 (немає магічного заголовка 0xE9)",
            )
        chip_id = struct.unpack_from("<H", header, 12)[0]
        if chip_id != cls.ESP32S3_CHIP_ID:
            raise HTTPException(
                status_code=400,
                detail=f"Прошивка зібрана не для ESP32-S3 (chip_id=0x{chip_id:04X}, очікується 0x0009)",
            )
        app_desc_magic = struct.unpack_from("<I", header, 32)[0]
        if app_desc_magic != cls.ESP_APP_DESC_MAGIC:
            raise HTTPException(
                status_code=400,
                detail=f"Невірний заголовок esp_app_desc_t (0x{app_desc_magic:08X} != 0xABCD5432)",
            )

    @property
    def _previous_firmware_path(self) -> str:
        return os.path.join(os.path.dirname(settings.FIRMWARE_PATH), "previous_firmware.bin")

    def _restore_existing_metadata(self) -> None:
        if os.path.exists(settings.FIRMWARE_PATH):
            try:
                st = os.stat(settings.FIRMWARE_PATH)
                self.last_size = st.st_size
                self.last_uploaded_at = st.st_mtime
                hasher = hashlib.sha256()
                with open(settings.FIRMWARE_PATH, "rb") as f:
                    while chunk := f.read(self.STREAM_CHUNK_SIZE):
                        hasher.update(chunk)
                self.last_sha256 = hasher.hexdigest()
            except Exception:
                pass

    def _resolve_ota_host(self, base_url: str) -> str:
        if settings.OTA_BASE_URL:
            return settings.OTA_BASE_URL.rstrip("/")
        host = state_service.resolve_public_url(base_url)
        return host.rstrip("/")

    def _finalize_and_enqueue(self, tmp_path: str, total_size: int, sha256_hex: str, base_url: str) -> Dict[str, Any]:
        # Архівуємо попередню прошивку перед заміною, щоб підтримувати віддалений rollback
        if os.path.exists(settings.FIRMWARE_PATH) and sha256_hex != self.last_sha256:
            try:
                os.replace(settings.FIRMWARE_PATH, self._previous_firmware_path)
            except OSError:
                pass
        os.replace(tmp_path, settings.FIRMWARE_PATH)
        self.last_size = total_size
        self.last_sha256 = sha256_hex
        self.last_uploaded_at = time.time()
        memory_guard.trim_ram()

        host = self._resolve_ota_host(base_url)
        raw_url = f"{host}/api/v1/ota/firmware.bin?sha={self.last_sha256[:10]}"
        ota_url = sign_box_url(raw_url, ttl_sec=86400)

        had_pending_ota = any("ota_url" in q for q in state_service.command_queue)
        state_service.enqueue_raw({"ota_url": ota_url, "ota_sha256": self.last_sha256})

        return {
            "ok": True,
            "size": self.last_size,
            "sha256": self.last_sha256,
            "ota_url": ota_url,
            "replaced_previous": had_pending_ota,
            "previous_archived": os.path.exists(self._previous_firmware_path),
            "box_online": state_service.is_online(),
            "status": "Pushed to online MagicBox" if state_service.is_online() else "Queued latest OTA (replaced older offline OTAs)",
        }

    def save_binary_bytes(self, content: bytes, base_url: str) -> Dict[str, Any]:
        if len(content) > settings.MAX_FW_SIZE:
            max_mb = settings.MAX_FW_SIZE / (1024 * 1024)
            raise HTTPException(status_code=413, detail=f"Файл перевищує ліміт розділу OTA ({max_mb:.1f} МБ)")
        if len(content) < self.MIN_FW_SIZE:
            raise HTTPException(status_code=400, detail=f"Файл замалий для прошивки ESP32-S3 ({len(content)} Б)")
        self._validate_esp32s3_header(content[:64])

        with self._upload_lock:
            tmp_path = f"{settings.FIRMWARE_PATH}.{os.getpid()}.{threading.get_ident()}.tmp"
            try:
                with open(tmp_path, "wb") as f:
                    f.write(content)
                sha256_hex = hashlib.sha256(content).hexdigest()
                return self._finalize_and_enqueue(tmp_path, len(content), sha256_hex, base_url)
            except Exception:
                if os.path.exists(tmp_path):
                    try:
                        os.remove(tmp_path)
                    except OSError:
                        pass
                raise

    async def save_and_queue_firmware(self, file: UploadFile, base_url: str) -> Dict[str, Any]:
        """Потоковий прийом прошивки чанками по 64 КБ без перевантаження RAM 1GB VPS."""
        tmp_path = f"{settings.FIRMWARE_PATH}.{os.getpid()}.{id(file)}.tmp"
        hasher = hashlib.sha256()
        total_size = 0
        header_buf = bytearray()
        header_checked = False

        try:
            with open(tmp_path, "wb") as out_f:
                while True:
                    chunk = await file.read(self.STREAM_CHUNK_SIZE)
                    if not chunk:
                        break
                    if not header_checked:
                        header_buf.extend(chunk[: max(0, 64 - len(header_buf))])
                        if len(header_buf) >= 36:
                            self._validate_esp32s3_header(bytes(header_buf))
                            header_checked = True
                    total_size += len(chunk)
                    if total_size > settings.MAX_FW_SIZE:
                        max_mb = settings.MAX_FW_SIZE / (1024 * 1024)
                        raise HTTPException(
                            status_code=413,
                            detail=f"Файл перевищує ліміт розділу OTA ({max_mb:.1f} МБ)",
                        )
                    out_f.write(chunk)
                    hasher.update(chunk)

            if not header_checked:
                self._validate_esp32s3_header(bytes(header_buf))
            if total_size < self.MIN_FW_SIZE:
                raise HTTPException(
                    status_code=400,
                    detail=f"Файл замалий для прошивки ESP32-S3 ({total_size} Б)",
                )
            with self._upload_lock:
                return self._finalize_and_enqueue(tmp_path, total_size, hasher.hexdigest(), base_url)
        except Exception:
            if os.path.exists(tmp_path):
                try:
                    os.remove(tmp_path)
                except OSError:
                    pass
            raise

    def get_metadata(self, base_url: str) -> Dict[str, Any]:
        exists = os.path.exists(settings.FIRMWARE_PATH)
        host = self._resolve_ota_host(base_url)
        return {
            "available": exists,
            "previous_available": os.path.exists(self._previous_firmware_path),
            "size": self.last_size if exists else 0,
            "sha256": self.last_sha256,
            "uploaded_at": self.last_uploaded_at,
            "download_url": sign_box_url(f"{host}/api/v1/ota/firmware.bin", ttl_sec=3600) if exists else None,
        }


ota_service = OtaService()
