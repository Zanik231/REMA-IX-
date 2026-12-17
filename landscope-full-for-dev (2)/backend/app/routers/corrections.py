"""Correction request controller.

Keeps the reference contract from ``corrections.cjs``: origin check, raw JSON
body limits, a Bearer token for GET/PATCH, and the same status codes and
messages. POST is intentionally public, as in the reference.
"""

from __future__ import annotations

import json
import logging
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from ..config import settings
from ..schemas.corrections import (
    Correction,
    CorrectionCreate,
    CorrectionCreated,
    CorrectionPatch,
    CorrectionReviewed,
)
from ..services.corrections import (
    create_correction,
    list_corrections,
    review_correction,
    validate_create,
)
from ..services.auth import ServiceHttpError, authenticate_request
from ..services.listings import DB_ERROR_MESSAGE

logger = logging.getLogger(__name__)

router = APIRouter(tags=["corrections"])

ORIGIN_MESSAGE = "Запрос с другого сайта отклонён."
AUTH_MESSAGE = "Введи ключ из окна сервера."
CONTENT_TYPE_MESSAGE = "Ожидается JSON."
INVALID_JSON_MESSAGE = "Некорректный JSON."
TOO_LARGE_MESSAGE = "Слишком большой запрос."
INVALID_REQUEST_MESSAGE = (
    "Укажи объект и опиши исправление (от 5 до 1000 символов)."
)
INVALID_STATUS_MESSAGE = "Недопустимый статус."
MISSING_REQUEST_MESSAGE = "Заявка уже рассмотрена или отсутствует."
METHOD_MESSAGE = "Метод не поддерживается."

MAX_BODY_LENGTH = 16000


class _BodyError(Exception):
    def __init__(self, status_code: int, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.message = message


def _origin_allowed(request: Request) -> bool:
    origin = request.headers.get("origin")
    if not origin:
        return True
    forwarded = request.headers.get("x-forwarded-proto")
    scheme = (
        forwarded.split(",")[0].strip()
        if forwarded
        else request.url.scheme
    )
    host = request.headers.get("host", "")
    return origin == f"{scheme}://{host}"


def _authorized(request: Request) -> bool:
    auth_header = request.headers.get("authorization")
    if not auth_header:
        return False
    if auth_header == f"Bearer {settings.admin_token}":
        return True
    try:
        user = authenticate_request(auth_header, None, required=True, require_device=False)
        return bool(user and user.get("role") == "admin")
    except ServiceHttpError:
        return False


def _forbidden(request: Request) -> JSONResponse | None:
    if _origin_allowed(request):
        return None
    return JSONResponse(
        status_code=403, content={"message": ORIGIN_MESSAGE}
    )


async def _read_body(request: Request) -> dict[str, Any]:
    raw = await request.body()
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as error:
        raise _BodyError(400, INVALID_JSON_MESSAGE) from error
    if len(text) > MAX_BODY_LENGTH:
        raise _BodyError(413, TOO_LARGE_MESSAGE)
    try:
        value = json.loads(text or "{}")
    except json.JSONDecodeError as error:
        raise _BodyError(400, INVALID_JSON_MESSAGE) from error
    if not isinstance(value, dict):
        raise _BodyError(400, INVALID_JSON_MESSAGE)
    return value


@router.get(
    "/corrections",
    response_model=list[Correction],
    response_model_exclude_none=True,
)
def corrections_list(request: Request):
    forbidden = _forbidden(request)
    if forbidden is not None:
        return forbidden
    if not _authorized(request):
        return JSONResponse(
            status_code=401, content={"message": AUTH_MESSAGE}
        )
    try:
        return list_corrections()
    except Exception:
        logger.exception("Corrections: read failed")
        return JSONResponse(
            status_code=503, content={"message": DB_ERROR_MESSAGE}
        )


@router.post(
    "/corrections",
    response_model=CorrectionCreated,
    status_code=201,
)
async def corrections_create(request: Request):
    forbidden = _forbidden(request)
    if forbidden is not None:
        return forbidden
    content_type = request.headers.get("content-type", "").split(";")[0]
    if content_type != "application/json":
        return JSONResponse(
            status_code=415, content={"message": CONTENT_TYPE_MESSAGE}
        )
    try:
        payload = await _read_body(request)
    except _BodyError as error:
        return JSONResponse(
            status_code=error.status_code,
            content={"message": error.message},
        )
    body = CorrectionCreate.model_validate(payload)
    validated = validate_create(body.listingId, body.message)
    if validated is None:
        return JSONResponse(
            status_code=400, content={"message": INVALID_REQUEST_MESSAGE}
        )
    listing_id, message = validated
    try:
        correction_id = create_correction(listing_id, message)
    except Exception:
        logger.exception("Corrections: write failed")
        return JSONResponse(
            status_code=503, content={"message": DB_ERROR_MESSAGE}
        )
    return {"id": correction_id}


@router.patch("/corrections", response_model=CorrectionReviewed)
async def corrections_review(request: Request):
    forbidden = _forbidden(request)
    if forbidden is not None:
        return forbidden
    if not _authorized(request):
        return JSONResponse(
            status_code=401, content={"message": AUTH_MESSAGE}
        )
    try:
        payload = await _read_body(request)
    except _BodyError as error:
        return JSONResponse(
            status_code=error.status_code,
            content={"message": error.message},
        )
    body = CorrectionPatch.model_validate(payload)
    if body.status not in ("accepted", "rejected"):
        return JSONResponse(
            status_code=400, content={"message": INVALID_STATUS_MESSAGE}
        )
    try:
        changed = review_correction(body.id, body.status)
    except Exception:
        logger.exception("Corrections: write failed")
        return JSONResponse(
            status_code=503, content={"message": DB_ERROR_MESSAGE}
        )
    if not changed:
        return JSONResponse(
            status_code=404, content={"message": MISSING_REQUEST_MESSAGE}
        )
    return {"status": body.status}


@router.api_route(
    "/corrections",
    methods=["PUT", "DELETE", "OPTIONS"],
    include_in_schema=False,
)
def corrections_unsupported():
    return JSONResponse(
        status_code=405, content={"message": METHOD_MESSAGE}
    )
