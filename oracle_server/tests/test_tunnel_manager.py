"""Тунель не повинен повертати стару адресу, коли в сервера є власний домен."""
import tunnel_manager


def _switch(tmp_path, monkeypatch, current):
    env = tmp_path / ".env"
    env.write_text(f"PUBLIC_SERVER_URL={current}\nGOOGLE_REDIRECT_URI={current}/cb\n", encoding="utf-8")
    monkeypatch.setattr(tunnel_manager, "ENV_PATH", str(env))
    monkeypatch.setattr(tunnel_manager, "update_telegram_menu_button", lambda *a: None)
    monkeypatch.setattr(tunnel_manager.subprocess, "run", lambda *a, **k: None)
    tunnel_manager.update_env_url("https://new.ngrok-free.dev")
    return env.read_text(encoding="utf-8")


def test_own_domain_is_kept(tmp_path, monkeypatch):
    assert "ngrok" not in _switch(tmp_path, monkeypatch, "https://lamp.example.com")


def test_old_tunnel_or_empty_address_is_replaced(tmp_path, monkeypatch):
    for old in ("https://old.ngrok-free.dev", "https://abc.lhr.life", "http://127.0.0.1:8000", ""):
        assert "PUBLIC_SERVER_URL=https://new.ngrok-free.dev" in _switch(tmp_path, monkeypatch, old)
