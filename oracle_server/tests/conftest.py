"""Тести стирають лампи, події й прошивки, тож ніколи не працюють зі справжнім сховищем і справжніми ключами."""
import os
import tempfile

# Своя тимчасова тека в кожного запуску: інакше паралельні запуски псують одне одному гіфки
tempfile.tempdir = os.environ["STORAGE_DIR"] = tempfile.mkdtemp(prefix="smartlamp-tests-")
os.environ["TG_BOT_TOKEN"] = ""
for service in ("SPOTIFY", "GOOGLE"):
    os.environ[f"{service}_CLIENT_ID"] = os.environ[f"{service}_CLIENT_SECRET"] = "test"
