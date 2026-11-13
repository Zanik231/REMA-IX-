"""Подключение: аргументы CLI > REMA_DB_* > значения по умолчанию."""
import os
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DB_CONFIG = {
    "host": os.getenv("REMA_DB_HOST", "localhost"),
    "database": os.getenv("REMA_DB_NAME", "land_plots_db"),
    "user": os.getenv("REMA_DB_USER", "postgres"),
    "password": os.getenv("REMA_DB_PASSWORD", os.getenv("PGPASSWORD", "")),
    "port": int(os.getenv("REMA_DB_PORT", "5432")),
    "client_encoding": "UTF8",
    "connect_timeout": 10,
}
