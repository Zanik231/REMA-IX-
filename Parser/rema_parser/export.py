"""CSV, JSON и XLSX: только существующие колонки sql/DB.sql."""
import csv
import json
import zipfile
from datetime import date, datetime
from io import TextIOWrapper
from math import isfinite
from pathlib import Path
from xml.sax.saxutils import escape as xml_escape, quoteattr
from .collection_output import detail
from .settings import PROJECT_ROOT
from .renovation import normalize_renovation_state
from .property_types import normalize_object_type
from .records import (
    STATUS_DB_CODE,
    STATUS_FOUND,
    STATUS_REMOVED,
    area_unit_code,
    clip,
    coordinate_pair,
    publication_timestamp,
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
    "spec_market_deal.renovation_state_raw": "finish_state_raw",
    "spec_market_deal.has_nds": "has_nds",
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


_INVALID_XML = dict.fromkeys([n for n in range(32) if n not in (9, 10, 13)] + [0xfffe, 0xffff], "\ufffd")


def _xlsx_cell(reference, value):
    """Все текстовые значения пишутся строками, поэтому Excel не превращает 19/1 в дату."""
    if value is None or value == "":
        return f'<c r="{reference}"/>'
    if isinstance(value, bool):
        return f'<c r="{reference}" t="b"><v>{int(value)}</v></c>'
    if isinstance(value, int) and abs(value) >= 10**15:
        value = str(value)  # Числовые ячейки Excel теряют цифры после пятнадцатой.
    if isinstance(value, (int, float)) and isfinite(value):
        return f'<c r="{reference}"><v>{value}</v></c>'
    text = str(value)
    if not text.isprintable():
        text = text.translate(_INVALID_XML)
    return (f'<c r="{reference}" t="inlineStr"><is>'
            f'<t xml:space="preserve">{xml_escape(text)}</t></is></c>')


def _write_sheet(stream, rows, fields, widths, text_columns):
    """Записываем строки прямо в ZIP, не создавая в памяти XML всего листа."""
    columns = [(_column_name(i), field, field in text_columns) for i, field in enumerate(fields, 1)]
    layout, filter_xml = "", ""
    if widths:
        layout = (
            '<sheetViews><sheetView workbookViewId="0">'
            '<pane xSplit="1" ySplit="1" topLeftCell="B2" activePane="bottomRight" state="frozen"/>'
            '</sheetView></sheetViews><cols>' +
            "".join(f'<col min="{index}" max="{index}" width="{width}" customWidth="1"/>'
                    for index, width in enumerate(widths, 1)) + '</cols>')
        filter_xml = f'<autoFilter ref="A1:{columns[-1][0]}{len(rows) + 1}"/>'
    stream.write('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                 '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
                 + layout + '<sheetData><row r="1">')
    stream.write("".join(_xlsx_cell(name + "1", field) for name, field, _ in columns))
    stream.write("</row>")
    for number, row in enumerate(rows, 2):
        cells = []
        for name, field, as_text in columns:
            value = row.get(field)
            if as_text and value is not None:
                value = str(value)
            cells.append(_xlsx_cell(f"{name}{number}", value))
        stream.write(f'<row r="{number}">' + "".join(cells) + "</row>")
    stream.write('</sheetData>' + filter_xml + '</worksheet>')


def export_xlsx(rows, path):
    """XLSX без внешних зависимостей: строковые ячейки не автоформатируются Excel."""
    export_xlsx_sheets([("Выгрузка", EXPORT_FIELDS, rows)], path)


def export_xlsx_sheets(sheets, path, *, table_layout=False, text_columns=()):
    """Несколько именованных таблиц; старый однолистовой экспорт сохранён."""
    sheets = list(sheets)
    sheet_widths = []
    for name, fields, rows in sheets:
        if len(rows) > 1_048_575 or len(fields) > 16_384:
            raise ValueError(f"Таблица {name} превышает ограничения XLSX")
        widths = [min(60, max(12, len(field) + 2)) for field in fields] if table_layout else []
        for row in rows:
            for index, field in enumerate(fields):
                value = row.get(field)
                if value is None:
                    continue
                size = len(str(value))
                if size > 32767:
                    raise ValueError(f"Таблица {name} содержит ячейку длиннее 32767 символов; используйте CSV/JSON")
                if widths and size + 2 > widths[index]:
                    widths[index] = min(60, size + 2)
        sheet_widths.append(widths)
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
            with archive.open(f"xl/worksheets/sheet{i}.xml", "w") as data:
                with TextIOWrapper(data, encoding="utf-8", newline="") as stream:
                    _write_sheet(stream, rows, fields, sheet_widths[i - 1], text_columns)


def exclude_unverified_ruble(row):
    """Keep the original observation in the archive, not in calculated prices."""
    amount = row.get("price_history.price_amount")
    if amount is not None and float(amount) == 1:
        for field in ("price_amount", "source_price_per_m2", "source_price_per_m2_rent_period"):
            row["price_history." + field] = None


def db_export_row(record):
    """Отдельные поля источника; неизвестное остаётся пустым."""
    found = record.get("check_status") == STATUS_FOUND
    gone = record.get("check_status") == STATUS_REMOVED
    metadata = ("source", "external_id", "url", "operation_kind")
    row = {column: record.get(key) if found or key in metadata else None
           for column, key in EXPORT_MAPPING.items()}
    row["market_supply.verification_status"] = STATUS_DB_CODE.get(record.get("check_status"))
    row["market_supply.source_area_unit"] = area_unit_code(record.get("area_unit_raw")) if found else None
    row["market_supply.is_active"] = True if found else (False if gone else None)
    row["market_supply.delisted_at"] = record.get("checked_at") if gone else None
    row["market_supply.date_publication"] = publication_timestamp(row["market_supply.date_publication"])
    row["address.latitude"], row["address.longitude"] = coordinate_pair(
        row["address.latitude"], row["address.longitude"])
    has_price = found and record.get("price") is not None
    row["price_history.date_recording"] = record.get("checked_at") if has_price else None
    row["price_history.price_basis"] = record.get("price_basis") if has_price else None
    row["price_history.rent_period"] = record.get("rent_period") if has_price and record.get("operation_kind") == "rent" else None
    exclude_unverified_ruble(row)
    for column, limit in (("address.street", 255), ("address.house_number", 30)):
        row[column] = clip(row[column], limit)
    if found:
        row["spec_market_deal.renovation_state_raw"] = record.get("finish_state_raw", record.get("finish_state"))
    row["spec_market_deal.renovation_state"] = normalize_renovation_state(
        row["spec_market_deal.renovation_state"], record.get("source"))
    row["object_type.name"] = normalize_object_type(row["object_type.name"], row["object_view.name"])
    return {key: _jsonable(value) for key, value in row.items()}


def export_records(records, prefix):
    records = list(records)
    export_rows([db_export_row(record) for record in records], prefix)
    report_path = Path(prefix)
    if not report_path.is_absolute():
        report_path = PROJECT_ROOT / "exports" / report_path
    report = [{"source": record.get("source"), "id": record.get("external_id"),
               "url": record.get("url"), "has_nds": record.get("has_nds"),
               "check_status": record.get("check_status"), "notes": record.get("notes", []),
               "diagnostic": record.get("vat_diagnostic", {"status": "not_checked",
                   "reason": "Разбор НДС не выполнен; проверьте статус загрузки карточки"})}
              for record in records]
    with open(f"{report_path}.vat.json", "w", encoding="utf-8") as file:
        json.dump(report, file, ensure_ascii=False, indent=2)
    detail(f"[НДС] Отчёт по каждому объявлению: {report_path}.vat.json")


def export_rows(rows, prefix, *, labels=None, fields=EXPORT_FIELDS):
    if labels is not None:
        rows = [{labels[field]: row[field] for field in fields} for row in rows]
        fields = [labels[field] for field in fields]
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


