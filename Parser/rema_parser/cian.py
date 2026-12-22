"""Циан: публичные карточки; кабинет агента — дополнительный режим."""
import json
import os
import time
from pathlib import Path
from urllib.parse import urlsplit

import requests

from .performance import measurements
from .records import (
    HTTP_TIMEOUT, STATUS_FOUND, USER_AGENT, SourceError, address_fields,
    new_listing, normalize_listing, operations, sanitize_text, to_float, to_int,
    PROPERTY_VIEWS, VIEW_LAND, property_kinds,
)
from .settings import PROJECT_ROOT

SOURCE_NAME = "Циан"
SEARCH_URL = "https://api.cian.ru/lk-specialist/v1/search-offers/"
PAGE_MARKER = '"$page"'
OBJECT_TYPES = {
    "commercialLand": "Коммерческий участок", "land": "Земельный участок",
    "office": "Офис", "warehouse": "Склад", "industry": "Производство",
    "shoppingArea": "Торговля", "freeAppointment": "Нежилое",
    "building": "Здание", "business": "Готовый бизнес", "freeAppointmentObject": "Нежилое",
}


def _json_object(value):
    return value if isinstance(value, dict) else {}


def _read_query(operation, *, kind="commercial", optional=False):
    prefix = "land-" if kind == "land" else ""
    env_prefix = "REMA_CIAN_LAND" if kind == "land" else "REMA_CIAN"
    variable = f"{env_prefix}_{operation.upper()}_QUERY"
    configured = os.getenv(variable)
    path = PROJECT_ROOT / Path(configured or f"config/cian-{prefix}{operation}.json")
    try:
        query = json.loads(path.read_text(encoding="utf-8-sig"))
    except FileNotFoundError as error:
        if optional and not configured:
            print(f"[cian/land/{operation}] Для сбора участков сохраните JSON запроса в {path}.")
            return None
        raise SourceError(f"Не найден JSON запроса Циан в {path}.") from error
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
    elif price_type in ("squareMeter", "square_meter", "perSquareMeter", "per_sqm", "forMeter"):
        basis = "per_sqm"
    else:
        return {}
    price = to_float(terms.get("priceRur"))
    if price is None and terms.get("currency") in ("rur", "rub", "RUR", "RUB"):
        price = to_float(terms.get("price"))
    if price is None or price < 0:
        return {}
    period = sanitize_text(terms.get("period") or terms.get("rentPeriod") or terms.get("paymentPeriod"))
    period = {"monthly": "month", "annual": "year", "yearly": "year"}.get(period, period)
    return {"price": price, "price_basis": basis,
            "rent_period": period if period in ("month", "year") else None}


def _vat_fields(offer, facts):
    terms = _json_object(offer.get("bargainTerms"))
    return ([(key, facts[key]) for key in ("ндс", "налог", "налогообложение") if key in facts]
            + [("vatType", terms.get("vatType")), ("vatIncluded", terms.get("vatIncluded"))])


