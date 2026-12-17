from typing import Any

from fastapi import APIRouter, Depends, Response

from ..schemas.listings import ListingQuery
from ..schemas.reports import ReportQuery
from ..services import exports as exports_service
from .auth import get_current_user, get_current_user_with_device

router = APIRouter(prefix="/exports", tags=["exports"])


def _quota_headers(filename: str, quota: dict[str, Any]) -> dict[str, str]:
    return {
        "Content-Disposition": f'attachment; filename="{filename}"',
        "X-Export-Charge-Source": str(quota["chargeSource"]),
        "X-Demo-Exports-Left": str(quota["demoExportsLeft"]),
        "X-Paid-Exports-Left": str(quota["paidExportsLeft"]),
    }


@router.get("/history")
def export_history(current_user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
    return exports_service.get_my_exports(current_user)


@router.post("/catalog/xlsx")
def download_catalog_xlsx(
    form: ListingQuery | None = None,
    current_user: dict[str, Any] = Depends(get_current_user_with_device),
) -> Response:
    filters = form.model_dump() if form is not None else {}
    content, quota = exports_service.export_catalog_xlsx(
        current_user,
        filters,
        device_id=current_user.get("auth_device_id"),
    )
    return Response(
        content=content,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers=_quota_headers("landscope-catalog.xlsx", quota),
    )


@router.post("/report/csv")
def download_report_csv(
    form: ReportQuery | None = None,
    current_user: dict[str, Any] = Depends(get_current_user_with_device),
) -> Response:
    query = form.model_dump() if form is not None else {}
    content, quota = exports_service.export_report_csv(
        current_user,
        query,
        device_id=current_user.get("auth_device_id"),
    )
    return Response(
        content=content,
        media_type="text/csv; charset=utf-8",
        headers=_quota_headers("landscope-report.csv", quota),
    )