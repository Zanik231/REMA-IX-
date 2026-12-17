"""Pydantic view models for POST /api/listings."""

from typing import Any

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .listing import Listing

MAX_RADIUS_KM = 500.0


def _as_float(value: float | str | None) -> float | None:
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError) as error:
        raise ValueError("Ожидается число.") from error


class ListingQuery(BaseModel):
    """Filter/sort/pagination body accepted by the land catalogue.

    Numeric values may arrive as numbers or strings: the reference server
    coerces both, so the fields are intentionally permissive.
    """

    model_config = ConfigDict(extra="ignore")

    section: str | None = None

    district: str | None = None
    region: str | None = None
    operation: str | None = None
    vri: str | None = None
    condition: str | None = None
    categoryLand: str | None = None
    search: str | None = None

    minArea: float | str | None = None
    maxArea: float | str | None = None
    areaFrom: float | str | None = None
    areaTo: float | str | None = None

    minPricePerUnit: float | str | None = None
    maxPricePerUnit: float | str | None = None
    priceFrom: float | str | None = None
    priceTo: float | str | None = None

    minPrice: float | str | None = None
    maxPrice: float | str | None = None

    minFloor: float | str | None = None
    maxFloor: float | str | None = None
    minFloors: float | str | None = None
    maxFloors: float | str | None = None
    minYear: float | str | None = None
    maxYear: float | str | None = None
    minCeiling: float | str | None = None
    maxCeiling: float | str | None = None

    floorFrom: float | str | None = None
    floorTo: float | str | None = None
    floorsFrom: float | str | None = None
    floorsTo: float | str | None = None
    yearFrom: float | str | None = None
    yearTo: float | str | None = None
    ceilingFrom: float | str | None = None
    ceilingTo: float | str | None = None

    ids: list[str] | None = None
    fields: list[str] | None = None

    sort: str | None = None
    page: float | str | None = None
    pageSize: float | str | None = None

    lat: float | str | None = None
    lon: float | str | None = None
    radiusKm: float | str | None = None
    addressQuery: str | None = Field(default=None, min_length=3, max_length=255)
    radiusMeters: float | None = Field(default=None, ge=50.0, le=500000.0)

    @model_validator(mode="after")
    def validate_geo(self) -> "ListingQuery":
        lat = _as_float(self.lat)
        lon = _as_float(self.lon)
        radius_km = _as_float(self.radiusKm)
        address_query = (self.addressQuery or "").strip()

        if self.addressQuery is not None and not address_query:
            raise ValueError("addressQuery не может состоять только из пробелов.")
        if (lat is None) != (lon is None):
            raise ValueError("lat и lon должны передаваться только парой.")
        if lat is not None and not -90.0 <= lat <= 90.0:
            raise ValueError("lat должен быть в диапазоне от -90 до 90.")
        if lon is not None and not -180.0 <= lon <= 180.0:
            raise ValueError("lon должен быть в диапазоне от -180 до 180.")
        if radius_km is not None and self.radiusMeters is not None:
            raise ValueError(
                "Нельзя одновременно передавать radiusKm и radiusMeters."
            )
        if radius_km is not None and not 0.0 < radius_km <= MAX_RADIUS_KM:
            raise ValueError("radiusKm должен быть больше 0 и не больше 500.")

        has_radius = radius_km is not None or self.radiusMeters is not None
        has_point = (lat is not None and lon is not None) or bool(address_query)
        if has_radius and not has_point:
            raise ValueError(
                "Для поиска по радиусу укажите lat+lon или addressQuery."
            )
        return self


class ListingPage(BaseModel):
    total: int
    pages: int
    items: list[Listing] = Field(default_factory=list)
    center: dict[str, Any] | None = None
