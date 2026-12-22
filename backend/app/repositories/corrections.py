import json
import threading
from datetime import datetime, timezone
from typing import Any

from ..config import settings
from ..db import fetch_all, get_connection

_sync_lock = threading.Lock()
_json_imported = False


def _iso_z(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _ensure_json_imported() -> None:
    global _json_imported
    if _json_imported:
        return
    with _sync_lock:
        if _json_imported:
            return
        try:
            with open(settings.corrections_file, encoding="utf-8") as handle:
                items = json.load(handle)
        except FileNotFoundError:
            items = []
        except Exception:
            items = []

        if isinstance(items, list) and items:
            with get_connection() as connection:
                with connection.transaction():
                    for item in items:
                        if not isinstance(item, dict) or not item.get("id"):
                            continue
                        connection.execute(
                            """
                            INSERT INTO corrections (id, listing_id, message, status, created_at, reviewed_at)
                            VALUES (%s, %s, %s, %s, COALESCE(%s::timestamptz, NOW()), %s::timestamptz)
                            ON CONFLICT (id) DO NOTHING
                            """,
                            (
                                str(item["id"]),
                                str(item.get("listingId") or ""),
                                str(item.get("message") or ""),
                                str(item.get("status") or "pending"),
                                item.get("createdAt"),
                                item.get("reviewedAt"),
                            ),
                        )
        _json_imported = True


def insert_correction(correction_id: str, listing_id: str, message: str) -> str:
    _ensure_json_imported()
    with get_connection() as connection:
        with connection.transaction():
            connection.execute(
                """
                INSERT INTO corrections (id, listing_id, message, status)
                VALUES (%s, %s, %s, 'pending')
                """,
                (correction_id, listing_id, message),
            )
    return correction_id


def list_all_corrections() -> list[dict[str, Any]]:
    _ensure_json_imported()
    rows = fetch_all(
        """
        SELECT id, listing_id, message, status, created_at, reviewed_at
        FROM corrections
        ORDER BY created_at DESC, id DESC
        """
    )
    result: list[dict[str, Any]] = []
    for row in rows:
        item: dict[str, Any] = {
            "id": row["id"],
            "listingId": row["listing_id"],
            "message": row["message"],
            "createdAt": _iso_z(row["created_at"]),
            "status": row["status"],
        }
        reviewed = _iso_z(row.get("reviewed_at"))
        if reviewed is not None:
            item["reviewedAt"] = reviewed
        result.append(item)
    return result


def review_pending_correction(correction_id: str, status: str) -> bool:
    _ensure_json_imported()
    with get_connection() as connection:
        with connection.transaction():
            row = connection.execute(
                """
                UPDATE corrections
                SET status = %s, reviewed_at = NOW()
                WHERE id = %s AND status = 'pending'
                RETURNING id
                """,
                (status, correction_id),
            ).fetchone()
            return row is not None