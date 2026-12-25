from __future__ import annotations
import io
import os
import re
import time
import base64
import asyncio
import urllib.parse
from typing import Dict, Any, Optional, Tuple, List
from PIL import Image, ImageOps, ImageFilter, ImageEnhance

from app.core.config import settings
from app.core.logger import logger
from app.core.http_client import http_pool
from app.core.lamp import PerLamp, current_lamp, lamp_file
from app.core.memory_guard import memory_guard
from app.core.security import generate_oauth_state
from app.core.tasks import spawn
from app.services.database_service import db_service
from app.services.state_service import state_service


_VINYL_LUT = None

def _get_vinyl_lut():
    global _VINYL_LUT
    if _VINYL_LUT is None:
        import numpy as np
        size = 136
        center = (size - 1) / 2.0
        y, x = np.ogrid[:size, :size]
        dist = np.sqrt((x - center) ** 2 + (y - center) ** 2).astype(np.float32)
        theta = np.arctan2(y - center, x - center).astype(np.float32)
        sheen = (9.0 * (np.cos(2.0 * theta - 0.785398) ** 4)).astype(np.float32)

        spindle_mask = (dist <= 4.0)
        ring_mask = (dist > 4.0) & (dist <= 6.0)
        vinyl_mask = (dist > 54.0) & (dist <= 67.0)
        outer_mask = (dist > 67.0)
        groove_59 = (dist >= 58.6) & (dist <= 59.4)
        groove_63 = (dist >= 62.6) & (dist <= 63.4)

        bayer_matrix = np.array([
            [ 0,  8,  2, 10],
            [12,  4, 14,  6],
            [ 3, 11,  1,  9],
            [15,  7, 13,  5]
        ], dtype=np.float32)
        tile_y = (size + 3) // 4
        tile_x = (size + 3) // 4
        bayer_grid = np.tile(bayer_matrix, (tile_y, tile_x))[:size, :size]
        dither_r = ((bayer_grid / 16.0 - 0.5) * 6.0).astype(np.float32)
        dither_g = ((bayer_grid / 16.0 - 0.5) * 3.5).astype(np.float32)
        dither_b = ((bayer_grid / 16.0 - 0.5) * 6.0).astype(np.float32)

        # Ваги для країв обкладинки 108x108 (чим ближче до кромки, тим вагоміший колір)
        cy_c, cx_c = np.ogrid[:108, :108]
        cdist = np.sqrt((cx_c - 53.5) ** 2 + (cy_c - 53.5) ** 2).astype(np.float32)
        cover_edge_weight = np.clip(1.0 + (cdist / 54.0) * 1.6, 1.0, 2.6).astype(np.float32)

        _VINYL_LUT = {
            "dist": dist,
            "theta": theta,
            "sheen": sheen,
            "spindle_mask": spindle_mask,
            "ring_mask": ring_mask,
            "vinyl_mask": vinyl_mask,
            "outer_mask": outer_mask,
            "groove_59": groove_59,
            "groove_63": groove_63,
            "dither_r": dither_r,
            "dither_g": dither_g,
            "dither_b": dither_b,
            "cover_edge_weight": cover_edge_weight,
        }
    return _VINYL_LUT


