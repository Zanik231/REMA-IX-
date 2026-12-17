"""Health business logic."""

from typing import Any

from ..config import settings
from ..repositories import health as health_repository


def health_status() -> dict[str, Any] | None:
    row = health_repository.fetch_health()
    if row is None:
        return None
    return {
        "status": "ok",
        "database": "connected",
        "marketSupplyCount": int(row["market_supply_count"]),
        "mediaDir": settings.media_dir,
    }
