import csv
import io
from pathlib import Path
from typing import Any

from openpyxl import Workbook
from openpyxl.drawing.image import Image as OpenpyxlImage
from openpyxl.styles import Alignment, Font
from openpyxl.utils import get_column_letter

try:
    from PIL import Image as PILImage
except ImportError:
    PILImage = None

from ..config import settings
from ..repositories import exports as exports_repo
from ..repositories.listings import fetch_listing_rows
from .auth import ServiceHttpError
from .listings import (
    _sort_rows,
    build_catalog,
    filter_rows,
    normalize_rows,
    normalize_section,
)
from .market_reports import InvalidPeriod, calculate_report
from .media import find_screenshot, normalize_media_source

MAX_EMBEDDED_SCREENSHOTS = 200
DISPLAY_MAX_W = 540
DISPLAY_MAX_H = 450
ALL_DATA_GROUPS = {"cost", "area", "address", "floor", "condition", "source"}

SECTION_LABELS = {
    "commercial": "Коммерция",
    "residential": "Жилая",
    "land": "Земля",
    "structures": "Сооружение",
}
OPERATION_LABELS = {"sale": "Продажа", "rent": "Аренда"}
BOOL_LABELS = {True: "Да", False: "Нет"}

# Компактные ширины: таблица не расползается на несколько экранов.
COLUMN_WIDTHS = {
    "ID": 9,
    "Тип": 14,
    "Тип сделки": 12,
    "НДС": 20,
    "Цена (₽)": 13,
    "Цена за м² (₽)": 14,
    "Площадь, м²": 11,
    "Регион": 16,
    "Район": 16,
    "Адрес": 30,
    "ВРИ / Категория": 22,
    "Этаж / этажность": 13,
    "Состояние": 20,
    "Отдельный вход": 13,
    "Санузел": 10,
    "Материал стен": 18,
    "Источник": 12,
    "Дата": 11,
    "Ссылка": 24,
    "Скриншот (ссылка)": 18,
    "Скриншот": 42,
}


def _format_date(value: Any) -> str:
    text = str(value or "").strip()
    if len(text) >= 10 and text[4] == "-" and text[7] == "-":
        return f"{text[8:10]}.{text[5:7]}.{text[0:4]}"
    return text


def _bool_label(value: Any) -> str:
    if value is None:
        return ""
    return BOOL_LABELS.get(bool(value), "")


def _nds_label(value: Any) -> str:
    if value is True:
        return "Включён в цену"
    if value is False:
        return "Не включён / не облагается"
    return "Не указан"



def _to_dict(item: Any) -> dict[str, Any]:
    if isinstance(item, dict):
        return item
    if hasattr(item, "model_dump"):
        return item.model_dump()
    return dict(item)


def _screenshot_thumbnail(path: Path) -> tuple[io.BytesIO, int, int] | None:
    if PILImage is None:
        return None
    try:
        with PILImage.open(path) as raw_im:
            if raw_im.mode in ("RGBA", "LA", "P"):
                bg = PILImage.new("RGB", raw_im.size, (255, 255, 255))
                conv = raw_im.convert("RGBA")
                bg.paste(conv, mask=conv.split()[-1])
                im = bg
            else:
                im = raw_im.convert("RGB")
            w0, h0 = im.size
            if w0 > 0 and h0 > int(w0 * 1.15):
                im = im.crop((0, 0, w0, min(h0, int(w0 * 0.90))))
            resampling = getattr(PILImage, "Resampling", PILImage).LANCZOS
            im.thumbnail((960, 820), resampling)
            pw, ph = im.size
            scale = min(DISPLAY_MAX_W / pw, DISPLAY_MAX_H / ph, 1.0)
            disp_w = max(1, round(pw * scale))
            disp_h = max(1, round(ph * scale))
            out = io.BytesIO()
            im.save(out, format="JPEG", quality=92, subsampling=0, optimize=True)
            out.seek(0)
            return out, disp_w, disp_h
    except Exception:
        return None


def _select_catalog_items(filters: dict[str, Any], section: str) -> list[dict[str, Any]]:
    raw_ids = filters.get("ids")
    wanted = [str(x).strip() for x in raw_ids if str(x).strip()] if isinstance(raw_ids, list) else []
    if not wanted:
        raise ServiceHttpError(400, "Выберите объекты или нажмите «Выбрать все».")
    catalog_items = build_catalog(normalize_rows(fetch_listing_rows()), section)
    by_id = {str(it.get("id") or ""): it for it in catalog_items}
    return [_to_dict(by_id[eid]) for eid in wanted if eid in by_id]


