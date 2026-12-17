"""Pydantic view models for a normalised listing."""

from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class PriceHistoryEntry(BaseModel):
    date: str | None = None
    price: float | None = None
    unit: float | None = None
    screenshotUrl: str | None = None
    screenshotCandidates: list[str] = Field(default_factory=list)


class Listing(BaseModel):
    """JSON shape returned by /api/catalog/commercial and /api/listings."""

    model_config = ConfigDict(extra="ignore")

    id: str
    title: str | None = None
    description: str | None = None
    operation: str | None = None
    sourceUrl: str | None = None
    datePublished: str | None = None
    active: bool | None = None
    floor: int | None = None
    exposure: float | None = None
    area: float | None = None
    sourceAreaUnit: str | None = None
    cadastralNumber: str | None = None
    latitude: float | None = None
    longitude: float | None = None
    ceiling: float | None = None
    objectForm: str | None = None
    photos: Any = None
    screenshotUrl: str | None = None
    objectType: str | None = None
    objectView: str | None = None
    source: str | None = None
    region: str | None = None
    district: str | None = None
    locality: str | None = None
    street: str | None = None
    house: str | None = None
    floors: int | None = None
    year: int | None = None
    condition: str | None = None
    hasNds: bool | None = None
    separateEntrance: bool | None = None
    wallMaterial: str | None = None
    hasBathroom: bool | None = None
    vri: str | None = None
    history: list[PriceHistoryEntry] = Field(default_factory=list)
    isLand: bool = False
    areaUnit: str = ""
    archivedScreenshotUrl: str | None = None
    pricePerUnit: float | None = None
    unit: float | None = None
    settlement: str | None = None
    published: str | None = None
    link: str | None = None
    address: str = ""
    point: list[float] | None = None
    price: float | None = None
    distanceMeters: float | None = None
    distanceKm: float | None = None
