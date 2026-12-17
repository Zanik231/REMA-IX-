import csv
import io
from typing import Any

from openpyxl import Workbook
from openpyxl.styles import Font

from ..repositories import exports as exports_repo
from ..repositories.listings import fetch_listing_rows
from .auth import ServiceHttpError
from .listings import build_listings, normalize_rows, normalize_section
from .market_reports import InvalidPeriod, calculate_report


def _to_dict(item: Any) -> dict[str, Any]:
    if isinstance(item, dict):
        return item
    if hasattr(item, "model_dump"):
        return item.model_dump()
    return dict(item)


def export_catalog_xlsx(
    user: dict[str, Any],
    filters: dict[str, Any],
    device_id: int | None = None,
) -> tuple[bytes, dict[str, Any]]:
    section = normalize_section(filters.get("section") or "land")
    rows = normalize_rows(fetch_listing_rows())

    first_page = build_listings(rows, {**filters, "page": 1, "pageSize": 500}, section)
    items = [_to_dict(x) for x in first_page.get("items", [])]
    total_pages = int(first_page.get("pages") or 1)
    for page_num in range(2, min(total_pages + 1, 50)):
        next_page = build_listings(rows, {**filters, "page": page_num, "pageSize": 500}, section)
        items.extend(_to_dict(x) for x in next_page.get("items", []))

    wb = Workbook()
    ws = wb.active
    ws.title = "LandScope"

    headers = [
        "ID",
        "Раздел",
        "Операция",
        "Заголовок",
        "Цена (₽)",
        "Цена за ед. (₽)",
        "Площадь",
        "Ед. площади",
        "Регион",
        "Район",
        "Адрес",
        "ВРИ / Категория",
        "Состояние",
        "Источник",
        "Дата",
        "Ссылка",
    ]
    ws.append(headers)
    for cell in ws[1]:
        cell.font = Font(bold=True)

    for it in items:
        ws.append([
            it.get("id") or it.get("externalId") or "",
            section,
            it.get("operation") or "",
            it.get("title") or it.get("name") or "",
            it.get("price"),
            it.get("pricePerUnit"),
            it.get("area"),
            it.get("areaUnit") or "",
            it.get("region") or "",
            it.get("district") or "",
            it.get("address") or "",
            it.get("vri") or it.get("categoryLand") or it.get("category") or "",
            it.get("condition") or "",
            it.get("source") or "",
            str(it.get("publishedAt") or it.get("date") or it.get("createdAt") or ""),
            it.get("url") or it.get("link") or it.get("sourceUrl") or "",
        ])

    for col in ws.columns:
        max_len = max((len(str(c.value or "")) for c in col[:200]), default=10)
        ws.column_dimensions[col[0].column_letter].width = min(max(max_len + 2, 12), 45)

    quota = exports_repo.charge_export_and_log(
        user_id=user["id"],
        device_id=device_id,
        export_type="catalog_xlsx",
        rows_count=len(items),
        filters_json={k: v for k, v in filters.items() if v is not None},
    )
    if quota is None:
        raise ServiceHttpError(
            402,
            "Закончились доступные выгрузки (демо-лимит 5 шт. исчерпан). Оформите разовую выгрузку (490 ₽) или подписку.",
        )

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue(), quota


def export_report_csv(
    user: dict[str, Any],
    query: dict[str, Any],
    device_id: int | None = None,
) -> tuple[bytes, dict[str, Any]]:
    section = normalize_section(query.get("section") or "land")
    rows = normalize_rows(fetch_listing_rows())
    try:
        report = calculate_report(rows, query, section)
    except InvalidPeriod as error:
        raise ServiceHttpError(400, str(error))

    report_dict = _to_dict(report)
    if "summary" not in report_dict:
        raise ServiceHttpError(400, report_dict.get("message") or "Нет данных за выбранный период")

    summary = _to_dict(report_dict["summary"])
    timeline = [_to_dict(p) for p in report_dict.get("timeline", [])]
    segments = [_to_dict(s) for s in report_dict.get("areaAnalytics", [])]

    out = io.StringIO()
    writer = csv.writer(out, delimiter=";")

    writer.writerow(["Сводка по периоду"])
    writer.writerow(["Всего объявлений", summary.get("totalAnnouncements")])
    writer.writerow(["Средняя цена", summary.get("averagePrice")])
    writer.writerow(["Медианная цена", summary.get("medianPrice")])
    writer.writerow(["Дельта цены (%)", summary.get("priceChangeDeltaPercentage")])
    writer.writerow(["Дельта кол-ва (%)", summary.get("countChangeDeltaPercentage")])
    writer.writerow([])

    writer.writerow(["Динамика по периодам"])
    writer.writerow(["Период", "Кол-во", "Средняя", "Медиана", "Минимум", "Максимум"])
    for p in timeline:
        writer.writerow([
            p.get("period"),
            p.get("announcementCount"),
            p.get("average"),
            p.get("median"),
            p.get("minimumPerUnit"),
            p.get("maximumPerUnit"),
        ])
    writer.writerow([])

    writer.writerow(["Аналитика по площади"])
    writer.writerow(["Сегмент", "Кол-во", "Средняя", "Медиана", "Минимум", "Максимум"])
    for s in segments:
        writer.writerow([
            s.get("segmentGroup"),
            s.get("announcementCount"),
            s.get("average"),
            s.get("median"),
            s.get("minimumPerUnit"),
            s.get("maximumPerUnit"),
        ])

    quota = exports_repo.charge_export_and_log(
        user_id=user["id"],
        device_id=device_id,
        export_type="report_csv",
        rows_count=len(timeline) + len(segments),
        filters_json={k: v for k, v in query.items() if v is not None},
    )
    if quota is None:
        raise ServiceHttpError(
            402,
            "Закончились доступные выгрузки (демо-лимит 5 шт. исчерпан). Оформите разовую выгрузку (490 ₽) или подписку.",
        )

    csv_bytes = ("\ufeff" + out.getvalue()).encode("utf-8")
    return csv_bytes, quota


def get_my_exports(user: dict[str, Any]) -> dict[str, Any]:
    logs = exports_repo.list_user_export_logs(user["id"])
    return {
        "demoExportsLeft": int(user["demo_exports_left"]),
        "paidExportsLeft": int(user["paid_exports_left"]),
        "history": [
            {
                "id": r["id"],
                "exportType": r["export_type"],
                "rowsCount": r["rows_count"],
                "chargeSource": r["charge_source"],
                "createdAt": r["created_at"],
            }
            for r in logs
        ],
    }