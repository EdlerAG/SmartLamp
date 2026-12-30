"""Тести стирають лампи, події й прошивки, тож ніколи не працюють зі справжнім сховищем."""
import os
import tempfile

os.environ["STORAGE_DIR"] = tempfile.mkdtemp(prefix="smartlamp-tests-")
