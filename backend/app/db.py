import logging
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator, Sequence

import psycopg
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from .config import settings

logger = logging.getLogger(__name__)
MIGRATIONS_DIR = Path(__file__).resolve().parent.parent / "migrations"

_pool_lock = threading.Lock()
_pool: ConnectionPool | None = None


def _get_pool() -> ConnectionPool:
    global _pool
    if _pool is None:
        with _pool_lock:
            if _pool is None:
                pool = ConnectionPool(
                    conninfo=settings.database_url,
                    min_size=2,
                    max_size=10,
                    open=False,
                    kwargs={"row_factory": dict_row, "connect_timeout": 5},
                )
                pool.open(wait=True)
                _pool = pool
    return _pool


def close_pool() -> None:
    global _pool
    with _pool_lock:
        if _pool is not None:
            _pool.close()
            _pool = None


@contextmanager
def get_connection() -> Iterator[psycopg.Connection]:
    with _get_pool().connection() as connection:
        yield connection


def fetch_one(query: str, params: Sequence[Any] | None = None) -> dict[str, Any] | None:
    with get_connection() as connection:
        with connection.cursor() as cursor:
            cursor.execute(query, params)
            return cursor.fetchone()


def fetch_all(query: str, params: Sequence[Any] | None = None) -> list[dict[str, Any]]:
    with get_connection() as connection:
        with connection.cursor() as cursor:
            cursor.execute(query, params)
            return cursor.fetchall()


def execute(query: str, params: Sequence[Any] | None = None) -> int:
    with get_connection() as connection:
        with connection.transaction():
            with connection.cursor() as cursor:
                cursor.execute(query, params)
                return cursor.rowcount


def execute_returning(query: str, params: Sequence[Any] | None = None) -> dict[str, Any] | None:
    with get_connection() as connection:
        with connection.transaction():
            with connection.cursor() as cursor:
                cursor.execute(query, params)
                return cursor.fetchone()


def apply_migrations() -> None:
    if not MIGRATIONS_DIR.exists():
        logger.warning("Migrations directory does not exist: %s", MIGRATIONS_DIR)
        return

    sql_files = sorted(MIGRATIONS_DIR.glob("*.sql"))
    if not sql_files:
        return

    last_error: Exception | None = None
    for attempt in range(1, 6):
        try:
            with get_connection() as connection:
                with connection.transaction():
                    connection.execute(
                        """
                        CREATE TABLE IF NOT EXISTS schema_migrations (
                            filename TEXT PRIMARY KEY,
                            applied_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
                        )
                        """
                    )
                    for sql_file in sql_files:
                        exists = connection.execute(
                            "SELECT 1 FROM schema_migrations WHERE filename = %s",
                            (sql_file.name,),
                        ).fetchone()
                        if exists:
                            continue
                        sql_text = sql_file.read_text(encoding="utf-8")
                        connection.execute(sql_text)
                        connection.execute(
                            "INSERT INTO schema_migrations (filename) VALUES (%s) ON CONFLICT DO NOTHING",
                            (sql_file.name,),
                        )
                        logger.info("Applied migration: %s", sql_file.name)
            return
        except Exception as exc:
            last_error = exc
            logger.warning("Migration attempt %s/5 failed: %s", attempt, exc)
            time.sleep(1.5)

    if last_error is not None:
        raise last_error