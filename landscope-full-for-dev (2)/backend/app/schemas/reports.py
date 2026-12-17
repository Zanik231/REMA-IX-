"""Pydantic contracts for POST /api/report/calculate."""

from pydantic import BaseModel, ConfigDict, Field


class ReportQuery(BaseModel):
    """Body accepted by the market report builder.

    Dates arrive as ``YYYY-MM-DDTHH:MM:SS``; the service slices them to a
    ``YYYY-MM-DD`` day exactly like the reference server.
    """

    model_config = ConfigDict(extra="ignore")

    start: str | None = None
    end: str | None = None
    interval: str | None = None
    section: str | None = None
    operation: str | None = None
    region: str | None = None


class ReportStats(BaseModel):
    announcementCount: int
    average: float | None = None
    median: float | None = None
    minimumPerUnit: float | None = None
    maximumPerUnit: float | None = None


class TimelinePoint(ReportStats):
    period: str


class AreaAnalytics(ReportStats):
    segmentGroup: str


class ReportSummary(BaseModel):
    totalAnnouncements: int
    averagePrice: float | None = None
    medianPrice: float | None = None
    priceChangeDeltaPercentage: float | None = None
    countChangeDeltaPercentage: float | None = None


class ReportResult(BaseModel):
    summary: ReportSummary
    timeline: list[TimelinePoint] = Field(default_factory=list)
    historyTimeline: list[TimelinePoint] = Field(default_factory=list)
    areaAnalytics: list[AreaAnalytics] = Field(default_factory=list)


class ReportMessage(BaseModel):
    message: str
