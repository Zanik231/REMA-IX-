"""Циан: запрос коммерческой выдачи через поиск профиля агента."""
import json
import os
import time
from pathlib import Path
from urllib.parse import urljoin, urlsplit

import requests

from .performance import measurements
from .records import (
    HTTP_TIMEOUT, STATUS_FOUND, USER_AGENT, SourceError, address_fields,
    new_listing, normalize_listing, operations, sanitize_text, to_float, to_int,
)
from .settings import PROJECT_ROOT

SOURCE_NAME = "Циан"
SEARCH_URL = "https://api.cian.ru/lk-specialist/v1/search-offers/"
PAGE_MARKER = '"$page"'
OBJECT_TYPES = {
    "office": "Офис", "warehouse": "Склад", "industry": "Производство",
    "shoppingArea": "Торговое", "freeAppointment": "Нежилое",
    "building": "Здание", "business": "Готовый бизнес",
}


def _json_object(value):
    return value if isinstance(value, dict) else {}


def _read_query(operation):
    variable = f"REMA_CIAN_{operation.upper()}_QUERY"
    path = PROJECT_ROOT / Path(os.getenv(variable) or f"config/cian-{operation}.json")
    try:
        query = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as error:
        raise SourceError(f"Не удалось прочитать JSON запроса из {path}.") from error
    if not isinstance(query, dict) or not query:
        raise SourceError(f"В {path} ожидается объект с телом запроса Циан.")
    return json.dumps(query, ensure_ascii=False)


def _cookie():
    value = os.getenv("CIAN_SEARCH_COOKIE")
    if value is None:
        path = PROJECT_ROOT / "config/cian-cookie.txt"
        try:
            value = path.read_text(encoding="utf-8-sig").strip()
        except (OSError, UnicodeError):
            value = ""
    if not value or "\r" in value or "\n" in value:
        raise SourceError("Задайте CIAN_SEARCH_COOKIE или запишите Cookie одной строкой в config/cian-cookie.txt.")
    return value


def _offers(session, query, page):
    payload = query.replace(PAGE_MARKER, str(page))
    try:
        with measurements.time("http"):
            response = session.post(SEARCH_URL, data=payload.encode("utf-8"),
                                    timeout=HTTP_TIMEOUT, allow_redirects=False)
    except (requests.RequestException, UnicodeError) as error:
        raise SourceError(f"Ошибка запроса ({type(error).__name__}).") from error
    if response.status_code != 200:
        raise SourceError(f"Циан вернул HTTP {response.status_code}. Проверьте доступ профиля агента.")
    try:
        body = _json_object(response.json())
    except ValueError as error:
        raise SourceError("Циан вернул ответ без JSON.") from error
    if not body.get("error") and not body.get("errors"):
        for container in (_json_object(body.get("data")), body):
            for key in ("offers", "offersSerialized"):
                items = container.get(key)
                if isinstance(items, list):
                    return items
    raise SourceError("В ответе Циан отсутствует массив объявлений.")


def _price(terms):
    price_type = terms.get("priceType")
    if price_type in (None, "all", "total", "whole"):
        basis = "total"
    elif price_type in ("squareMeter", "square_meter", "perSquareMeter", "per_sqm"):
        basis = "per_sqm"
    else:
        return {}
    price = to_float(terms.get("priceRur"))
    if price is None and terms.get("currency") in ("rur", "rub", "RUR", "RUB"):
        price = to_float(terms.get("price"))
    if price is None or price < 0:
        return {}
    period = terms.get("period") or terms.get("rentPeriod")
    return {"price": price, "price_basis": basis,
            "rent_period": period if period in ("month", "year") else None}


def _record(item, operation):
    item = _json_object(item)
    offer = _json_object(item.get("offer")) or item
    href = offer.get("fullUrl") or offer.get("url")
    if not isinstance(href, str) or not href:
        raise SourceError("В объявлении Циан отсутствует ссылка.")
    parts = urlsplit(urljoin("https://www.cian.ru/", href))
    if parts.scheme != "https" or not (parts.hostname == "cian.ru" or
                                         (parts.hostname or "").endswith(".cian.ru")):
        raise SourceError("В объявлении Циан указана ссылка на другой сайт.")
    path = parts.path.strip("/").split("/")
    if len(path) != 3 or path[:2] != [operation, "commercial"]:
        return None
    external_id = path[-1]
    if not external_id.isascii() or not external_id.isdecimal() or len(external_id) > 100:
        raise SourceError("В ссылке Циан отсутствует числовой ID.")

    geo = _json_object(offer.get("geo"))
    geo_parts = [_json_object(part) for part in geo.get("address", [])] if isinstance(geo.get("address"), list) else []
    names = [sanitize_text(part.get("name")) for part in geo_parts]
    address = ", ".join(filter(None, names)) or sanitize_text(geo.get("userInput"))
    category = sanitize_text(offer.get("category")).removesuffix(operation.title())
    record = new_listing(SOURCE_NAME, external_id, parts._replace(query="", fragment="").geturl(), operation)
    record.update(
        check_status=STATUS_FOUND, title=sanitize_text(offer.get("title")) or None,
        description=offer.get("description") if isinstance(offer.get("description"), str) else None,
        object_type_raw=OBJECT_TYPES.get(category),
        area_raw=offer.get("totalArea"), area_unit_raw="м²", floor=to_int(offer.get("floorNumber")),
        **address_fields(address),
    )
    for part in geo_parts:
        if part.get("type") in ("region", "district"):
            key = "region" if part["type"] == "region" else "district_or_okrug"
            record[key] = sanitize_text(part.get("name")) or record.get(key)
    record.update(_price(_json_object(offer.get("bargainTerms"))))
    normalize_listing(record)
    if record["area_m2"] is None:
        raise SourceError(f"В карточке {external_id} отсутствует площадь.")
    return record


def _records(session, args, operation):
    query = _read_query(operation)
    if args.pages > 1 and PAGE_MARKER not in query:
        raise SourceError('Замените номер страницы в теле запроса на "$page" или укажите --pages 1.')
    seen = set()
    failures = 0
    for page in range(1, args.pages + 1):
        items = _offers(session, query, page)
        if not items:
            break
        added = 0
        for item in items:
            try:
                record = _record(item, operation)
            except (SourceError, ValueError) as error:
                print(f"[cian/{operation}] {error}")
                failures += 1
                continue
            if record is None or record["external_id"] in seen:
                continue
            seen.add(record["external_id"])
            added += 1
            yield record
            if args.limit and len(seen) >= args.limit:
                break
        if not added:
            raise SourceError(f"Страница {page}: отсутствуют новые коммерческие карточки нужного типа сделки.")
        if args.limit and len(seen) >= args.limit:
            break
        if page < args.pages:
            time.sleep(1)
    if failures:
        raise SourceError(f"Ошибки разбора карточек: {failures}.")


def collect(args, _db):
    errors = []
    seen = set()
    with requests.Session() as session:
        session.headers.update({
            "Cookie": _cookie(), "User-Agent": USER_AGENT, "Content-Type": "application/json",
            "Accept": "application/json", "Origin": "https://www.cian.ru",
            "Referer": "https://www.cian.ru/",
        })
        for operation in operations(args.operation):
            try:
                for record in _records(session, args, operation):
                    external_id = record["external_id"]
                    if external_id not in seen:
                        seen.add(external_id)
                        yield record
            except SourceError as error:
                errors.append(f"{operation}: {error}")
    if errors:
        raise SourceError(" | ".join(errors))
