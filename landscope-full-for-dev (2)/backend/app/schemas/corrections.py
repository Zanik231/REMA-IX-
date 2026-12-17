"""Pydantic contracts for /api/corrections."""

from typing import Any

from pydantic import BaseModel, ConfigDict


class Correction(BaseModel):
    """A stored correction request, shaped exactly like corrections.cjs."""

    model_config = ConfigDict(extra="ignore")

    id: str
    listingId: str | int
    message: str
    createdAt: str
    status: str
    reviewedAt: str | None = None


class CorrectionCreate(BaseModel):
    """POST body. Values stay permissive so the service can emit the same
    400 message as the reference instead of FastAPI's 422 validation error."""

    model_config = ConfigDict(extra="ignore")

    listingId: Any = None
    message: Any = None


class CorrectionPatch(BaseModel):
    """PATCH body. Validated by the service for the same reason."""

    model_config = ConfigDict(extra="ignore")

    id: Any = None
    status: Any = None


class CorrectionCreated(BaseModel):
    id: str


class CorrectionReviewed(BaseModel):
    status: str