def _floor_label(it: dict[str, Any]) -> str:
    if it.get("floorSummary"):
        return str(it["floorSummary"])
    fl = it.get("floor")
    fls = it.get("floors")
    if fl is not None and fls is not None:
        return f"{fl} / {fls}"
    if fl is not None:
        return str(fl)
    if fls is not None:
        return f"— / {fls}"
    return ""


def _build_catalog_workbook(
    items: list[dict[str, Any]],
    section: str,
    active_groups: set[str],
) -> tuple[bytes, int]:
    wb = Workbook()
    ws = wb.active
    ws.title = "LandScope"

    headers = ["ID", "Тип", "Тип сделки", "НДС"]
    if "cost" in active_groups:
        headers.extend(["Цена (₽)", "Цена за м² (₽)"])
    if "area" in active_groups:
        headers.append("Площадь, м²")
    if "address" in active_groups:
        headers.extend(["Регион", "Район", "Адрес"])
    headers.append("ВРИ / Категория")
    if "floor" in active_groups:
        headers.append("Этаж / этажность")
    if "condition" in active_groups:
        headers.append("Состояние")
    headers.extend(["Отдельный вход", "Санузел", "Материал стен"])
    if "source" in active_groups:
        headers.extend(["Источник", "Дата", "Ссылка"])
    headers.extend(["Скриншот (ссылка)", "Скриншот"])

    link_col_idx = headers.index("Ссылка") + 1 if "Ссылка" in headers else None
    scr_link_col_idx = headers.index("Скриншот (ссылка)") + 1
    scr_col_idx = headers.index("Скриншот") + 1
    scr_col_letter = get_column_letter(scr_col_idx)
    scr_link_letter = get_column_letter(scr_link_col_idx)

    ws.append(headers)
    for cell in ws[1]:
        cell.font = Font(bold=True)
        cell.alignment = Alignment(vertical="center")
    ws.freeze_panes = "A2"

    link_font = Font(color="0563C1", underline="single")
    image_buffers: list[io.BytesIO] = []
    embedded_count = 0
    base_url = settings.app_public_url.rstrip("/")

    try:
        for row_idx, it in enumerate(items, start=2):
            ext_id = str(it.get("externalId") or "").strip()
            src_slug = normalize_media_source(it.get("source"))
            screenshot_path = (
                find_screenshot(ext_id, src_slug)
                if ext_id and src_slug
                else None
            )
            screenshot_link = (
                f"{base_url}/api/listing-screenshot?id={ext_id}&source={src_slug}"
                if screenshot_path is not None
                else str(it.get("screenshotUrl") or "")
            )

            thumb = (
                _screenshot_thumbnail(screenshot_path)
                if screenshot_path is not None and embedded_count < MAX_EMBEDDED_SCREENSHOTS
                else None
            )
            if thumb is not None:
                scr_cell_text = ""
            elif screenshot_path is not None:
                scr_cell_text = f"См. ссылку (лимит {MAX_EMBEDDED_SCREENSHOTS} фото)"
            else:
                scr_cell_text = "Нет скриншота"

            row_vals: list[Any] = [
                it.get("id") or ext_id or "",
                SECTION_LABELS.get(section, section),
                OPERATION_LABELS.get(
                    str(it.get("operation") or "").lower(),
                    it.get("operation") or "",
                ),
                _nds_label(it.get("hasNds")),
            ]
            # Normalised land listings use sotkas, while these export columns
            # explicitly promise square metres and a price per square metre.
            area_factor = 100 if it.get("areaUnit") == "сотка" else 1
            price_per_m2 = it.get("pricePerUnit")
            area_m2 = it.get("area")
            if price_per_m2 is not None:
                price_per_m2 /= area_factor
            if area_m2 is not None:
                area_m2 *= area_factor
            if "cost" in active_groups:
                row_vals.extend([it.get("price"), price_per_m2])
            if "area" in active_groups:
                row_vals.append(area_m2)
            if "address" in active_groups:
                row_vals.extend([
                    it.get("region") or "",
                    it.get("district") or "",
                    it.get("address") or "",
                ])
            row_vals.append(
                it.get("vri")
                or it.get("objectType")
                or it.get("categoryLand")
                or it.get("category")
                or ""
            )
            if "floor" in active_groups:
                row_vals.append(_floor_label(it))
            if "condition" in active_groups:
                row_vals.append(it.get("condition") or "")
            row_vals.extend([
                _bool_label(it.get("separateEntrance")),
                _bool_label(it.get("hasBathroom")),
                it.get("wallMaterial") or "",
            ])
            listing_url = str(it.get("url") or it.get("link") or it.get("sourceUrl") or "")
            if "source" in active_groups:
                row_vals.extend([
                    it.get("source") or "",
                    _format_date(
                        it.get("datePublished")
                        or it.get("published")
                        or it.get("publishedAt")
                        or it.get("date")
                    ),
                    listing_url,
                ])
            row_vals.extend([
                "Открыть скриншот" if screenshot_link else "Нет",
                scr_cell_text,
            ])

            ws.append(row_vals)
            for cell in ws[row_idx]:
                cell.alignment = Alignment(vertical="center")

            if link_col_idx and listing_url.startswith(("http://", "https://")):
                u_cell = ws.cell(row=row_idx, column=link_col_idx)
                u_cell.hyperlink = listing_url
                u_cell.font = link_font

            if screenshot_link.startswith(("http://", "https://")):
                q_cell = ws.cell(row=row_idx, column=scr_link_col_idx)
                q_cell.hyperlink = screenshot_link
                q_cell.font = link_font

            if thumb is not None:
                img_buf, thumb_w, thumb_h = thumb
                image_buffers.append(img_buf)
                xl_img = OpenpyxlImage(img_buf)
                xl_img.width = thumb_w
                xl_img.height = thumb_h
                ws.add_image(xl_img, f"{scr_col_letter}{row_idx}")
                ws.row_dimensions[row_idx].height = min(409, max(24, round(thumb_h * 0.75) + 12))
                embedded_count += 1

        for index, header in enumerate(headers, start=1):
            letter = get_column_letter(index)
            ws.column_dimensions[letter].width = COLUMN_WIDTHS.get(header, 16)

        buf = io.BytesIO()
        wb.save(buf)
        return buf.getvalue(), embedded_count
    finally:
        for b in image_buffers:
            try:
                b.close()
            except Exception:
                pass


