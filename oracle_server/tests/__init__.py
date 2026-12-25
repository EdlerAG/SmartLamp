"""Тести працюють із вигаданими Telegram id: справжні задають лише в .env на сервері."""
import os

os.environ.setdefault("TG_ADMIN_ID", "100000001")
os.environ.setdefault("TG_GIRL_ID", "200000002")
