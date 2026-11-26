"""CSV, JSON и XLSX: только существующие колонки sql/DB.sql."""
import csv
import json
import zipfile
from datetime import date, datetime
from math import isfinite
from pathlib import Path
from xml.sax.saxutils import escape as xml_escape, quoteattr
from .settings import PROJECT_ROOT
from .renovation import normalize_renovation_state
from .records import (
    STATUS_DB_CODE,
    STATUS_FOUND,
    STATUS_REMOVED,
    STATUS_UNAVAILABLE,
    area_unit_code,
    clip,
)

def _jsonable(v):
    if isinstance(v, (datetime, date)):
        return v.isoformat()
    if isinstance(v, list):
        return "; ".join(map(str, v)) if v and not isinstance(v[0], dict) else v
    return v


# Экспортируются только поддерживаемые отдельные поля и метаданные сбора.
# Заглушки обязательных справочников БД в экспорт не подставляются.
EXPORT_MAPPING = {
    "source_platform.name": "source",
    "market_supply.external_obj_id": "external_id",
    "market_supply.link_url": "url",
    "market_supply.title": "title",
    "market_supply.operation_kind": "operation_kind",
    "market_supply.date_publication": "date_published",
    "market_supply.date_last": "checked_at",
    "market_supply.verification_status": "check_status",
    "market_supply.source_area_unit": "area_unit_raw",
    "market_supply.floor_number": "floor",
    "market_supply.is_active": "is_active",
    "market_supply.delisted_at": "delisted_at",
    "object_type.name": "object_type",
    "object_profile.total_area": "area_m2",
    "region.name": "region",
    "district_or_okrug.name": "district_or_okrug",
    "settlement.name": "settlement",
    "address.street": "street",
    "address.house_number": "house_number",
    "address.latitude": "latitude",
    "address.longitude": "longitude",
    "price_history.date_recording": "price_recorded_at",
    "price_history.price_amount": "price",
    "price_history.price_basis": "price_basis",
    "price_history.rent_period": "rent_period",
    "price_history.source_price_per_m2": "source_price_per_m2",
    "price_history.source_price_per_m2_rent_period": "source_price_per_m2_rent_period",
    "wall_material.name": "wall_material",
    "spec_building.total_floors": "floors_total",
    "spec_market_deal.renovation_state": "finish_state",
    "object_view.name": "object_view",
}
EXPORT_FIELDS = list(EXPORT_MAPPING)


def _column_name(index):
    """1 → A, 26 → Z, 27 → AA."""
    name = ""
    while index > 0:
        index, remainder = divmod(index - 1, 26)
        name = chr(65 + remainder) + name
    return name


def _xlsx_cell(reference, value):
    """Все текстовые значения пишутся строками, поэтому Excel не превращает 19/1 в дату."""
    if value is None or value == "":
        return f'<c r="{reference}"/>'
    if isinstance(value, bool):
        return f'<c r="{reference}" t="b"><v>{int(value)}</v></c>'
    if isinstance(value, (int, float)) and isfinite(value):
        return f'<c r="{reference}"><v>{value}</v></c>'
    return (f'<c r="{reference}" t="inlineStr"><is>'
            f'<t xml:space="preserve">{xml_escape(str(value))}</t></is></c>')


def _xlsx_sheet(rows, fields=None, *, table_layout=False):
    fields = EXPORT_FIELDS if fields is None else fields
    values = [fields]
    values.extend([[row.get(column) for column in fields] for row in rows])
    lines = []
    for row_number, cells in enumerate(values, 1):
        cells_xml = "".join(
            _xlsx_cell(f"{_column_name(index)}{row_number}", value)
            for index, value in enumerate(cells, 1))
        lines.append(f'<row r="{row_number}">{cells_xml}</row>')
    layout, filter_xml = "", ""
    if table_layout and fields:
        widths = [min(60, max(12, max(len(str(cell)) for cell in column if cell is not None) + 2))
                  for column in zip(*values)]
        layout = (
            '<sheetViews><sheetView workbookViewId="0">'
            '<pane xSplit="1" ySplit="1" topLeftCell="B2" activePane="bottomRight" state="frozen"/>'
            '</sheetView></sheetViews><cols>' +
            "".join(f'<col min="{index}" max="{index}" width="{width}" customWidth="1"/>'
                    for index, width in enumerate(widths, 1)) + '</cols>')
        filter_xml = f'<autoFilter ref="A1:{_column_name(len(fields))}{len(values)}"/>'
    return ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
            + layout + '<sheetData>' + "".join(lines) + '</sheetData>' + filter_xml + '</worksheet>')


