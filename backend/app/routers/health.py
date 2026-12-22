"""Health controller."""

import logging

from fastapi import APIRouter
from fastapi.responses import JSONResponse

from ..schemas.system import HealthStatus
from ..services.health import health_status

logger = logging.getLogger(__name__)

router = APIRouter(tags=["health"])


@router.get("/health", response_model=HealthStatus)
def health():
    try:
        payload = health_status()
    except Exception:
        logger.exception("Health check: PostgreSQL is unavailable")
        return JSONResponse(
            status_code=503,
            content={"status": "error", "database": "unavailable"},
        )

    if payload is None:
        return JSONResponse(
            status_code=503,
            content={"status": "error", "database": "unavailable"},
        )
    return payload
