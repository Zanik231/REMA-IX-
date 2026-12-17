"""Pydantic view models for service endpoints."""

from pydantic import BaseModel


class HealthStatus(BaseModel):
    status: str
    database: str
    marketSupplyCount: int
    mediaDir: str


class TotalCount(BaseModel):
    total: int