def export_catalog_xlsx(
    user: dict[str, Any],
    filters: dict[str, Any],
    device_id: int | None = None,
) -> tuple[bytes, dict[str, Any]]:
    section = normalize_section(filters.get("section") or "land")
    items = _select_catalog_items(filters, section)
    if not items:
        raise ServiceHttpError(400, "Нет объявлений по выбранным фильтрам.")

    raw_fields = filters.get("fields")
    active_groups = (
        {str(f) for f in raw_fields if str(f) in ALL_DATA_GROUPS}
        if isinstance(raw_fields, list)
        else set(ALL_DATA_GROUPS)
    )

    content, _ = _build_catalog_workbook(items, section, active_groups)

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
    return content, quota


def export_report_csv(
    user: dict[str, Any],
    query: dict[str, Any],
    device_id: int | None = None,
) -> tuple[bytes, dict[str, Any]]:
    section = normalize_section(query.get("section") or "land")
    rows = normalize_rows(fetch_listing_rows())
    report = calculate_report(rows, query, section=section)
    summary = report.get("summary") if isinstance(report.get("summary"), dict) else {}
    timeline = report.get("timeline") if isinstance(report.get("timeline"), list) else []
    mins = [r.get("minimumPerUnit") for r in timeline if isinstance(r.get("minimumPerUnit"), (int, float))]
    maxs = [r.get("maximumPerUnit") for r in timeline if isinstance(r.get("maximumPerUnit"), (int, float))]

    quota = exports_repo.charge_export_and_log(
        user_id=user["id"],
        device_id=device_id,
        export_type="report_csv",
        rows_count=int(summary.get("totalAnnouncements") or 0),
        filters_json={k: v for k, v in query.items() if v is not None},
    )
    if quota is None:
        raise ServiceHttpError(
            402,
            "Закончились доступные выгрузки (демо-лимит 5 шт. исчерпан). Оформите разовую выгрузку (490 ₽) или подписку.",
        )

    out = io.StringIO()
    writer = csv.writer(out, delimiter=";")
    writer.writerow(["Показатель", "Значение"])
    report_rows = [
        ("Количество объявлений", summary.get("totalAnnouncements")),
        ("Средняя цена за единицу, ₽", round(summary["averagePrice"], 2) if isinstance(summary.get("averagePrice"), (int, float)) else None),
        ("Медианная цена за единицу, ₽", round(summary["medianPrice"], 2) if isinstance(summary.get("medianPrice"), (int, float)) else None),
        ("Минимум за единицу, ₽", round(min(mins), 2) if mins else None),
        ("Максимум за единицу, ₽", round(max(maxs), 2) if maxs else None),
        ("Изменение медианной цены, %", round(summary["priceChangeDeltaPercentage"], 2) if isinstance(summary.get("priceChangeDeltaPercentage"), (int, float)) else None),
        ("Изменение количества, %", round(summary["countChangeDeltaPercentage"], 2) if isinstance(summary.get("countChangeDeltaPercentage"), (int, float)) else None),
    ]
    for label, value in report_rows:
        if value is not None:
            writer.writerow([label, value])
    return out.getvalue().encode("utf-8-sig"), quota


def get_my_exports(user: dict[str, Any]) -> dict[str, Any]:
    return exports_repo.get_exports_summary(user["id"])