class SpotifyService:
    """
    Spotify однієї лампи: у кожної людини свій акаунт, а ключі додатка спільні для сервера.
    - OAuth2 Authorization Code Flow (токен зберігається у SQLite WAL).
    - Zero-Idle Polling: 0.00% CPU та 0 HTTP-запитів доки на лампі не відкритий Хаб або AmbiLight.
    - Автоматична генерація 136x136 круглої вінілової платівки з обкладинкою та Bayer 4x4 Dithering.
    """

    __slots__ = (
        "_access_token",
        "_token_expires_at",
        "_last_poll_time",
        "_last_track_id",
        "_cached_state",
        "_last_ambi_rgb",
        "_last_ambi2_rgb",
        "_last_ambi3_rgb",
        "_last_is_mono",
        "_vinyl_cache",
        "_cover_cache",
        "_bpm_cache",
        "_hub_active",
        "_eager_since",
        "_action_lock_until",
        "_rate_limited_until",
        "_vinyl_gen_lock",
        "_last_vinyl_error",
        "_vinyl_track_id",
        "_progress_ts",
        "_poll_seq",
        "_applied_seq",
        "_token_lock",
        "_token_retry_at",
        "_art_retry_at",
        "_art_fail_count",
        "_switch_from_track",
        "_colors_track",
        "_next_track",
        "_queue_checked",
        "_rendering_track",
        "last_action_error",
    )

    # Скільки ще вважати трек «граючим» після розрахункового кінця, поки не прийшла відповідь про наступний
    END_OF_TRACK_GRACE_MS = 9000

    SCOPES = "user-read-currently-playing user-read-playback-state user-modify-playback-state"

    @property
    def client_id(self) -> str:
        return db_service.get_setting("spotify_client_id", settings.SPOTIFY_CLIENT_ID or "").strip()

    @property
    def client_secret(self) -> str:
        return db_service.get_setting("spotify_client_secret", settings.SPOTIFY_CLIENT_SECRET or "").strip()

    def save_credentials(self, client_id: str, client_secret: str) -> None:
        """Зберігає ключі Spotify OAuth у SQLite WAL для динамічного налаштування без перезапуску."""
        db_service.set_setting("spotify_client_id", client_id.strip())
        db_service.set_setting("spotify_client_secret", client_secret.strip())
        db_service.log_event("system", "spotify", "save_credentials", {"client_id": client_id[:6]})

    @staticmethod
    def vinyl_path() -> str:
        return lamp_file(settings.SPOTIFY_VINYL_PATH)

    @staticmethod
    def _persisted_vinyl_path() -> str:
        return lamp_file(os.path.join(settings.STORAGE_DIR, "spotify_vinyl_last.rgb565"))

    @classmethod
    def _write_vinyl_atomic(cls, vinyl_bytes: bytes) -> None:
        import threading
        path = cls.vinyl_path()
        os.makedirs(os.path.dirname(path), exist_ok=True)
        suffix = f".{os.getpid()}.{threading.get_ident()}.tmp"
        tmp_path = path + suffix
        with open(tmp_path, "wb") as f:
            f.write(vinyl_bytes)
        os.replace(tmp_path, path)
        # Зберігаємо 39 КБ копію на постійний диск для миттєвої обкладинки після рестарту VPS
        try:
            disk_dst = cls._persisted_vinyl_path()
            os.makedirs(os.path.dirname(disk_dst), exist_ok=True)
            disk_tmp = disk_dst + suffix
            with open(disk_tmp, "wb") as df:
                df.write(vinyl_bytes)
            os.replace(disk_tmp, disk_dst)
        except OSError:
            pass

    def __init__(self) -> None:
        self._access_token: Optional[str] = None
        self._token_expires_at: float = 0.0
        self._last_poll_time: float = 0.0   # обмежувач частоти запитів
        self._progress_ts: float = 0.0      # момент, якому відповідає progress_ms
        self._poll_seq: int = 0
        self._applied_seq: int = 0
        self._last_track_id: str = ""
        self._switch_from_track: str = ""
        self._vinyl_track_id: str = ""      # якому треку належить файл платівки
        self._colors_track: str = ""        # якому треку належать кольори у стані
        self._next_track: Optional[Dict[str, Any]] = None  # наступний у черзі, його обкладинка вже намальована
        self._queue_checked: str = ""       # трек, під кінець якого чергу вже перечитали
        self._rendering_track: str = ""     # чию обкладинку малюємо просто зараз
        self._vinyl_gen_lock: Optional[asyncio.Lock] = None
        self._token_lock: Optional[asyncio.Lock] = None
        self._token_retry_at: float = 0.0
        self._art_retry_at: float = 0.0
        self._art_fail_count: int = 0
        self._last_vinyl_error: str = ""
        self.last_action_error: str = ""
        self._cached_state: Dict[str, Any] = self._empty_state()
        self._last_ambi_rgb: List[int] = [54, 48, 44]
        self._last_ambi2_rgb: List[int] = [38, 34, 32]
        self._last_ambi3_rgb: List[int] = [78, 66, 54]
        self._last_is_mono: bool = False
        self._vinyl_cache: Dict[str, Tuple[bytes, List[int], List[int], List[int], bool]] = {}
        self._cover_cache: Dict[str, bytes] = {}
        self._bpm_cache: Dict[str, int] = {}
        self._hub_active: bool = False
        self._eager_since: float = time.time()     # коли востаннє грала музика або відкрили її екран
        self._action_lock_until: float = 0.0
        self._rate_limited_until: float = 0.0

        # Відновлення останнього треку для миттєвого Spotify Standby Deck
        try:
            saved_json = db_service.get_setting("spotify_last_state", "")
            if saved_json:
                import orjson
                saved_st = orjson.loads(saved_json)
                if isinstance(saved_st, dict) and saved_st.get("title"):
                    saved_st["playing"] = False
                    # Очищення старих дефолтів та застарілої палітри [70, 95, 130]
                    if saved_st.get("ambi_rgb") in ([70, 95, 130], [56, 189, 248]):
                        saved_st["ambi_rgb"] = [54, 48, 44]
                        saved_st["ambi2_rgb"] = [38, 34, 32]
                        saved_st["ambi3_rgb"] = [78, 66, 54]
                    self._cached_state.update(saved_st)
                    self._last_track_id = saved_st.get("track_id", "")
                    self._colors_track = self._last_track_id
                    self._last_ambi_rgb = saved_st.get("ambi_rgb", [54, 48, 44])
                    self._last_ambi2_rgb = saved_st.get("ambi2_rgb", [38, 34, 32])
                    self._last_ambi3_rgb = saved_st.get("ambi3_rgb", [78, 66, 54])
                    self._last_is_mono = saved_st.get("is_mono", False)
            self._vinyl_track_id = str(
                db_service.get_setting("spotify_vinyl_track", self._last_track_id) or ""
            )
            # Відновлюємо останній вініл із диска в RAM-диск (/dev/shm), щоб обкладинка була готова з 0-ї секунди
            disk_vinyl = self._persisted_vinyl_path()
            if not os.path.exists(self.vinyl_path()) and os.path.isfile(disk_vinyl):
                with open(disk_vinyl, "rb") as vf:
                    raw_v = vf.read()
                if len(raw_v) in (36992, 39040):
                    self._write_vinyl_atomic(raw_v)
        except Exception as rest_err:
            logger.debug("Spotify Standby state restore error: %s", rest_err)

    @staticmethod
    def _empty_state() -> Dict[str, Any]:
        return {
            "playing": False,
            "title": "",
            "artist": "",
            "track_id": "",
            "cover_url": "",
            "progress_ms": 0,
            "duration_ms": 0,
            "ambi_rgb": [54, 48, 44],
            "ambi2_rgb": [38, 34, 32],
            "ambi3_rgb": [78, 66, 54],
            "is_mono": False,
            "bpm": 120,
            "energy": 65,
        }

    def _emit(self, to_box: bool = True) -> None:
        """Надсилає поточний стан у Студію та, за потреби, на лампу."""
        try:
            from app.core.events import realtime_hub
            cur_st = self.get_cached_state()
            realtime_hub.emit_to_dashboards({"type": "spotify", "spotify": cur_st})
            if to_box:
                realtime_hub.emit_spotify_to_box(self.lamp_state())
        except Exception as emit_err:
            logger.debug("Spotify state emit error: %s", emit_err)

    def lamp_state(self) -> Dict[str, Any]:
        """Стан для лампи: без кольорів попередньої пісні й разом із наступною, щоб лампа завантажила її наперед."""
        st = self.get_cached_state()
        st.pop("cover_url", None)
        track_id = st.get("track_id")
        if track_id and self._colors_track != track_id:
            for key in ("ambi_rgb", "ambi2_rgb", "ambi3_rgb", "is_mono"):
                st.pop(key, None)
        upcoming = self._next_track
        if upcoming and upcoming["track_id"] != track_id and self._has_art(upcoming["track_id"]):
            st["next"] = upcoming
        return st

    def _save_last_state(self) -> None:
        import orjson
        save_st = self.get_cached_state()
        save_st["playing"] = False
        db_service.set_setting("spotify_last_state", orjson.dumps(save_st).decode("utf-8"))

    @property
    def last_vinyl_error(self) -> str:
        return self._last_vinyl_error

    async def _download_cover_image(self, urls: List[str]) -> Optional[bytes]:
        """Надійне завантаження обкладинки Spotify із таймаутом 8с, follow_redirects, фолбеком URL та діагностикою."""
        import httpx
        seen: set[str] = set()
        candidates = [u.strip() for u in urls if u and isinstance(u, str) and u.strip() and not (u.strip() in seen or seen.add(u.strip()))]
        if not candidates:
            self._last_vinyl_error = "no_cover_url"
            return None

        last_err = "unknown"
        for url in candidates:
            try:
                resp = await http_pool.get().get(url, timeout=8.0, follow_redirects=True)
                if resp.status_code == 200 and resp.content:
                    self._last_vinyl_error = ""
                    return resp.content
                last_err = f"http_{resp.status_code}"
                logger.warning("Spotify cover download returned HTTP %s for %s", resp.status_code, url[:80])
            except Exception as err:
                last_err = f"{type(err).__name__}: {err}"
                logger.warning("Spotify cover download failed via pool (%s): %s", url[:80], last_err)

        # Резервна спроба окремим клієнтом (на випадок PoolTimeout або stale keepalive)
        try:
            async with httpx.AsyncClient(timeout=10.0, follow_redirects=True, headers={"User-Agent": "SmartLamp-Cloud/8.0"}) as fallback_client:
                resp = await fallback_client.get(candidates[0])
                if resp.status_code == 200 and resp.content:
                    self._last_vinyl_error = ""
                    return resp.content
                last_err = f"fallback_http_{resp.status_code}"
        except Exception as fb_err:
            last_err = f"fallback_{type(fb_err).__name__}: {fb_err}"
            logger.warning("Spotify cover fallback download failed: %s", last_err)

        self._last_vinyl_error = last_err[:120]
        return None

    @staticmethod
    def _read_vinyl_file(path: str) -> Optional[bytes]:
        if os.path.isfile(path):
            with open(path, "rb") as f:
                data = f.read()
            if len(data) in (36992, 39040):
                return data
        return None

    def _apply_vinyl_colors(self, ambi: List[int], ambi2: List[int], ambi3: List[int], is_mono: bool) -> None:
        self._last_ambi_rgb = ambi
        self._last_ambi2_rgb = ambi2
        self._last_ambi3_rgb = ambi3
        self._last_is_mono = is_mono
        self._cached_state["ambi_rgb"] = ambi
        self._cached_state["ambi2_rgb"] = ambi2
        self._cached_state["ambi3_rgb"] = ambi3
        self._cached_state["is_mono"] = is_mono
        self._colors_track = str(self._cached_state.get("track_id") or "")

    async def _store_vinyl(self, track_id: str, vinyl_bytes: bytes) -> None:
        await asyncio.to_thread(self._write_vinyl_atomic, vinyl_bytes)
        self._vinyl_track_id = track_id
        db_service.set_setting("spotify_vinyl_track", track_id)

    @staticmethod
    def _remember(cache: Dict[str, Any], track_id: str, value: Any) -> None:
        while len(cache) >= 12:
            cache.pop(next(iter(cache)))
        cache[track_id] = value

    async def ensure_vinyl_ready(self) -> Optional[bytes]:
        """Повертає платівку саме поточного треку: з RAM, з диска, з кешу або генерує з cover_url."""
        track_id = str(self._cached_state.get("track_id") or "").strip()
        # Файл підходить, якщо він намальований для цього ж треку (або трек невідомий)
        file_matches = not track_id or self._vinyl_track_id in ("", track_id)

        if file_matches:
            existing = await asyncio.to_thread(self._read_vinyl_file, self.vinyl_path())
            if existing:
                return existing

        if self._vinyl_gen_lock is None:
            self._vinyl_gen_lock = asyncio.Lock()

        async with self._vinyl_gen_lock:
            file_matches = not track_id or self._vinyl_track_id in ("", track_id)
            if file_matches:
                for path in (self.vinyl_path(), self._persisted_vinyl_path()):
                    stored = await asyncio.to_thread(self._read_vinyl_file, path)
                    if stored:
                        if path != self.vinyl_path():
                            await asyncio.to_thread(self._write_vinyl_atomic, stored)
                        return stored

            cached = self._vinyl_cache.get(track_id) if track_id else None
            if cached:
                await self._store_vinyl(track_id, cached[0])
                return cached[0]

            art_url = str(self._cached_state.get("cover_url") or "").strip()
            if not art_url:
                self._last_vinyl_error = "no_cover_url"
                return None

            try:
                art_bytes = await self._download_cover_image([art_url])
                if not art_bytes:
                    return None
                bpm = int(self._cached_state.get("bpm", 120) or 120)
                energy = int(self._cached_state.get("energy", 65) or 65)
                entry = await asyncio.to_thread(self._render_art, track_id, art_bytes, bpm, energy)
                if str(self._cached_state.get("track_id") or "").strip() != track_id:
                    # Поки малювали, трек уже перемкнувся: ця платівка чекатиме в кеші
                    return None
                self._apply_vinyl_colors(*entry[1:])
                await self._store_vinyl(track_id, entry[0])
                self._last_vinyl_error = ""
                return entry[0]
            except Exception as err:
                self._last_vinyl_error = f"render_{type(err).__name__}: {err}"[:120]
                logger.warning("ensure_vinyl_ready generation error: %s", err)
                return None

    def _get_redirect_uri(self, base_url: str = "") -> str:
        if settings.SPOTIFY_REDIRECT_URI:
            return settings.SPOTIFY_REDIRECT_URI
        host = state_service.resolve_public_url(base_url)
        return f"{host}/api/v5/spotify/callback"

    def get_authorize_url(self, base_url: str = "") -> str:
        cid = self.client_id
        if not cid:
            return ""
        params = {
            "client_id": cid,
            "response_type": "code",
            "redirect_uri": self._get_redirect_uri(base_url),
            "scope": self.SCOPES,
            "state": generate_oauth_state("spotify", current_lamp()),
            "show_dialog": "true",
        }
        return f"https://accounts.spotify.com/authorize?{urllib.parse.urlencode(params)}"

    def is_linked(self) -> bool:
        refresh_tok = db_service.get_setting("spotify_refresh_token", "")
        return bool(refresh_tok and self.client_id and self.client_secret)

    def disconnect(self) -> None:
        """Повністю відв'язує Spotify-акаунт та прибирає все, що лишилося від останнього треку."""
        db_service.set_setting("spotify_refresh_token", "")
        db_service.set_setting("spotify_last_state", "")
        db_service.set_setting("spotify_vinyl_track", "")
        self._access_token = None
        self._token_expires_at = 0.0
        self._token_retry_at = 0.0
        self._last_track_id = ""
        self._vinyl_track_id = ""
        self._hub_active = False
        self._vinyl_cache.clear()
        self._cover_cache.clear()
        self._next_track = None
        self._colors_track = ""
        self._cached_state = self._empty_state()
        self._applied_seq = self._poll_seq + 1  # відповіді на вже надіслані запити більше не потрібні
        self._poll_seq = self._applied_seq
        for path in (self.vinyl_path(), self._persisted_vinyl_path()):
            try:
                os.remove(path)
            except OSError:
                pass
        db_service.log_event("system", "spotify", "disconnect", {"status": "unlinked"})

    async def handle_callback(self, code: str, base_url: str = "") -> bool:
        cid, csec = self.client_id, self.client_secret
        if not cid or not csec:
            return False

        redirect_uri = self._get_redirect_uri(base_url)
        auth_header = base64.b64encode(
            f"{cid}:{csec}".encode()
        ).decode()

        data = {
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": redirect_uri,
        }
        headers = {
            "Authorization": f"Basic {auth_header}",
            "Content-Type": "application/x-www-form-urlencoded",
        }

        try:
            resp = await http_pool.get().post(
                "https://accounts.spotify.com/api/token",
                data=data,
                headers=headers,
                timeout=12.0,
            )
            if resp.status_code == 200:
                body = resp.json()
                self._access_token = body.get("access_token")
                expires_in = body.get("expires_in", 3600)
                self._token_expires_at = time.time() + float(expires_in) - 60.0

                refresh_tok = body.get("refresh_token")
                if refresh_tok:
                    db_service.set_setting("spotify_refresh_token", refresh_tok)
                self._token_retry_at = 0.0
                self._rate_limited_until = 0.0          # пауза стосувалась попереднього входу
                await self.fetch_current_playback(force=True)
                return True
        except Exception as e:
            logger.warning("Spotify callback exchange error: %s", e)
        return False

    async def link_problem(self) -> str:
        """Spotify впускає будь-кого, а потім відмовляє всім, кого немає у списку людей додатка. Порожньо: усе гаразд."""
        try:
            res = await self._api("GET", "https://api.spotify.com/v1/me/player")
            if res is None or res.status_code != 403 or "scope" in res.text.lower():
                return ""
        except Exception as e:
            logger.warning("Spotify check failed: %s", type(e).__name__)
            return ""
        logger.warning("Spotify account linked but refused: not in User Management")
        self.disconnect()
        return "Цей акаунт Spotify ще не в списку дозволених. Коли адміністратор додасть твою пошту, підключи ще раз."

    async def _ensure_access_token(self) -> Optional[str]:
        if self._access_token and time.time() < self._token_expires_at:
            return self._access_token
        if self._token_lock is None:
            self._token_lock = asyncio.Lock()
        # Один оновлювач на всіх: Spotify може змінювати refresh_token, тож паралельні запити шкідливі
        async with self._token_lock:
            if self._access_token and time.time() < self._token_expires_at:
                return self._access_token
            return await self._refresh_access_token()

    async def _refresh_access_token(self) -> Optional[str]:
        now = time.time()
        refresh_tok = db_service.get_setting("spotify_refresh_token", "")
        cid, csec = self.client_id, self.client_secret
        if not refresh_tok or not cid or not csec or now < self._token_retry_at:
            return None

        auth_header = base64.b64encode(f"{cid}:{csec}".encode()).decode()
        try:
            resp = await http_pool.get().post(
                "https://accounts.spotify.com/api/token",
                data={"grant_type": "refresh_token", "refresh_token": refresh_tok},
                headers={
                    "Authorization": f"Basic {auth_header}",
                    "Content-Type": "application/x-www-form-urlencoded",
                },
                timeout=10.0,
            )
            if resp.status_code == 200:
                body = resp.json()
                self._access_token = body.get("access_token")
                self._token_expires_at = now + float(body.get("expires_in", 3600)) - 60.0
                self._token_retry_at = 0.0
                new_refresh = body.get("refresh_token")
                if new_refresh:
                    db_service.set_setting("spotify_refresh_token", new_refresh)
                return self._access_token

            err_code = ""
            try:
                err_code = str(resp.json().get("error", ""))
            except Exception:
                pass
            if err_code == "invalid_grant":
                # Доступ відкликано в акаунті Spotify: чесно показуємо «не підключено» замість вічних спроб
                logger.warning("Spotify access was revoked, the account must be linked again")
                db_service.set_setting("spotify_refresh_token", "")
                self._access_token = None
                self._cached_state["playing"] = False
                db_service.log_event("system", "spotify", "access_revoked", {})
                self._emit()
                return None
            logger.warning("Spotify token refresh failed (HTTP %s %s)", resp.status_code, err_code)
        except Exception as refresh_err:
            logger.warning("Spotify token refresh error: %s", refresh_err)
        self._token_retry_at = now + 20.0
        return None

    async def _api(self, method: str, url: str, timeout: float = 5.0):
        """Запит до Spotify Web API з одноразовим оновленням токена, якщо він протермінувався (401)."""
        token = await self._ensure_access_token()
        if not token:
            return None
        client = http_pool.get()
        call = getattr(client, method.lower())
        resp = await call(url, headers={"Authorization": f"Bearer {token}"}, timeout=timeout)
        if resp.status_code == 401:
            if self._access_token == token:
                self._access_token = None
                self._token_expires_at = 0.0
            token = await self._ensure_access_token()
            if not token:
                return resp
            resp = await call(url, headers={"Authorization": f"Bearer {token}"}, timeout=timeout)
        return resp

    async def _fast_track_switch_poll(self, prev_track_id: str) -> None:
        """Fast Track Switch: адаптивне ультрашвидке опитування доки не перемкнеться track_id."""
        delays = [0.05, 0.12, 0.20, 0.30, 0.45, 0.65, 0.90, 1.20]
        for delay in delays:
            await asyncio.sleep(delay)
            if self._rate_limited_until > time.time():
                break
            st = await self.fetch_current_playback(force=True)
            if st.get("track_id") and st.get("track_id") != prev_track_id:
                logger.info("Fast track switch detected new track '%s' in %.2fs", st.get("title"), delay)
                break

    async def _prefetch_next_queue_track(self) -> None:
        """Малює обкладинку наступного треку черги й повідомляє лампу, щоб та завантажила його, поки грає поточний."""
        playing = str(self._cached_state.get("track_id") or "")
        try:
            resp = await self._api("GET", "https://api.spotify.com/v1/me/player/queue", timeout=4.0)
            if resp is not None and resp.status_code == 200:
                queue = resp.json().get("queue") or []
                upcoming = self._parse_player({"item": queue[0]}) if queue else {}
                track_id = upcoming.get("track_id", "")
                if track_id and not self._has_art(track_id) and upcoming["cover_url"]:
                    art = await self._download_cover_image(upcoming["cover_candidates"])
                    if art:
                        await asyncio.to_thread(self._render_art, track_id, art, 120, 65)
                        logger.info("Next queue track is ready: %s (%s)", upcoming["title"], track_id)
                if self._cached_state.get("track_id") != playing:
                    return  # поки готували, пісня змінилася: про наступну подбає новий виклик
                known = track_id and track_id != playing and self._has_art(track_id)
                before = self._next_track
                self._next_track = {k: upcoming[k] for k in ("track_id", "title", "artist", "duration_ms")} if known else None
                if self._next_track != before:
                    from app.core.events import realtime_hub
                    realtime_hub.emit_spotify_to_box(self.lamp_state())
        except Exception as q_err:
            logger.debug("Spotify queue prefetch error: %s", q_err)

    def _explain_failure(self, resp) -> str:
        status = getattr(resp, "status_code", 0)
        if resp is None or status == 401:
            return "Spotify не підключено. Увійдіть ще раз"
        if status == 403:
            return "Spotify дозволяє керування лише з Premium"
        if status == 404:
            return "Немає активного пристрою. Відкрийте Spotify на телефоні чи комп'ютері"
        if status == 429:
            return "Spotify просить зачекати хвилину"
        return "Spotify не відповів, спробуйте ще раз"

    async def seek_track(self, position_ms: int) -> bool:
        """Перемотує поточний трек на позицію position_ms (Spotify Player Seek API)."""
        position_ms = max(0, int(position_ms))
        self.last_action_error = ""
        try:
            resp = await self._api("PUT", f"https://api.spotify.com/v1/me/player/seek?position_ms={position_ms}")
            ok = resp is not None and resp.status_code in (200, 204)
            if ok:
                self._cached_state["progress_ms"] = position_ms
                self._progress_ts = time.time()
                self._applied_seq = self._poll_seq  # відповіді, надіслані до перемотки, вже застарілі
                self._poll_seq += 1
                self._emit()
            else:
                self.last_action_error = self._explain_failure(resp)
            return ok
        except Exception as e:
            logger.warning("Spotify seek error: %s", e)
            self.last_action_error = self._explain_failure(None) if not self.is_linked() else "Spotify не відповів, спробуйте ще раз"
            return False

    async def player_action(self, action: str) -> bool:
        endpoint_map = {
            "next": ("POST", "https://api.spotify.com/v1/me/player/next"),
            "previous": ("POST", "https://api.spotify.com/v1/me/player/previous"),
            "play": ("PUT", "https://api.spotify.com/v1/me/player/play"),
            "pause": ("PUT", "https://api.spotify.com/v1/me/player/pause"),
        }
        self.last_action_error = ""
        if action not in endpoint_map:
            return False
        if not await self._ensure_access_token():
            self.last_action_error = self._explain_failure(None)
            return False

        # Оптимістичне оновлення: лампа й Студія реагують на клік одразу, не чекаючи відповіді Spotify
        now = time.time()
        self._action_lock_until = now + 2.5
        self._cached_state["progress_ms"] = self.get_cached_state().get("progress_ms", 0)
        self._progress_ts = now
        if action == "pause":
            self._cached_state["playing"] = False
        elif action == "play":
            self._cached_state["playing"] = True
        else:
            self._action_lock_until = now + 2.0
            self._switch_from_track = self._last_track_id
            self._cached_state["progress_ms"] = 0
            self._cached_state["playing"] = True
        self._emit()

        method, url = endpoint_map[action]
        try:
            resp = await self._api(method, url)
            ok = resp is not None and resp.status_code in (200, 204)
            if not ok and action == "play" and resp is not None and resp.status_code == 404:
                # Жоден пристрій не активний: вмикаємо перший доступний
                try:
                    dev_resp = await self._api("GET", "https://api.spotify.com/v1/me/player/devices", timeout=4.0)
                    devices = dev_resp.json().get("devices", []) if dev_resp is not None and dev_resp.status_code == 200 else []
                    dev_id = devices[0].get("id") if devices else None
                    if dev_id:
                        retry_resp = await self._api("PUT", f"https://api.spotify.com/v1/me/player/play?device_id={dev_id}")
                        ok = retry_resp is not None and retry_resp.status_code in (200, 204)
                        logger.info("Spotify resume on device %s: ok=%s", dev_id, ok)
                except Exception as dev_err:
                    logger.warning("Spotify device resume fallback error: %s", dev_err)
            if ok:
                if action in ("next", "previous"):
                    spawn(self._fast_track_switch_poll(self._last_track_id))
                return True
            self.last_action_error = self._explain_failure(resp)
        except Exception as action_err:
            logger.warning("Spotify player action HTTP error for '%s': %s", action, action_err)
            self.last_action_error = "Spotify не відповів, спробуйте ще раз"

        # Не вийшло: скасовуємо оптимістичний стан і показуємо справжній
        self._action_lock_until = 0.0
        self._switch_from_track = ""
        await self.fetch_current_playback(force=True)
        self._emit()
        return False

    @staticmethod
    def _create_vinyl_art_bytes(album_img_bytes: bytes, bpm: int = 120, energy: int = 65) -> Tuple[bytes, List[int], List[int], List[int], bool]:
        """
        Генерує кругле зображення вінілової платівки 136x136 px RGB565 (рівно 36992 байти)
        з оптимізованим LUT кешем (Zero CPU waste) та адаптивною палітрою Mood-True Ambient 3.0.
        """
        import numpy as np
        import colorsys

        lut = _get_vinyl_lut()
        dist = lut["dist"]
        sheen = lut["sheen"]
        spindle_mask = lut["spindle_mask"]
        ring_mask = lut["ring_mask"]
        vinyl_mask = lut["vinyl_mask"]
        outer_mask = lut["outer_mask"]
        groove_59 = lut["groove_59"]
        groove_63 = lut["groove_63"]
        dither_r = lut["dither_r"]
        dither_g = lut["dither_g"]
        dither_b = lut["dither_b"]
        cover_edge_weight = lut["cover_edge_weight"]

        size = 136
        canvas_arr = np.zeros((size, size, 3), dtype=np.float32)

        ambi_rgb = [54, 48, 44]
        ambi2_rgb = [38, 34, 32]
        ambi3_rgb = [78, 66, 54]
        is_mono = False

        try:
            with Image.open(io.BytesIO(album_img_bytes)) as raw_img:
                raw_rgb = raw_img.convert("RGB")

                enhanced = raw_rgb
                enhanced = ImageEnhance.Contrast(enhanced).enhance(1.15)
                enhanced = enhanced.filter(ImageFilter.UnsharpMask(radius=1.2, percent=125, threshold=3))

                # Масштабуємо обкладинку до 108x108 px (R = 54 px)
                rgb_img = ImageOps.fit(enhanced, (108, 108), method=Image.Resampling.LANCZOS)
                art_arr = np.asarray(rgb_img, dtype=np.float32)

                # Вставляємо обкладинку в центр 136x136 (відступ 14 px: 14..122)
                canvas_arr[14:122, 14:122] = art_arr

                # Кольоровий аналіз HSV (0.0 .. 1.0)
                norm_rgb = art_arr / 255.0
                max_c = np.max(norm_rgb, axis=2)
                min_c = np.min(norm_rgb, axis=2)
                delta = max_c - min_c

                v_chan = max_c
                s_chan = np.zeros_like(max_c)
                nz = max_c > 1e-5
                s_chan[nz] = delta[nz] / max_c[nz]

                h_chan = np.zeros_like(max_c)
                r_c = norm_rgb[:, :, 0]
                g_c = norm_rgb[:, :, 1]
                b_c = norm_rgb[:, :, 2]

                mask_r = nz & (delta > 1e-5) & (max_c == r_c)
                mask_g = nz & (delta > 1e-5) & (max_c == g_c)
                mask_b = nz & (delta > 1e-5) & (max_c == b_c)

                h_chan[mask_r] = ((g_c[mask_r] - b_c[mask_r]) / delta[mask_r]) % 6.0
                h_chan[mask_g] = ((b_c[mask_g] - r_c[mask_g]) / delta[mask_g]) + 2.0
                h_chan[mask_b] = ((r_c[mask_b] - g_c[mask_b]) / delta[mask_b]) + 4.0
                h_chan = (h_chan / 6.0) % 1.0

                mean_sat = float(np.mean(s_chan))
                mean_val = float(np.mean(v_chan))

                if mean_sat < 0.12:
                    # Чорно-біла / монохромна обкладинка -> Преміальний «Теплий графіт»
                    is_mono = True
                    ambi_rgb = [54, 48, 44]
                    ambi2_rgb = [38, 34, 32]
                    ambi3_rgb = [78, 66, 54]
                else:
                    is_mono = False
                    valid_mask = (v_chan >= 0.15) & (s_chan >= 0.15)
                    if np.sum(valid_mask) < 20:
                        valid_mask = (v_chan >= 0.08) & (s_chan >= 0.08)

                    # Застосовуємо просторовий крайній ваговий коефіцієнт обкладинки
                    weights = cover_edge_weight * (s_chan ** 1.2) * (v_chan ** 0.8)

                    h_valid = h_chan[valid_mask]
                    s_valid = s_chan[valid_mask]
                    v_valid = v_chan[valid_mask]
                    w_valid = weights[valid_mask]

                    if len(h_valid) > 0:
                        # 1. Primary: домінантний тон
                        bin_indices = np.clip((h_valid * 24.0).astype(int), 0, 23)
                        bin_weights = np.bincount(bin_indices, weights=w_valid, minlength=24)
                        best_bin = int(np.argmax(bin_weights))
                        h1 = (best_bin + 0.5) / 24.0

                        diff_h1 = np.abs(h_valid - h1)
                        circ_diff1 = np.minimum(diff_h1, 1.0 - diff_h1)

                        cluster1_mask = circ_diff1 <= (1.0 / 24.0)
                        if np.any(cluster1_mask):
                            raw_s = float(np.median(s_valid[cluster1_mask]))
                            raw_v = float(np.median(v_valid[cluster1_mask]))
                            # Виразний колір обкладинки із захистом від кислотного неону
                            s1 = float(np.clip(raw_s * 0.90, 0.28, 0.78))
                            v1 = float(np.clip(raw_v * 0.96, 0.54, 0.88))
                        else:
                            s1 = 0.48
                            v1 = 0.68

                        # Врахування настрою треку (реальний BPM, енергія та тональність обкладинки):
                        cur_bpm = bpm
                        cur_energy = energy

                        if cur_bpm < 95 or (cur_energy < 48 and mean_val < 0.35):
                            # Спокійний, інтимний лаунж: глибші оксамитові тони
                            s1 = float(np.clip(s1 * 0.88, 0.24, 0.68))
                            v1 = float(np.clip(v1 * 0.90, 0.48, 0.78))
                        elif cur_bpm > 126 or cur_energy > 72:
                            # Драйвовий, енергійний трек: насичений живий акцент
                            s1 = float(np.clip(s1 * 1.06, 0.32, 0.82))
                            v1 = float(np.clip(v1 * 1.05, 0.58, 0.90))

                        # 2. Secondary: реальний другий тон обкладинки або багата аналогова гармонія
                        mask2 = circ_diff1 >= (25.0 / 360.0)
                        if np.sum(mask2) >= 25:
                            b2 = np.clip((h_valid[mask2] * 24.0).astype(int), 0, 23)
                            w2 = np.bincount(b2, weights=w_valid[mask2], minlength=24)
                            h2 = (int(np.argmax(w2)) + 0.5) / 24.0
                            c2_mask = mask2 & (np.minimum(np.abs(h_valid - h2), 1.0 - np.abs(h_valid - h2)) <= (1.0 / 24.0))
                            if np.any(c2_mask):
                                s2 = float(np.clip(np.median(s_valid[c2_mask]) * 0.88, 0.24, 0.75))
                                v2 = float(np.clip(np.median(v_valid[c2_mask]) * 0.92, 0.48, 0.84))
                            else:
                                s2 = float(np.clip(s1 * 0.88, 0.24, 0.72))
                                v2 = float(np.clip(v1 * 0.90, 0.48, 0.82))
                        else:
                            h2 = (h1 + (18.0 / 360.0)) % 1.0
                            s2 = float(np.clip(s1 * 0.88, 0.24, 0.72))
                            v2 = float(np.clip(v1 * 0.90, 0.48, 0.82))

                        # 3. Tertiary: глибокий фоновий компаньйон обкладинки
                        h3 = (h1 - (18.0 / 360.0)) % 1.0
                        s3 = float(np.clip(s1 * 0.80, 0.20, 0.68))
                        v3 = float(np.clip(v1 * 0.82, 0.42, 0.76))

                        # Mood-True Ambient 3.0: збереження природної тональності без синтетичного неону
                        rgb1 = colorsys.hsv_to_rgb(h1, s1, v1)
                        rgb2 = colorsys.hsv_to_rgb(h2, s2, v2)
                        rgb3 = colorsys.hsv_to_rgb(h3, s3, v3)

                        ambi_rgb = [int(np.clip(rgb1[0] * 255.0, 0, 255)),
                                    int(np.clip(rgb1[1] * 255.0, 0, 255)),
                                    int(np.clip(rgb1[2] * 255.0, 0, 255))]
                        ambi2_rgb = [int(np.clip(rgb2[0] * 255.0, 0, 255)),
                                     int(np.clip(rgb2[1] * 255.0, 0, 255)),
                                     int(np.clip(rgb2[2] * 255.0, 0, 255))]
                        ambi3_rgb = [int(np.clip(rgb3[0] * 255.0, 0, 255)),
                                     int(np.clip(rgb3[1] * 255.0, 0, 255)),
                                     int(np.clip(rgb3[2] * 255.0, 0, 255))]
        except Exception as color_err:
            logger.debug("Spotify album color extraction fallback: %s", color_err)

        # 1. Spindle hole: r <= 4.0 px -> pure black #000000
        canvas_arr[spindle_mask] = [0.0, 0.0, 0.0]

        # 2. Ring near hole: 4.0 < r <= 6.0 px -> cover color (ambi_rgb)
        canvas_arr[ring_mask] = ambi_rgb

        # 3. Custom-pressed Colored Vinyl Rim: 54.0 < r <= 67.0 px -> tinted luxury vinyl
        tint_r = float(ambi_rgb[0]) * 0.22
        tint_g = float(ambi_rgb[1]) * 0.22
        tint_b = float(ambi_rgb[2]) * 0.22
        base_r = 14.0 + tint_r + sheen
        base_g = 14.0 + tint_g + sheen * 1.05
        base_b = 16.0 + tint_b + sheen * 1.15

        canvas_arr[vinyl_mask, 0] = np.clip(base_r[vinyl_mask], 10.0, 80.0)
        canvas_arr[vinyl_mask, 1] = np.clip(base_g[vinyl_mask], 10.0, 80.0)
        canvas_arr[vinyl_mask, 2] = np.clip(base_b[vinyl_mask], 10.0, 80.0)

        # Concentric grooves at r = 59.0 and r = 63.0
        canvas_arr[groove_59] = np.clip(canvas_arr[groove_59] * 0.7, 0.0, 255.0)
        canvas_arr[groove_63] = np.clip(canvas_arr[groove_63] * 0.7, 0.0, 255.0)

        # 4. Outer boundary: r > 67.0 px -> pure black #000000 (transparent mask)
        canvas_arr[outer_mask] = [0.0, 0.0, 0.0]

        # 5. Soft Bayer dithering on cover art (6.0 < r <= 54.0)
        art_mask = (dist > 6.0) & (dist <= 54.0)
        canvas_arr[art_mask, 0] = np.clip(canvas_arr[art_mask, 0] + dither_r[art_mask], 0.0, 255.0)
        canvas_arr[art_mask, 1] = np.clip(canvas_arr[art_mask, 1] + dither_g[art_mask], 0.0, 255.0)
        canvas_arr[art_mask, 2] = np.clip(canvas_arr[art_mask, 2] + dither_b[art_mask], 0.0, 255.0)

        # Global safety clip before uint16 cast
        canvas_arr = np.clip(canvas_arr, 0.0, 255.0)

        r_final = canvas_arr[:, :, 0].astype(np.uint16)
        g_final = canvas_arr[:, :, 1].astype(np.uint16)
        b_final = canvas_arr[:, :, 2].astype(np.uint16)

        r = (r_final & 0xF8) << 8
        g = (g_final & 0xFC) << 3
        b = b_final >> 3
        rgb565 = r | g | b

        # 100% захист від накривання пластинки фоном:
        # жоден внутрішній піксель вінілу не повинен мати прозорий ключ 0x0000!
        inside_mask = (dist <= 67.0)
        rgb565[(rgb565 == 0) & inside_mask] = 0x0821  # мінімальний оксамитовий чорний RGB565

        return rgb565.astype(">u2").tobytes(), ambi_rgb, ambi2_rgb, ambi3_rgb, is_mono

    @staticmethod
    def _create_cover_bytes(album_img_bytes: bytes) -> bytes:
        """Обкладинка на весь екран лампи: 240x240 RGB565, 115200 байтів. Дизеринг прибирає смуги на плавних переходах."""
        import numpy as np

        with Image.open(io.BytesIO(album_img_bytes)) as raw:
            img = ImageOps.fit(raw.convert("RGB"), (240, 240), method=Image.Resampling.LANCZOS)
        img = img.filter(ImageFilter.UnsharpMask(radius=0.8, percent=60, threshold=2))
        bayer = np.array([[0, 8, 2, 10], [12, 4, 14, 6], [3, 11, 1, 9], [15, 7, 13, 5]], dtype=np.uint16)
        noise = np.tile(bayer, (60, 60))
        rgb = np.asarray(img, dtype=np.uint16)
        r = np.minimum(rgb[:, :, 0] + noise // 2, 255) >> 3
        g = np.minimum(rgb[:, :, 1] + noise // 4, 255) >> 2
        b = np.minimum(rgb[:, :, 2] + noise // 2, 255) >> 3
        return ((r << 11) | (g << 5) | b).astype(">u2").tobytes()

    def _render_art(self, track_id: str, art: bytes, bpm: int, energy: int) -> Tuple[bytes, List[int], List[int], List[int], bool]:
        """Малює з одного завантаження і платівку, і обкладинку на весь екран."""
        entry = self._create_vinyl_art_bytes(art, bpm, energy)
        if track_id:
            self._remember(self._vinyl_cache, track_id, entry)
            try:
                self._remember(self._cover_cache, track_id, self._create_cover_bytes(art))
            except Exception as err:
                logger.warning("Full cover render error: %s", err)
        return entry

    def _has_art(self, track_id: str) -> bool:
        return track_id in self._vinyl_cache and track_id in self._cover_cache

    async def art_for_lamp(self, track_id: str) -> Optional[bytes]:
        """
        Усе, що лампа показує про трек, одним пакетом: «ART1», id (36 байтів), три кольори, is_mono, нулі до 64-го байта,
        платівка 136x136 і обкладинка 240x240. Лампа перемикає пісню, лише коли має пакет цілим.
        """
        if not track_id:
            return None
        for _ in range(60):
            if self._has_art(track_id) or self._rendering_track != track_id:
                break
            await asyncio.sleep(0.1)
        if not self._has_art(track_id):
            if track_id != self._cached_state.get("track_id"):
                return None
            # Після перезапуску сервера файл платівки є, а кешу з обкладинкою ще немає
            art = await self._download_cover_image([str(self._cached_state.get("cover_url") or "")])
            if not art:
                return None
            bpm, energy = int(self._cached_state.get("bpm") or 120), int(self._cached_state.get("energy") or 65)
            await asyncio.to_thread(self._render_art, track_id, art, bpm, energy)
            if not self._has_art(track_id):
                return None
        disc, *colors, is_mono = self._vinyl_cache[track_id]
        head = b"ART1" + track_id.encode("ascii", "ignore")[:35].ljust(36, b"\0")
        head += bytes(max(0, min(255, int(c))) for rgb in colors for c in rgb) + bytes([bool(is_mono)])
        return head.ljust(64, b"\0") + disc + self._cover_cache[track_id]

    async def ensure_cover_ready(self, track_id: str = "") -> Optional[bytes]:
        """Обкладинка поточного треку на весь екран. Для іншого треку не віддаємо нічого, щоб лампа не показала чужу."""
        current = str(self._cached_state.get("track_id") or "")
        if not current or (track_id and track_id != current):
            return None
        if current not in self._cover_cache:
            art = await self._download_cover_image([str(self._cached_state.get("cover_url") or "")])
            if not art:
                return None
            self._remember(self._cover_cache, current, await asyncio.to_thread(self._create_cover_bytes, art))
        return self._cover_cache.get(current)

    async def _fetch_track_bpm(self, track_id: str, title: str, artist: str) -> int:
        """Отримує точний BPM треку через Deezer API або повертає значення за замовчуванням (120)."""
        if track_id in self._bpm_cache:
            return self._bpm_cache[track_id]
        if not title:
            return 120
        clean_title = re.sub(r"\s*\(.*?\)|\s*\[.*?\]", "", title).strip()
        first_artist = artist.split(",")[0].strip() if artist else ""
        q = f"{clean_title} {first_artist}".strip()
        bpm = 120
        try:
            resp = await http_pool.get().get(
                "https://api.deezer.com/search",
                params={"q": q, "limit": 1},
                timeout=3.5,
            )
            if resp.status_code == 200:
                data = resp.json().get("data", [])
                if data:
                    dz_id = data[0].get("id")
                    if dz_id:
                        tr_resp = await http_pool.get().get(f"https://api.deezer.com/track/{dz_id}", timeout=3.5)
                        if tr_resp.status_code == 200:
                            val = float(tr_resp.json().get("bpm") or 0.0)
                            if 45.0 <= val <= 220.0:
                                bpm = int(round(val))
        except Exception as err:
            logger.debug("Deezer BPM fetch fallback: %s", err)
        if len(self._bpm_cache) > 50:
            self._bpm_cache.pop(next(iter(self._bpm_cache)))
        self._bpm_cache[track_id] = bpm
        return bpm

    def _calc_song_energy(self, bpm: int, progress_ms: int, duration_ms: int) -> int:
        """Розрахунок динамічної енергії треку (30..95) за BPM та прогресом пісні."""
        if duration_ms <= 0:
            return 50
        import math
        prog_frac = max(0.0, min(1.0, float(progress_ms) / float(duration_ms)))
        base = int(min(70, max(30, (bpm or 120) * 0.45)))
        arc = int(math.sin(prog_frac * math.pi) * 25.0)
        return min(95, max(25, base + arc))

    @staticmethod
    def _parse_player(data: Dict[str, Any]) -> Dict[str, Any]:
        """Зводить трек, подкаст або локальний файл зі Spotify API до одного вигляду."""
        item = data.get("item") or {}
        show = item.get("show") or {}
        images = (item.get("album") or {}).get("images") or item.get("images") or show.get("images") or []
        urls = [im.get("url", "") for im in images if im.get("url")]
        # 300x300 (друге зображення) достатньо для платівки 136 px і вантажиться швидше
        cover = urls[1] if len(urls) > 1 else (urls[0] if urls else "")
        artists = [a.get("name", "") for a in item.get("artists") or [] if a.get("name")]
        track_id = item.get("id") or ""
        if not track_id and item.get("uri"):
            import zlib
            track_id = f"local{zlib.crc32(str(item['uri']).encode('utf-8')) & 0xFFFFFFFF:08x}"
        return {
            "track_id": str(track_id)[:32],
            "title": str(item.get("name") or "")[:120],
            "artist": (", ".join(artists) or str(show.get("name") or ""))[:90],
            "cover_url": cover,
            "cover_candidates": [cover] + [u for u in urls if u != cover] if cover else [],
            "progress_ms": int(data.get("progress_ms") or 0),
            "duration_ms": int(item.get("duration_ms") or 0),
            "playing": bool(data.get("is_playing", False)),
            "repeat_one": data.get("repeat_state") == "track",
        }

    async def fetch_current_playback(self, force: bool = False) -> Dict[str, Any]:
        """Опитує Spotify про поточний трек. Частоту обмежує _last_poll_time, прогрес рахується від _progress_ts."""
        if not self.is_linked():
            return self.get_cached_state()

        now = time.time()
        if self._rate_limited_until > now:
            return self.get_cached_state()

        min_poll_interval = self._poll_interval()
        if not force and (now - self._last_poll_time < min_poll_interval):
            return self.get_cached_state()
        self._last_poll_time = now
        self._poll_seq += 1
        seq = self._poll_seq

        try:
            resp = await self._api(
                "GET", "https://api.spotify.com/v1/me/player?additional_types=track,episode", timeout=4.5
            )
            if resp is None or seq <= self._applied_seq:
                return self.get_cached_state()

            if resp.status_code == 429:
                try:
                    retry_after = min(86400, max(1, int(float(resp.headers.get("Retry-After", 60)))))
                except (TypeError, ValueError):
                    retry_after = 60
                # Музика при цьому грає далі, тому стан не чіпаємо
                self._rate_limited_until = time.time() + retry_after
                logger.warning("Spotify API 429 Rate Limit! Cooldown for %d seconds", retry_after)
                return self.get_cached_state()

            if resp.status_code == 204 or (resp.status_code == 200 and not resp.content):
                self._applied_seq = seq
                if time.time() >= self._action_lock_until:
                    self._set_paused()
                return self.get_cached_state()

            if resp.status_code == 403:
                # Акаунт прибрали зі списку додатка. Ліміт запитів спільний для всіх ламп, тож не витрачаємо його марно
                self._rate_limited_until = time.time() + 600.0
                logger.warning("Spotify refuses this account (HTTP 403), next try in 10 minutes")
                return self.get_cached_state()

            if resp.status_code != 200:
                logger.debug("Spotify player returned HTTP %s", resp.status_code)
                return self.get_cached_state()

            self._applied_seq = seq
            await self._apply_player(self._parse_player(resp.json()), (now + time.time()) / 2.0)
        except Exception as e:
            logger.warning("Spotify playback poll error: %s", e)

        return self.get_cached_state()

    def _set_paused(self) -> None:
        if not self._cached_state.get("playing"):
            return
        self._cached_state["progress_ms"] = self.get_cached_state().get("progress_ms", 0)
        self._cached_state["playing"] = False
        self._progress_ts = time.time()
        self._emit()

    async def _apply_player(self, cur: Dict[str, Any], measured_at: float) -> None:
        """Застосовує відповідь Spotify: спершу назва й прогрес, потім обкладинка та кольори."""
        track_id = cur["track_id"]
        locked = time.time() < self._action_lock_until
        if not track_id:
            # Реклама або приватний сеанс: назви немає, лишаємо останній трек на паузі
            if not locked:
                self._set_paused()
            return
        if locked and track_id == self._switch_from_track and cur["progress_ms"] > 3000:
            return  # Spotify ще не встиг перемкнути трек, це дані про попередній
        if track_id != self._switch_from_track:
            self._switch_from_track = ""

        was_playing = bool(self._cached_state.get("playing"))
        is_playing = was_playing if locked else cur["playing"]
        expected_ms = self.get_cached_state().get("progress_ms", 0)
        track_changed = track_id != self._last_track_id
        bpm = self._bpm_cache.get(track_id, 120)

        self._last_track_id = track_id
        self._cached_state.update({
            "playing": is_playing,
            "title": cur["title"],
            "artist": cur["artist"],
            "track_id": track_id,
            "cover_url": cur["cover_url"],
            "progress_ms": cur["progress_ms"],
            "duration_ms": cur["duration_ms"],
            "bpm": bpm,
            "energy": self._calc_song_energy(bpm, cur["progress_ms"], cur["duration_ms"]),
        })
        self._progress_ts = measured_at
        if track_changed or cur["repeat_one"]:
            self._next_track = None
        if track_id in self._vinyl_cache:
            self._apply_vinyl_colors(*self._vinyl_cache[track_id][1:])
        seeked = is_playing and abs(cur["progress_ms"] - expected_ms) > 2500
        self._emit(to_box=track_changed or is_playing != was_playing or seeked)

        if track_changed:
            self._art_retry_at = 0.0
            self._art_fail_count = 0
        vinyl_missing = self._vinyl_track_id != track_id or not os.path.exists(self.vinyl_path())
        if vinyl_missing and cur["cover_url"] and time.time() >= self._art_retry_at:
            await self._refresh_vinyl(cur)
        elif track_changed and not cur["cover_url"]:
            empty = self._empty_state()
            self._apply_vinyl_colors(empty["ambi_rgb"], empty["ambi2_rgb"], empty["ambi3_rgb"], False)
            self._emit()
        if track_changed:
            self._save_last_state()
        # Чергу могли змінити, поки грала пісня, тому ще раз дивимось у неї під самий кінець
        near_end = is_playing and cur["duration_ms"] - cur["progress_ms"] < 15000 and self._queue_checked != track_id
        if near_end:
            self._queue_checked = track_id
        if (track_changed or near_end) and not cur["repeat_one"]:
            spawn(self._prefetch_next_queue_track())

    async def _refresh_vinyl(self, cur: Dict[str, Any]) -> None:
        """Готує платівку поточного треку (кеш або рендер) і повідомляє лампу про кольори. Саму обкладинку вона просить сама."""
        self._rendering_track = cur["track_id"]
        try:
            await self._prepare_vinyl(cur)
        finally:
            if self._rendering_track == cur["track_id"]:
                self._rendering_track = ""

    async def _prepare_vinyl(self, cur: Dict[str, Any]) -> None:
        track_id = cur["track_id"]
        entry = self._vinyl_cache.get(track_id)
        if entry is None:
            art_bytes, track_bpm = await asyncio.gather(
                self._download_cover_image(cur["cover_candidates"]),
                self._fetch_track_bpm(track_id, cur["title"], cur["artist"]),
                return_exceptions=True,
            )
            if not isinstance(track_bpm, int):
                track_bpm = self._bpm_cache.get(track_id, 120)
            if isinstance(art_bytes, (bytes, bytearray)) and art_bytes:
                energy = self._calc_song_energy(track_bpm, cur["progress_ms"], cur["duration_ms"])
                try:
                    entry = await asyncio.to_thread(self._render_art, track_id, bytes(art_bytes), track_bpm, energy)
                except Exception as err:
                    self._last_vinyl_error = f"render_{type(err).__name__}: {err}"[:120]
                    logger.warning("Vinyl render error: %s", err)
            if entry is None:
                # Обкладинка не завантажилась: пробуємо пізніше, а не з кожним опитуванням
                self._art_fail_count += 1
                self._art_retry_at = time.time() + min(300.0, 10.0 * (2 ** min(self._art_fail_count, 5)))
                return
            memory_guard.schedule_lazy_trim(5.0)

        if self._cached_state.get("track_id") != track_id:
            return  # трек уже інший, ця платівка лишається в кеші
        self._art_fail_count = 0
        self._last_vinyl_error = ""
        await self._store_vinyl(track_id, entry[0])
        self._cached_state["bpm"] = self._bpm_cache.get(track_id, 120)
        self._apply_vinyl_colors(*entry[1:])
        self._emit()
        self._save_last_state()

    def _poll_interval(self) -> float:
        """Пісню, яку перемкнули на телефоні, помічаємо лише опитуванням, тому поки на музику дивляться, питаємо частіше."""
        now = time.time()
        if self._cached_state.get("playing"):
            self._eager_since = now
            return 2.5 if self._hub_active else 3.5
        if not self._hub_active:
            return 7.0
        # Play найчастіше натискають невдовзі після паузи: тоді екран має ожити майже одразу
        idle = now - self._eager_since
        return 1.5 if idle < 180.0 else 2.5 if idle < 1800.0 else 5.0

    def _seconds_left(self) -> float:
        st = self.get_cached_state()
        if not st.get("playing") or not st.get("duration_ms"):
            return 3600.0
        return (st["duration_ms"] - st.get("progress_ms", 0)) / 1000.0

    def is_near_end(self) -> bool:
        return self._seconds_left() < 3.5

    def next_poll_delay(self) -> float:
        """Через скільки секунд варто опитати Spotify знову: під кінець пісні швидше, щоб зловити зміну треку."""
        if self.is_near_end():
            return max(1.0, self._seconds_left() + 0.4)
        # Щойно могли опитати через звіт лампи: рахуємо від того разу, щоб пауза між запитами не подвоїлась
        interval = self._poll_interval()
        left = interval - (time.time() - self._last_poll_time)
        return max(0.3, left) if 0.0 < left <= interval else interval

    async def get_sync_state(
        self,
        box_screen: int,
        box_unread: bool,
        box_led_mode: int,
    ) -> Dict[str, Any]:
        """
        Zero-Idle Умова для апаратної плати (ESP32):
        Якщо box_screen != 2 (не Хаб) АБО box_unread == True (є повідомлення),
        І box_led_mode != 11 (не Spotify AmbiLight) — 0 HTTP-запитів, відповідь за 0.00 мс!
        """
        hub_active = (box_screen == 2) and (not box_unread)
        ambi_active = (box_led_mode == 11)
        if (hub_active or ambi_active) and not self._hub_active:
            self._eager_since = time.time()
        self._hub_active = hub_active or ambi_active
        dash_active = False
        try:
            from app.core.events import realtime_hub
            dash_active = realtime_hub.is_watched
        except Exception as check_err:
            logger.debug("Failed checking active dashboard count: %s", check_err)

        if not hub_active and not ambi_active and not dash_active:
            return self.get_cached_state()

        return await self.fetch_current_playback()

    def get_cached_state(self) -> Dict[str, Any]:
        st = dict(self._cached_state)
        st["linked"] = self.is_linked()
        if st.get("playing") and self._progress_ts > 0:
            elapsed_ms = max(0, int((time.time() - self._progress_ts) * 1000))
            cur_prog = st.get("progress_ms", 0) + elapsed_ms
            dur = st.get("duration_ms", 0)
            if dur > 0 and cur_prog >= dur:
                # Трек дограв: чекаємо на наступний, і лише якщо відповіді довго немає, показуємо паузу
                st["playing"] = cur_prog < dur + self.END_OF_TRACK_GRACE_MS
                cur_prog = dur
            st["progress_ms"] = cur_prog
        return st


spotify_service: SpotifyService = PerLamp(SpotifyService)  # type: ignore[assignment]
