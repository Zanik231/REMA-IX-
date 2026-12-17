"""Pydantic view models for /api/meta/filters."""

from pydantic import BaseModel, Field


class Location(BaseModel):
    region: str | None = None
    district: str | None = None


class MetaFilters(BaseModel):
    districts: list[str] = Field(default_factory=list)
    regions: list[str] = Field(default_factory=list)
    categories: list[str] = Field(default_factory=list)
    vri: list[str] = Field(default_factory=list)
    conditions: list[str] = Field(default_factory=list)
    locations: list[Location] = Field(default_factory=list)