def _base_record(offer, operation, kind, *, url=None):
    """Общие данные JSON. Проверяем адрес и нормализуем после добавления всех полей карточки."""
    from .cian_public import _structured, _url

    href = url or offer.get("fullUrl") or offer.get("url")
    if not isinstance(href, str) or not href:
        raise SourceError("В объявлении Циан отсутствует ссылка.")
    parts = urlsplit(_url(href, "https://www.cian.ru/"))
    path = parts.path.strip("/").split("/")
    if len(path) != 3 or path[0] != operation:
        return None
    category = sanitize_text(offer.get("category")).removesuffix(operation.title())
    is_land = PROPERTY_VIEWS[kind] == VIEW_LAND
    is_land_offer = (path[1] == "suburban" and category == "land"
                     or path[1] == "commercial" and category == "commercialLand")
    if (is_land and not is_land_offer) or (not is_land and (is_land_offer or path[1] != "commercial")):
        return None
    external_id = path[-1]
    if not external_id.isascii() or not external_id.isdecimal() or len(external_id) > 100:
        raise SourceError("В ссылке Циан отсутствует числовой ID.")
    offer_id = offer.get("id") or offer.get("cianId")
    if offer_id is not None and str(offer_id) != external_id:
        raise SourceError("ID объявления Циана не совпадает с ID в ссылке.")

    geo = _json_object(offer.get("geo"))
    geo_parts = [_json_object(part) for part in geo.get("address", [])] if isinstance(geo.get("address"), list) else []
    names = [sanitize_text(part.get("name")) for part in geo_parts]
    address = ", ".join(filter(None, names)) or sanitize_text(geo.get("userInput"))
    record = new_listing(SOURCE_NAME, external_id, parts._replace(query="", fragment="").geturl(), operation)
    area_raw, area_unit = offer.get("totalArea"), "м²"
    if is_land:
        if offer.get("landArea") is not None:
            area_raw, area_unit = offer["landArea"], "сотка"
        elif category != "commercialLand":
            area_raw = None
    record.update(
        check_status=STATUS_FOUND, title=sanitize_text(offer.get("title")) or None, object_view=PROPERTY_VIEWS[kind],
        description=offer.get("description") if isinstance(offer.get("description"), str) else None,
        object_type_raw=OBJECT_TYPES.get(category),
        area_raw=area_raw, area_unit_raw=area_unit, floor=to_int(offer.get("floorNumber")),
        **address_fields(address),
    )
    terms = _json_object(offer.get("bargainTerms"))
    record.update(_price(terms))
    # Полная сумма из другого блока может быть указана за иной период.
    if record.get("price_basis") == "per_sqm":
        record.update(source_price_per_m2=record["price"], source_price_per_m2_rent_period=record["rent_period"])
    _structured(record, offer)
    if record.get("power_kw") is None:
        record["power_kw"] = to_int(_json_object(offer.get("electricity")).get("power"))
    user = _json_object(offer.get("user"))
    if user.get("isHidden") is not True:
        record["seller_name"] = sanitize_text(user.get("agencyName")) or None
    if offer.get("isByHomeowner") is True or offer.get("isByCommercialOwner") is True:
        record["seller_type"] = "Собственник"
    elif user.get("isBuilder") is True:
        record["seller_type"] = "Застройщик"
    elif user.get("isAgent") is True:
        record["seller_type"] = "Агентство"
    if isinstance(offer.get("hasSecurity"), bool):
        record["has_security"] = offer["hasSecurity"]
    if isinstance(offer.get("hasEncumbrances"), bool):
        record["encumbrances"] = "Есть" if offer["hasEncumbrances"] else "Нет"
    if (income := to_float(offer.get("monthlyIncome"))) is not None:
        record["monthly_income"] = income
    if operation == "rent":
        lease = {"direct": "Прямая аренда", "sublease": "Субаренда"}.get(sanitize_text(terms.get("leaseType")))
        if lease:
            record["deal_type"] = lease
        monthly = to_float(offer.get("priceTotalPerMonthRur"))
        if monthly is not None and monthly >= 0:
            record.update(price=monthly, price_basis="total", rent_period="month")
        annual_rate = to_float(offer.get("pricePerUnitAreaPerYearRur"))
        if not is_land and annual_rate is not None and annual_rate >= 0:
            record.update(source_price_per_m2=annual_rate, source_price_per_m2_rent_period="year")
    utilities = []
    for key, label in (("hasWater", "Вода"), ("hasGas", "Газ"), ("hasElectricity", "Электричество"),
                       ("hasDrainage", "Канализация")):
        if isinstance(offer.get(key), bool):
            utilities.append(label + (": есть" if offer[key] else ": нет"))
    if utilities:
        field = "land_communications" if is_land else "engineering"
        record[field] = "; ".join(filter(None, [record.get(field), *utilities]))
    if offer.get("hasParking") is True and not record.get("logistics"):
        record["logistics"] = "Есть парковка"
    return record


def _record(item, operation, *, kind="commercial"):
    from .cian_public import description_fields, _apply_facts, _data_facts
    from .vat import apply_vat

    item = _json_object(item)
    offer = _json_object(item.get("offer")) or item
    record = _base_record(offer, operation, kind)
    if record is None:
        return None
    facts = _data_facts(offer)
    if item is not offer:
        facts.update(_data_facts(item))
    independent_rate = _apply_facts(record, facts, kind, offer=offer)
    description_fields(record, kind)
    record["cian_explicit_facts"] = facts
    apply_vat(record, _vat_fields(offer, facts))
    return normalize_listing(record, independent_rate=independent_rate)


def _records(session, args, operation, *, kind="commercial"):
    query = _read_query(operation, kind=kind, optional=kind == "land" and args.property_type == "both")
    if query is None:
        return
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
                record = _record(item, operation, kind=kind)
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
            raise SourceError(f"Страница {page}: отсутствуют новые карточки нужного раздела и типа сделки.")
        if args.limit and len(seen) >= args.limit:
            break
        if page < args.pages:
            time.sleep(1)
    if failures:
        raise SourceError(f"Ошибки разбора карточек: {failures}.")


def _collect_agent(args):
    errors = []
    seen = set()
    with requests.Session() as session:
        session.headers.update({
            "Cookie": _cookie(), "User-Agent": USER_AGENT, "Content-Type": "application/json",
            "Accept": "application/json", "Origin": "https://www.cian.ru",
            "Referer": "https://www.cian.ru/",
        })
        for kind in property_kinds(args):
            for operation in operations(args.operation):
                try:
                    for record in _records(session, args, operation, kind=kind):
                        external_id = record["external_id"]
                        if external_id not in seen:
                            seen.add(external_id)
                            yield record
                except SourceError as error:
                    errors.append(f"{kind}/{operation}: {error}")
    if errors:
        raise SourceError(" | ".join(errors))


def collect(args, _db, *, progress=None):
    from .cian_public import audit_records, collect_public

    records = _collect_agent(args) if getattr(args, "cian_agent_api", False) else collect_public(
        args, db=_db, defer_screenshot=_db is not None or getattr(args, "full", False), progress=progress)
    yield from audit_records(records, getattr(args, "cian_audit", "logs/cian-fields.json"), progress=progress,
                             recent=getattr(args, "cian_recent", None))
