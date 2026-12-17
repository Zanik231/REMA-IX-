"""Report controller."""

import logging

from fastapi import APIRouter, Query
from fastapi.responses import JSONResponse

from ..repositories.listings import fetch_listing_rows
from ..schemas.reports import ReportMessage, ReportQuery, ReportResult
from ..schemas.system import TotalCount
from ..services import cache
from ..services.listings import (
    DB_ERROR_MESSAGE,
    normalize_rows,
    normalize_section,
)
from ..services.market_reports import InvalidPeriod, calculate_report
from ..services.reports import total_count as count_section

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/report", tags=["reports"])


@router.get("/total-count", response_model=TotalCount)
def total_count(section: str = Query(default="land")):
    normalized_section = normalize_section(section or "land")
    try:
        total = cache.get_or_set(
            f"report:total:{normalized_section}",
            30.0,
            lambda: count_section(normalized_section),
        )
    except Exception:
        logger.exception("Total count: PostgreSQL query failed")
        return JSONResponse(status_code=503, content={"message": DB_ERROR_MESSAGE})

    return {"total": total}


@router.post("/calculate", response_model=ReportResult | ReportMessage)
def calculate(form: ReportQuery | None = None):
    data = form.model_dump() if form is not None else {}
    sec = normalize_section(data.get("section") or "land")
    try:
        rows = normalize_rows(
            fetch_listing_rows(
                section=sec,
                operation=data.get("operation"),
                region=data.get("region"),
                district=data.get("district"),
                vri=data.get("vri"),
                condition=data.get("condition"),
            )
        )
        return calculate_report(rows, data, sec)
    except InvalidPeriod as error:
        return JSONResponse(status_code=400, content={"message": str(error)})
    except Exception:
        logger.exception("Report calculate: request failed")
        return JSONResponse(status_code=503, content={"message": DB_ERROR_MESSAGE})