def export_xlsx(rows, path):
    """XLSX без внешних зависимостей: строковые ячейки не автоформатируются Excel."""
    export_xlsx_sheets([("Выгрузка", EXPORT_FIELDS, rows)], path)


def export_xlsx_sheets(sheets, path, *, table_layout=False):
    """Несколько именованных таблиц; старый однолистовой экспорт сохранён."""
    for name, fields, rows in sheets:
        if len(rows) > 1_048_575 or len(fields) > 16_384:
            raise ValueError(f"Таблица {name} превышает ограничения XLSX")
        for row in rows:
            if any(len(str(value)) > 32767 for value in row.values() if value is not None):
                raise ValueError(f"Таблица {name} содержит ячейку длиннее 32767 символов; используйте CSV/JSON")
    content_types = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/xl/workbook.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
        + ''.join(f'<Override PartName="/xl/worksheets/sheet{i}.xml" '
                  'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
                  for i in range(1, len(sheets) + 1)) + '</Types>')
    root_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
        'Target="xl/workbook.xml"/></Relationships>')
    workbook = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
        + ('<bookViews><workbookView/></bookViews>' if table_layout else '')
        + '<sheets>' + ''.join(f'<sheet name={quoteattr(name)} '
                            f'sheetId="{i}" r:id="rId{i}"/>'
                            for i, (name, _, _) in enumerate(sheets, 1)) + '</sheets></workbook>')
    workbook_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        + ''.join(f'<Relationship Id="rId{i}" '
                  'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" '
                  f'Target="worksheets/sheet{i}.xml"/>' for i in range(1, len(sheets) + 1))
        + '</Relationships>')
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml", content_types)
        archive.writestr("_rels/.rels", root_rels)
        archive.writestr("xl/workbook.xml", workbook)
        archive.writestr("xl/_rels/workbook.xml.rels", workbook_rels)
        for i, (_, fields, rows) in enumerate(sheets, 1):
            archive.writestr(f"xl/worksheets/sheet{i}.xml", _xlsx_sheet(rows, fields, table_layout=table_layout))


def db_export_row(record):
    """Отдельные поля источника; неизвестное остаётся пустым."""
    found = record.get("check_status") == STATUS_FOUND
    gone = record.get("check_status") in (STATUS_UNAVAILABLE, STATUS_REMOVED)
    metadata = ("source", "external_id", "url", "operation_kind")
    row = {column: record.get(key) if found or key in metadata else None
           for column, key in EXPORT_MAPPING.items()}
    row["market_supply.verification_status"] = STATUS_DB_CODE.get(record.get("check_status"))
    row["market_supply.source_area_unit"] = area_unit_code(record.get("area_unit_raw")) if found else None
    row["market_supply.is_active"] = True if found else (False if gone else None)
    row["market_supply.delisted_at"] = record.get("checked_at") if gone else None
    pub = record.get("date_published") if found else None
    row["market_supply.date_publication"] = datetime.combine(pub, datetime.min.time()).astimezone() if pub else None
    has_price = found and record.get("price") is not None
    row["price_history.date_recording"] = record.get("checked_at") if has_price else None
    row["price_history.price_basis"] = record.get("price_basis") if has_price else None
    row["price_history.rent_period"] = record.get("rent_period") if has_price and record.get("operation_kind") == "rent" else None
    for column, limit in (("address.street", 255), ("address.house_number", 30)):
        row[column] = clip(row[column], limit)
    row["spec_market_deal.renovation_state"] = normalize_renovation_state(row["spec_market_deal.renovation_state"])
    return {key: _jsonable(value) for key, value in row.items()}


def export_records(records, prefix):
    export_rows([db_export_row(record) for record in records], prefix)


def export_rows(rows, prefix, *, labels=None):
    fields = EXPORT_FIELDS
    if labels is not None:
        fields = [labels[field] for field in EXPORT_FIELDS]
        rows = [{labels[field]: row[field] for field in EXPORT_FIELDS} for row in rows]
    prefix = Path(prefix)
    if not prefix.is_absolute():
        prefix = PROJECT_ROOT / "exports" / prefix
    prefix.parent.mkdir(parents=True, exist_ok=True)
    with open(f"{prefix}.json", "w", encoding="utf-8") as f:
        json.dump(rows, f, ensure_ascii=False, indent=2)
    with open(f"{prefix}.csv", "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields, delimiter=";")
        w.writeheader()
        w.writerows(rows)
    export_xlsx_sheets([("Выгрузка", fields, rows)], Path(f"{prefix}.xlsx"))
    print(f"[Выгрузка] {prefix}.json, {prefix}.csv, {prefix}.xlsx — {len(rows)} записей")


