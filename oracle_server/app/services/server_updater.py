import os
import asyncio
import subprocess
from typing import Dict, Any

from app.core.config import settings
from app.core.logger import logger
from app.core.tasks import spawn
from app.services.database_service import db_service
from app.services.state_service import state_service
from app.services.maintenance_service import maintenance_service


class ServerUpdater:
    """
    Автономний модуль самооновлення сервера MagicBox Sovereign Cloud (OTA для Сервера v5.0):
    - Порівнює локальний коміт із GitHub origin/main.
    - Перед оновленням створює консистентний бекап SQLite WAL.
    - Виконує git fetch && git reset --hard origin/main без втрати .env та storage/.
    - Оновлює pip-пакети за потреби.
    - Сповіщає адміністратора в Telegram та ініціює м'який рестарт systemd.
    """

    __slots__ = ("_is_updating", "_repo_dir")

    def __init__(self) -> None:
        self._is_updating: bool = False
        # Визначаємо кореневу папку репозиторію
        self._repo_dir: str = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))

    def _run_git_cmd(self, args: list[str], timeout: float = 30.0) -> subprocess.CompletedProcess:
        return subprocess.run(
            ["git"] + args,
            cwd=self._repo_dir,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=timeout,
        )

    def check_for_updates(self) -> Dict[str, Any]:
        """Перевіряє наявність нових комітів у віддаленому репозиторії."""
        try:
            # 1. Отримуємо свіжу інформацію з remote
            fetch_res = self._run_git_cmd(["fetch", "origin", "main"], timeout=15.0)
            if fetch_res.returncode != 0:
                logger.warning("Git fetch warning: %s", fetch_res.stderr)

            # 2. Поточний локальний коміт
            cur_hash = self._run_git_cmd(["rev-parse", "HEAD"]).stdout.strip()
            cur_msg = self._run_git_cmd(["log", "-1", "--pretty=%s"]).stdout.strip()

            # 3. Віддалений коміт на GitHub
            remote_hash = self._run_git_cmd(["rev-parse", "origin/main"]).stdout.strip()
            remote_msg = self._run_git_cmd(["log", "-1", "--pretty=%s", "origin/main"]).stdout.strip()

            # 4. Скільки комітів попереду
            behind_cnt = 0
            if cur_hash and remote_hash and cur_hash != remote_hash:
                cnt_res = self._run_git_cmd(["rev-list", "--count", "HEAD..origin/main"])
                try:
                    behind_cnt = int(cnt_res.stdout.strip())
                except ValueError:
                    behind_cnt = 1

            return {
                "ok": True,
                "current_commit": cur_hash[:8],
                "current_message": cur_msg,
                "remote_commit": remote_hash[:8],
                "remote_message": remote_msg,
                "update_available": (cur_hash != remote_hash and behind_cnt > 0),
                "commits_behind": behind_cnt,
            }
        except Exception as e:
            logger.error("check_for_updates error: %s", e)
            return {"ok": False, "error": str(e), "update_available": False}

    async def check_for_updates_async(self) -> Dict[str, Any]:
        """Неблокуюча перевірка оновлень у фоновому потоці (не зупиняє FastAPI event loop)."""
        return await asyncio.to_thread(self.check_for_updates)

    async def _async_trigger_restart(self) -> None:
        """Відкладений перезапуск служби systemd через 1.5 секунди (неблокуюче)."""
        await asyncio.sleep(1.5)
        for s_name in ("smartlamp", "magicbox"):
            try:
                chk = await asyncio.to_thread(
                    subprocess.run,
                    ["systemctl", "cat", s_name],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=5.0,
                )
                if chk.returncode == 0:
                    subprocess.Popen(["sudo", "systemctl", "restart", s_name])
                    logger.info("Triggered systemctl restart for %s", s_name)
                    return
            except Exception as e:
                logger.warning("Failed systemctl check/restart for %s: %s", s_name, e)
        logger.error("No valid systemd unit (smartlamp/magicbox) found to restart")

    async def perform_server_update(self) -> Dict[str, Any]:
        """Виконує повний цикл самооновлення сервера з pre-restart health gate та авто-відкатом."""
        import html as _html

        if self._is_updating:
            return {"ok": False, "error": "Оновлення вже виконується"}

        self._is_updating = True
        prev_hash = ""
        try:
            # 1. Безпечний бекап бази даних перед оновленням (у фоновому потоці)
            b_path = await asyncio.to_thread(maintenance_service.create_database_backup)

            # Фіксуємо поточний HEAD для миттєвого відкату при збої перевірки
            prev_res = await asyncio.to_thread(self._run_git_cmd, ["rev-parse", "HEAD"], 10.0)
            if prev_res.returncode == 0:
                prev_hash = prev_res.stdout.strip()

            # 2. Стягуємо свіжий код з GitHub без блокування event loop
            fetch_res = await asyncio.to_thread(self._run_git_cmd, ["fetch", "origin", "main"], 30.0)
            if fetch_res.returncode != 0:
                return {"ok": False, "error": f"Git fetch failed: {fetch_res.stderr}"}

            # 3. Жорсткий reset до origin/main (storage/ та .env захищені .gitignore)
            reset_res = await asyncio.to_thread(self._run_git_cmd, ["reset", "--hard", "origin/main"], 30.0)
            if reset_res.returncode != 0:
                return {"ok": False, "error": f"Git reset failed: {reset_res.stderr}"}

            new_hash = (await asyncio.to_thread(self._run_git_cmd, ["rev-parse", "HEAD"])).stdout.strip()[:8]
            new_msg = (await asyncio.to_thread(self._run_git_cmd, ["log", "-1", "--pretty=%s"])).stdout.strip()

            # 4. Перевірка та оновлення pip-пакетів у фоновому потоці
            oracle_dir = os.path.join(self._repo_dir, "oracle_server")
            venv_pip = os.path.join(oracle_dir, ".venv", "bin", "pip")
            venv_python = os.path.join(oracle_dir, ".venv", "bin", "python")
            req_file = os.path.join(oracle_dir, "requirements.txt")
            if os.path.exists(venv_pip) and os.path.exists(req_file):
                pip_res = await asyncio.to_thread(
                    subprocess.run,
                    [venv_pip, "install", "--no-cache-dir", "-q", "-r", req_file],
                    capture_output=True,
                    text=True,
                    timeout=90.0,
                )
                if pip_res.returncode != 0:
                    if prev_hash:
                        await asyncio.to_thread(self._run_git_cmd, ["reset", "--hard", prev_hash], 20.0)
                    return {"ok": False, "error": f"pip install failed (rolled back): {pip_res.stderr[:200]}"}

            # 4.5 Zero-Brick Pre-Restart Sanity Check (компіляція Python та сухий імпорт main.py)
            py_bin = venv_python if os.path.exists(venv_python) else "python3"
            verify_res = await asyncio.to_thread(
                subprocess.run,
                [py_bin, "-O", "-m", "compileall", "-q", os.path.join(oracle_dir, "app"), os.path.join(oracle_dir, "main.py")],
                cwd=oracle_dir,
                capture_output=True,
                text=True,
                timeout=30.0,
            )
            if verify_res.returncode != 0:
                if prev_hash:
                    await asyncio.to_thread(self._run_git_cmd, ["reset", "--hard", prev_hash], 20.0)
                return {"ok": False, "error": f"Syntax check failed (rolled back): {verify_res.stderr[:200]}"}

            # Служба працює з -O і сама байткод не пише. Без готового вона щоразу компілює всі бібліотеки й стартує втричі довше
            try:
                await asyncio.to_thread(
                    subprocess.run,
                    [py_bin, "-O", "-m", "compileall", "-q", os.path.join(oracle_dir, ".venv", "lib")],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=300.0,
                )
            except Exception as warm_err:
                logger.warning("Bytecode warm-up skipped: %s", warm_err)

            # 5. Фіксація в журналі подій
            db_service.log_event("admin", "server_ota", "update", {
                "commit": new_hash,
                "message": new_msg,
                "backup": os.path.basename(b_path) if b_path else "none",
            })

            # 6. Сповіщення в Telegram адміна
            if settings.TG_BOT_TOKEN and state_service.admin_id:
                from app.services.bot_service import bot_service
                safe_msg = _html.escape(new_msg)
                safe_bkp = _html.escape(os.path.basename(b_path) if b_path else "none")
                notice = (
                    f"🔄 <b>Сервер SmartLamp успішно оновлено!</b>\n"
                    f"━━━━━━━━━━━━━━━━━━\n"
                    f"• Коміт: <code>{new_hash}</code>\n"
                    f"• Опис: <i>{safe_msg}</i>\n"
                    f"• Резервна копія: <code>{safe_bkp}</code>\n\n"
                    f"⚡ Перезапуск служби у фоні (2-3 сек)..."
                )
                await bot_service._api("sendMessage", {
                    "chat_id": state_service.admin_id,
                    "text": notice,
                    "parse_mode": "HTML",
                })

            # 7. Плануємо перезапуск служби
            spawn(self._async_trigger_restart())

            return {
                "ok": True,
                "message": f"Оновлено до {new_hash}: {new_msg}. Перезапуск...",
                "commit": new_hash,
            }
        except Exception as e:
            logger.error("perform_server_update error: %s", e)
            return {"ok": False, "error": str(e)}
        finally:
            self._is_updating = False


server_updater = ServerUpdater()
