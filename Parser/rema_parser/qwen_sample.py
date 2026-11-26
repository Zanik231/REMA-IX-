"""Сравнение полей 25 реальных объявлений ru09 без записи в PostgreSQL."""
from argparse import Namespace
from datetime import datetime
from itertools import islice
from time import perf_counter

import requests

from . import ru09
from .description_ai import extract_with_recheck, missing_fields, ollama_session, ollama_settings
from .export import export_xlsx_sheets
from .records import STATUS_FOUND, SourceError
from .settings import PROJECT_ROOT


SAMPLE_SIZE = 25
FIELDS_RU = {
    "floor": "Этаж",
    "ceiling_height_m": "Высота потолков, м",
    "has_separate_entrance": "Отдельный вход",
    "power_kw": "Мощность, кВт",
    "floors_total": "Этажей в здании",
    "building_year": "Год постройки",
    "engineering": "Коммуникации",
    "logistics": "Парковка и разгрузка",
    "monthly_income": "Месячный арендный доход, ₽",
    "title": "Заголовок",
    "date_published": "Дата публикации",
    "exposure_months": "Срок размещения, мес.",
    "operation_kind": "Тип сделки",
    "area_m2": "Площадь, м²",
    "object_type": "Тип объекта",
    "object_form": "Форма объекта",
    "cadastral_number": "Кадастровый номер",
    "latitude": "Широта",
    "longitude": "Долгота",
    "region": "Регион",
    "district_or_okrug": "Район или округ",
    "settlement": "Населённый пункт",
    "microdistrict_or_zone": "Микрорайон или зона",
    "street": "Улица",
    "house_number": "Дом",
    "seller_type": "Тип продавца",
    "seller_name": "Имя продавца",
    "seller_phone": "Телефон продавца",
    "wall_material": "Материал стен",
    "has_security": "Охрана",
    "floor_load_t_m2": "Нагрузка на пол, т/м²",
    "deal_type": "Форма сделки",
    "finish_type": "Тип отделки",
    "finish_state": "Состояние отделки",
    "has_nds": "НДС",
    "is_gab": "Готовый арендный бизнес",
    "encumbrances": "Обременения",
    "price": "Цена",
    "price_basis": "Единица цены",
    "rent_period": "Период аренды",
    "land_vri": "Разрешённое использование участка",
    "land_fenced": "Ограждение участка",
    "land_road_access": "Подъезд к участку",
    "land_communications": "Коммуникации участка",
    "land_relief": "Рельеф участка",
    "rooms": "Комнаты",
}
DETAIL_COLUMNS = {
    "external_id": "ID ru09",
    "url": "Ссылка",
    "address_raw": "Адрес",
    **FIELDS_RU,
    "source_price_per_m2": "Цена за м² с сайта, ₽",
    "source_price_per_m2_rent_period": "Период цены за м² с сайта",
    "description": "Описание",
}
STATUS_COLUMN = "Результат Qwen"
CHANGES_COLUMN = "Заполнено полей"
EVIDENCE_COLUMN = "Цитаты из описания"


def _candidates(eligible=None):
    listings = {}
    for operation in ("sale", "rent"):
        print(f"[ru09] раздел: {operation}")
        cards, _ = ru09.crawl_listing(1, operation_kind=operation, start_page=3)
        listings[operation] = iter(cards)

    records = []
    seen = set()

    def take(operation, count):
        target = len(records) + count
        while len(records) < target:
            ids = list(islice((item for item in listings[operation] if item not in seen),
                              target - len(records)))
            if not ids:
                break
            seen.update(ids)
            args = Namespace(operation=operation, ids=",".join(ids), no_details=False,
                             threads=ru09.DETAIL_THREADS)
            try:
                for record in ru09.collect(args, db=None):
                    if (record["check_status"] == STATUS_FOUND
                            and (record.get("description") or "").strip()
                            and missing_fields(record)
                            and (eligible is None or eligible(record))):
                        records.append(record)
            except SourceError as error:
                print(f"[ru09] {error}")

    half = SAMPLE_SIZE // 2
    take("sale", SAMPLE_SIZE - half)
    take("rent", half)
    for operation in listings:
        take(operation, SAMPLE_SIZE - len(records))
    return records


