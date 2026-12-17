"""Correction request storage and validation backed by PostgreSQL."""

from __future__ import annotations

import re
import uuid
from typing import Any

from ..repositories import corrections as corrections_repo

LISTING_ID_PATTERN = re.compile(r"^\d{1,30}$")


def _listing_id_text(value: Any) -> str | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


def validate_create(
    listing_id: Any, message: Any
) -> tuple[str, str] | None:
    listing_text = _listing_id_text(listing_id)
    if listing_text is None or not LISTING_ID_PATTERN.match(listing_text):
        return None
    if not isinstance(message, str):
        return None
    trimmed = message.strip()
    if not 5 <= len(trimmed) <= 1000:
        return None
    return listing_text, trimmed


def create_correction(listing_id: str, message: str) -> str:
    return corrections_repo.insert_correction(str(uuid.uuid4()), listing_id, message)


def list_corrections() -> list[dict[str, Any]]:
    return corrections_repo.list_all_corrections()


def review_correction(correction_id: Any, status: str) -> bool:
    if not isinstance(correction_id, str) or not correction_id.strip():
        return False
    return corrections_repo.review_pending_correction(correction_id, status)