"""Report business logic."""

from ..repositories import reports as reports_repository


def total_count(section: str) -> int:
    row = reports_repository.fetch_section_total(section)
    return int(row["total"]) if row else 0