def _detail(record):
    row = {label: record.get(key) for key, label in DETAIL_COLUMNS.items()}
    row["Тип сделки"] = {"sale": "Продажа", "rent": "Аренда"}.get(record.get("operation_kind"))
    return row


def _compare(records, session, url, model, timeout):
    results = []
    transport_failed = False
    for number, record in enumerate(records, 1):
        progress = f"[Qwen {number}/{len(records)}] {record['url']} ru09 {record['external_id']}"
        missing = missing_fields(record)
        values = {}
        evidence = {}
        error = None
        elapsed = ""
        if transport_failed:
            error = "Не обработано после сбоя запроса к Ollama"
        else:
            print(f"{progress} — отправлено на обработку, ждём ответ Ollama "
                  f"(таймаут чтения {timeout:g} с).", flush=True)
            started = perf_counter()
            try:
                values, recheck_error = extract_with_recheck(
                    session, url, model, record["description"], missing, timeout,
                    report=lambda detail: print(f"{progress} — {detail}", flush=True),
                    evidence=evidence,
                )
                if recheck_error is not None:
                    error = f"Ошибка повторной проверки: {recheck_error}"
                    transport_failed = isinstance(recheck_error, requests.RequestException)
            except requests.RequestException as exc:
                transport_failed = True
                error = f"Ошибка запроса к Ollama: {exc}"
            except ValueError as exc:
                error = f"Ошибка обработки ответа: {exc}"
            elapsed = f" ({perf_counter() - started:.1f} с)"
        status = error or ("Дополнено" if values else "Подтверждённых значений нет")
        print(f"{progress} — {status}{elapsed}", flush=True)
        results.append((record, values, status, error is not None, evidence))
    return results


def _write_workbook(results, model, path):
    before, after, comparison = [], [], []
    pairs = [f"{label} · {moment}" for label in FIELDS_RU.values() for moment in ("до", "после")]
    compare_columns = ["ID ru09", "Тип сделки", "Ссылка", *pairs, CHANGES_COLUMN,
                       "Модель", STATUS_COLUMN]
    for record, values, status, failed, evidence in results:
        original = _detail(record)
        updated = _detail({**record, **values})
        before.append(original)
        labels_by_quote = {}
        for field, quotes in evidence.items():
            for quote in dict.fromkeys(quotes):
                labels_by_quote.setdefault(quote, []).append(FIELDS_RU[field])
        citations = "\n".join(f"{', '.join(labels)} — {quote}" for quote, labels in labels_by_quote.items())
        after.append({**updated, STATUS_COLUMN: status, EVIDENCE_COLUMN: citations[:32767]})
        row = {key: original[key] for key in ("ID ru09", "Тип сделки", "Ссылка")}
        for label in FIELDS_RU.values():
            row[f"{label} · до"] = original[label]
            row[f"{label} · после"] = updated[label]
        row.update({CHANGES_COLUMN: None if failed and not values else len(values), "Модель": model,
                    STATUS_COLUMN: status})
        comparison.append(row)

    columns = list(DETAIL_COLUMNS.values())
    export_xlsx_sheets([
        ("Сравнение", compare_columns, comparison),
        ("До Qwen", columns, before),
        ("После Qwen", [*columns, STATUS_COLUMN, EVIDENCE_COLUMN], after),
    ], path, table_layout=True)


def main():
    try:
        url, model, timeout = ollama_settings()
    except ValueError as error:
        print(f"[Qwen] {error}")
        return 2
    records = _candidates()
    if len(records) < SAMPLE_SIZE:
        print(f"[ru09] Подходящих объявлений: {len(records)} из {SAMPLE_SIZE}. Выгрузка не создана.")
        return 3
    print(f"[Qwen] Модель: {model}. Объявлений для проверки: {SAMPLE_SIZE}.", flush=True)
    with ollama_session(url) as session:
        results = _compare(records, session, url, model, timeout)
    target = PROJECT_ROOT / "exports" / "ru09"
    target.mkdir(parents=True, exist_ok=True)
    path = target / f"qwen_sample_{SAMPLE_SIZE}_{datetime.now():%Y%m%d_%H%M%S_%f}.xlsx"
    _write_workbook(results, model, path)
    failed = sum(result[3] for result in results)
    print(f"[Excel] {path}")
    print(f"[Qwen] Проверено успешно: {len(results) - failed}/{SAMPLE_SIZE}. Ошибок: {failed}.")
    return 5 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
