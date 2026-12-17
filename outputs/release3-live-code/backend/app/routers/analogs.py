"""Analog selection controller."""

import logging

from fastapi import APIRouter
from fastapi.responses import JSONResponse

from ..repositories.listings import fetch_listing_rows
from ..schemas.listing import Listing
from ..schemas.listings import ListingQuery
from ..services.analogs import find_analogs
from ..services.listings import (
    DB_ERROR_MESSAGE,
    normalize_rows,
    normalize_section,
)

logger = logging.getLogger(__name__)

router = APIRouter(tags=["analogs"])


@router.post("/analog/find", response_model=list[Listing])
def analog_find(form: ListingQuery | None = None):
    data = form.model_dump() if form is not None else {}
    sec = normalize_section(data.get("section") or "land")
    try:
        rows = normalize_rows(
            fetch_listing_rows(
                active_only=True,
                section=sec,
                operation=data.get("operation"),
                region=data.get("region"),
                district=data.get("district"),
                vri=data.get("vri"),
                condition=data.get("condition"),
            )
        )
        return find_analogs(rows, data, sec)
    except Exception:
        logger.exception("Analog find: request failed")
        return JSONResponse(status_code=503, content={"message": DB_ERROR_MESSAGE})