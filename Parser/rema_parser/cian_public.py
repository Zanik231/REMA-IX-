"""Публичная выдача Циана и характеристики отдельных карточек.

Не обращается к закрытым API контактов. Локальное решение CAPTCHA включается отдельно.
Неизвестная разметка и страницы проверки не считаются пустой выдачей.
"""
import json
import os
import time
from contextlib import contextmanager
from datetime import datetime
from urllib.parse import parse_qsl, urlencode, urljoin, urlsplit

from bs4 import BeautifulSoup
from .media import MediaError, capture_browser_listing

from .records import (
    PROPERTY_VIEWS, STATUS_FOUND, TOMSK_TIMEZONE, SourceError, _number_and_unit,
    address_fields, new_listing, normalize_listing, operations, parse_price_block,
    property_kinds, sanitize_text, to_float, to_int,
)
from .renovation import normalize_renovation_state
from .settings import PROJECT_ROOT

BASE = "https://tomsk.cian.ru/"
CATALOG_CARDS = '[data-name="CardComponent"], [data-name="CommercialOfferCard"]'
CATALOG_EMPTY = '[data-name="EmptyOffers"], [data-name="EmptySearch"], [data-name="EmptyListingBanner"]'
CATALOG_READY = CATALOG_CARDS + ', ' + CATALOG_EMPTY
DETAIL_READY = 'h1, [data-name="OfferTitle"]'
FACT_ROWS = (
    '[data-name="OfferSummaryInfoItem"], [data-name="ObjectFactoidsItem"], '
    '[data-name="GeneralInfoSectionRow"], [data-name="OfferSummaryInfoGroup"], '
    '[data-name="AdditionalFeaturesItem"], [data-name="AdditionalFeatureItem"], '
    '[data-name="OfferFactItem"], tr'
)


class CianAccessError(SourceError):
    """Повторять тот же запрос в других разделах до ручной проверки бессмысленно."""


def _url(value, base=BASE):
    try:
        parts = urlsplit(urljoin(base, value))
        valid = (parts.scheme == "https" and parts.hostname and
                 (parts.hostname == "cian.ru" or parts.hostname.endswith(".cian.ru")) and
                 not parts.username and not parts.password and parts.port in (None, 443))
    except (ValueError, TypeError) as error:
        raise SourceError("Некорректная ссылка Циана.") from error
    if not valid:
        raise SourceError("Ожидается HTTPS-ссылка на cian.ru.")
    return parts._replace(fragment="").geturl()


def _card_url(value, operation, kind, base=BASE):
    url = urlsplit(_url(value, base))
    path = url.path.strip("/").split("/")
    sections = ("commercial", "suburban") if kind == "land" else ("commercial",)
    if (len(path) != 3 or path[0] != operation or path[1] not in sections or
            not path[2].isascii() or not path[2].isdecimal() or len(path[2]) > 100):
        raise SourceError("Ссылка не соответствует разделу и типу сделки Циана.")
    return path[2], url._replace(query="").geturl()


def _text(soup, selectors):
    for selector in selectors.split(","):
        node = soup.select_one(selector.strip())
        if node:
            value = sanitize_text(node.get("content") or node.get_text(" ", strip=True))
            if value:
                return value
    return None


def _check_page(html):
    soup = html if isinstance(html, BeautifulSoup) else BeautifulSoup(html, "html.parser")
    body = soup.get_text(" ", strip=True).casefold()
    if (soup.select_one('js-challenge-loader, #id_captcha_frame_div') or
            "пожалуйста, пройдите проверку" in body or "доступ временно ограничен" in body):
        raise SourceError("Циан показывает CAPTCHA/проверку браузера. Пройдите её вручную в Chromium; "
                          "авторизация и CAPTCHA — разные проверки.")
    return soup


def _json_values(soup):
    """Читаем JSON, а не исполняем JavaScript из карточки."""
    decoder = json.JSONDecoder()
    for script in soup.find_all("script"):
        content = (script.string or "").strip()
        if script.get("type") in ("application/json", "application/ld+json"):
            try:
                yield json.loads(content)
            except ValueError:
                continue
        # Публичный hydration state Циана: window._cianConfig.push({...}).
        if not content.startswith("window._cianConfig"):
            continue
        cursor = 0
        while cursor < len(content):
            candidates = [(content.find(method, cursor), method) for method in (".push(", ".concat(")]
            candidates = [(index, method) for index, method in candidates if index >= 0]
            if not candidates:
                break
            marker, method = min(candidates)
            start = marker + len(method)
            raw = content[start:].lstrip()
            cursor = start
            try:
                value, end = decoder.raw_decode(raw)
                cursor = start + len(content[start:]) - len(raw) + end
            except ValueError:
                # JS-обёртка может иметь некавыченные key/value, сами данные — JSON.
                value_marker = raw.find("value:")
                if value_marker < 0:
                    continue
                try:
                    value, _ = decoder.raw_decode(raw[value_marker + 6:].lstrip())
                except ValueError:
                    continue
            yield value


def _walk(value):
    if isinstance(value, dict):
        yield value
        for child in value.values():
            yield from _walk(child)
    elif isinstance(value, list):
        for child in value:
            yield from _walk(child)


def _offer(soup, external_id):
    for value in _json_values(soup):
        for item in _walk(value):
            if not ("category" in item and ("totalArea" in item or "landArea" in item or "land" in item)):
                continue
            item_id = item.get("id") or item.get("cianId")
            href = item.get("fullUrl") or item.get("url")
            if str(item_id) == external_id:
                return item
            if isinstance(href, str) and urlsplit(href).path.rstrip("/").rsplit("/", 1)[-1] == external_id:
                return item
    return {}


def _offer_data(soup, external_id):
    for value in _json_values(soup):
        for item in _walk(value):
            offer = item.get("offer")
            if isinstance(offer, dict) and str(offer.get("id") or offer.get("cianId")) == external_id:
                if "category" in offer:
                    return item
    return {}


def _data_facts(data):
    facts = {}
    for section in data.get("features", []):
        if not isinstance(section, dict):
            continue
        for item in section.get("features", []):
            if isinstance(item, dict) and item.get("label") and item.get("value") is not None:
                facts[sanitize_text(item["label"]).casefold().rstrip(":")] = sanitize_text(item["value"])
    for key in ("factoids", "sidebar"):
        for item in data.get(key, []):
            if isinstance(item, dict) and item.get("title") and item.get("value") is not None:
                facts[sanitize_text(item["title"]).casefold().rstrip(":")] = sanitize_text(item["value"])
    return facts


def _facts(soup):
    facts = {}
    for term in soup.select("dt"):
        value = term.find_next_sibling("dd")
        if value:
            facts[sanitize_text(term.get_text(" ", strip=True)).casefold().rstrip(":")] = sanitize_text(value.get_text(" ", strip=True))
    for row in soup.select(FACT_ROWS):
        if row.get("data-name") == "ObjectFactoidsItem":
            children = row.select("span")
        else:
            children = [child for child in row.find_all(recursive=False) if child.get_text(strip=True)]
        if len(children) == 2:
            label, value = (sanitize_text(node.get_text(" ", strip=True)) for node in children)
            if label and value:
                facts[label.casefold().rstrip(":")] = value
    return facts


def _bool(value):
    if isinstance(value, bool):
        return value
    return {"да": True, "есть": True, "нет": False, "отсутствует": False}.get(sanitize_text(value).casefold())


def _date(value):
    try:
        if isinstance(value, (float, int)) and not isinstance(value, bool):
            return datetime.fromtimestamp(value, TOMSK_TIMEZONE).date()
        if isinstance(value, str):
            return datetime.fromisoformat(value.replace("Z", "+00:00")).date()
    except (ValueError, OverflowError, OSError):
        pass
    return None


def _structured(record, offer):
    building = offer.get("building") if isinstance(offer.get("building"), dict) else {}
    terms = offer.get("bargainTerms") if isinstance(offer.get("bargainTerms"), dict) else {}
    for target, source, key, convert in (
        ("floors_total", building, "floorsCount", to_int),
        ("building_year", building, "buildYear", to_int),
        ("ceiling_height_m", offer, "ceilingHeight", to_float),
        ("ceiling_height_m", building, "ceilingHeight", to_float),
        ("power_kw", offer, "electricityPower", to_int),
        ("has_security", building, "hasSecurity", _bool),
        ("monthly_income", terms, "monthlyIncome", to_float),
    ):
        if source.get(key) is not None:
            record[target] = convert(source[key])
    for key in ("publicationDate", "creationDate", "addedTimestamp"):
        if date := _date(offer.get(key)):
            record["date_published"] = date
            break
    record["cadastral_number"] = sanitize_text(offer.get("cadastralNumber")) or None
    record["object_form"] = "building" if str(offer.get("category", "")).startswith("building") else None
    record["has_separate_entrance"] = {"separate": True, "common": False,
        "separateFromStreet": True, "separateFromYard": True,
        "commonFromStreet": False, "commonFromYard": False}.get(offer.get("inputType"))
    record["has_nds"] = {"included": True, "notIncluded": False, "usn": False}.get(terms.get("vatType"))
    record["finish_state"] = normalize_renovation_state({
        "no": "без отделки", "cosmetic": "косметический ремонт", "design": "отличное состояние",
    }.get(offer.get("repairType")))
    condition = {"finishing": "черновая отделка", "cosmeticRepairsRequired": "требуется ремонт",
                 "majorRepairsRequired": "требуется ремонт"}.get(offer.get("conditionType"))
    if condition:
        record["finish_state"] = condition
    land = offer.get("land") if isinstance(offer.get("land"), dict) else {}
    if record.get("object_view") == PROPERTY_VIEWS["land"] and land.get("area") is not None:
        record["area_raw"] = land["area"]
        record["area_unit_raw"] = {"hectare": "га", "sotka": "сотка", "squareMeter": "м²"}.get(land.get("areaUnitType"))
    engineering = []
    for key, label, mapping in (
        ("heatingType", "Отопление", {"autonomous": "автономное", "central": "центральное", "no": "нет"}),
        ("ventilationType", "Вентиляция", {"forced": "принудительная", "natural": "естественная", "no": "нет"}),
        ("conditioningType", "Кондиционирование", {"central": "центральное", "local": "местное", "no": "нет"}),
    ):
        if building.get(key) in mapping:
            engineering.append(f"{label}: {mapping[building[key]]}")
    if engineering:
        record["engineering"] = "; ".join(engineering)
    parking = building.get("parking") if isinstance(building.get("parking"), dict) else {}
    parking_type = {"ground": "наземная", "underground": "подземная", "multilevel": "многоуровневая"}.get(parking.get("type"))
    if parking_type:
        record["logistics"] = f"Парковка: {parking_type}"
    contract = {"sale": "Прямая продажа / Свободная продажа", "direct": "Прямая аренда",
                "sublease": "Субаренда"}.get(terms.get("contractType"))
    if contract:
        record["deal_type"] = contract
    rate = to_float(offer.get("pricePerUnitAreaRur"))
    if rate is not None and rate >= 0 and record.get("object_view") != PROPERTY_VIEWS["land"]:
        record["source_price_per_m2"] = rate
        record["source_price_per_m2_rent_period"] = record.get("rent_period")
    total_price = to_float(offer.get("priceTotalRur"))
    if total_price is not None and total_price >= 0:
        record.update(price=total_price, price_basis="total")
    geo = offer.get("geo") if isinstance(offer.get("geo"), dict) else {}
    coordinates = geo.get("coordinates") if isinstance(geo.get("coordinates"), dict) else {}
    for target, key, lower, upper in (("latitude", "lat", -90, 90), ("longitude", "lng", -180, 180)):
        value = to_float(coordinates.get(key))
        if value is not None and lower <= value <= upper:
            record[target] = value
    parts = geo.get("address") if isinstance(geo.get("address"), list) else []
    for part in parts:
        if not isinstance(part, dict) or not part.get("name"):
            continue
        field = {"region": "region", "district": "district_or_okrug", "raion": "district_or_okrug",
                 "location": "settlement", "city": "settlement", "settlement": "settlement",
                 "street": "street", "house": "house_number", "microdistrict": "microdistrict_or_zone",
                 "mikroraion": "microdistrict_or_zone"}.get(part.get("type"))
        if part.get("type") == "location" and part.get("locationTypeId") in (2, 3, 4):
            field = "region"
        if field:
            record[field] = sanitize_text(part.get("fullName") if field == "region" else part["name"])


def _apply_facts(record, facts, kind):
    def get(*labels):
        return next((facts[label] for label in labels if facts.get(label)), None)

    area = get("площадь участка") if kind == "land" else get("общая площадь", "площадь")
    if area:
        value, unit = _number_and_unit(area)
        if unit:
            record.update(area_raw=value, area_unit_raw=unit)
    floor = get("этаж")
    if floor:
        current, separator, total = floor.partition(" из ")
        value = to_int(current)
        if value is not None:
            record["floor"] = value
        if separator and to_int(total) is not None:
            record["floors_total"] = to_int(total)
    for target, labels in {
        "floors_total": ("количество этажей", "этажей в здании"),
        "building_year": ("год постройки",),
    }.items():
        if (value := to_int(get(*labels))) is not None:
            record[target] = value
    for target, labels, units, convert in (
        ("ceiling_height_m", ("высота потолков",), ("м",), to_float),
        ("power_kw", ("электрическая мощность", "выделенная мощность"), ("квт",), to_int),
        ("floor_load_t_m2", ("нагрузка на пол",), ("т/м²", "т/м2"), to_float),
    ):
        raw = get(*labels)
        if raw:
            value, unit = _number_and_unit(raw)
            if unit.casefold() in units:
                record[target] = convert(value)
    for target, labels in {
        "cadastral_number": ("кадастровый номер",), "wall_material": ("материал здания", "материал стен"),
        "land_vri": ("вид разрешённого использования", "разрешённое использование", "статус участка"),
        "land_road_access": ("подъезд к участку",), "land_relief": ("рельеф",),
        "encumbrances": ("обременения",), "deal_type": ("тип сделки", "тип аренды"),
        "finish_type": ("материал отделки",),
        "seller_name": ("продавец", "арендодатель"), "seller_type": ("тип продавца",),
        "object_type_raw": ("тип помещения", "тип объекта", "категория земель"),
    }.items():
        if value := get(*labels):
            record[target] = value
    if value := get("состояние", "ремонт"):
        record["finish_state"] = normalize_renovation_state(value)
    for target, labels in {
        "has_security": ("охрана",), "is_gab": ("готовый арендный бизнес",),
        "land_fenced": ("ограждение",),
    }.items():
        if (value := _bool(get(*labels))) is not None:
            record[target] = value
    if value := get("вход"):
        record["has_separate_entrance"] = {"отдельный": True, "общий": False,
            "отдельный с улицы": True, "отдельный со двора": True,
            "общий с улицы": False, "общий со двора": False}.get(value.casefold())
    if value := get("ндс"):
        record["has_nds"] = {"включён": True, "включен": True, "включён в стоимость": True,
                             "без ндс": False, "усн": False, "не включён": False}.get(value.casefold())
    if value := get("месячный арендный поток", "мап"):
        parsed = parse_price_block(value)
        if parsed.get("price_basis") == "total" and parsed.get("rent_period") in (None, "month"):
            record["monthly_income"] = parsed["price"]
    if value := get("налог"):
        words = value.casefold().split()
        if "ндс" in words:
            if "включён" in words or "включен" in words:
                record["has_nds"] = True
            elif "не облагается" in value.casefold() or "не включён" in value.casefold():
                record["has_nds"] = False
    if value := get("цена за метр"):
        rate = parse_price_block(value)
        if rate.get("price") is not None:
            record["source_price_per_m2"] = rate["price"]
            record["source_price_per_m2_rent_period"] = rate.get("rent_period")
    if kind == "land":
        for label, factor in (("цена за сотку", 100), ("цена за гектар", 10000)):
            if value := get(label):
                rate = parse_price_block(value)
                if rate.get("price") is not None:
                    record["source_price_per_m2"] = (rate["price"] if rate["price_basis"] == "per_sqm"
                                                      else round(rate["price"] / factor, 2))
                    record["source_price_per_m2_rent_period"] = rate.get("rent_period")
    if value := get("дата публикации"):
        record["date_published"] = _date(value)
    engineering = [f"{label}: {facts[label]}" for label in
                   ("отопление", "водоснабжение", "канализация", "вентиляция", "электричество", "газ") if facts.get(label)]
    if engineering:
        record["land_communications" if kind == "land" else "engineering"] = "; ".join(engineering)
    logistics = [f"{label}: {facts[label]}" for label in ("парковка", "ворота", "погрузка и разгрузка") if facts.get(label)]
    if logistics:
        record["logistics"] = "; ".join(logistics)


def detail(html, operation, *, kind="commercial", url=None):
    from .cian import _record

    soup = _check_page(html)
    canonical = soup.select_one('link[rel="canonical"][href]')
    if url is None:
        if canonical is None:
            raise SourceError("В сохранённой карточке Циана отсутствует canonical-ссылка.")
        url = canonical["href"]
    external_id, url = _card_url(url, operation, kind)
    if canonical is not None and _card_url(canonical["href"], operation, kind)[0] != external_id:
        raise SourceError("Циан перенаправил на другое объявление.")
    title = _text(soup, DETAIL_READY)
    if not title:
        raise SourceError("На странице нет заголовка карточки Циана; возможно, нужен вход или изменилась разметка.")
    data = _offer_data(soup, external_id)
    offer = data.get("offer") or _offer(soup, external_id)
    if offer:
        record = _record({**offer, "fullUrl": url}, operation, kind=kind)
        if record is None:
            return None
    else:
        if kind == "land" and "/commercial/" in url:
            raise SourceError("Не удалось подтвердить, что коммерческая карточка относится к земле.")
        if kind == "land" and not title.casefold().startswith(("участок", "земельный участок", "продажа участка", "аренда участка")):
            raise SourceError("Не удалось подтвердить, что карточка относится к земельному участку.")
        record = new_listing("Циан", external_id, url, operation)
        record.update(check_status=STATUS_FOUND, object_view=PROPERTY_VIEWS[kind], floor=None)
    record["title"] = title
    record["description"] = record.get("description") or _text(soup, '[data-name="Description"] [itemprop="description"], '
                                  '[data-name="DescriptionText"], [itemprop="description"], [data-name="Description"]')
    facts = {**_data_facts(data), **_facts(soup)}
    address = _text(soup, '[data-name="AddressContainer"], [itemprop="address"]')
    if address:
        record.update({key: value for key, value in address_fields(address).items() if value is not None})
    _structured(record, offer)
    _apply_facts(record, facts, kind)
    agent = data.get("agent") if isinstance(data.get("agent"), dict) else {}
    record["seller_name"] = record.get("seller_name") or sanitize_text(agent.get("companyName") or agent.get("name")) or None
    record["seller_type"] = record.get("seller_type") or {"agency": "Агентство", "developer": "Застройщик",
        "private": "Частное лицо"}.get(agent.get("accountType"))
    if offer.get("isByCommercialOwner") is True or offer.get("isByHomeowner") is True:
        record["seller_type"] = "Собственник"
    phones = offer.get("phones") if isinstance(offer.get("phones"), list) else []
    for phone in phones:
        if not isinstance(phone, dict):
            continue
        value = str(phone.get("countryCode") or "") + str(phone.get("number") or "")
        digits = "".join(char for char in value if char.isdecimal() and char.isascii())
        if len(digits) in (10, 11):
            record["seller_phone"] = digits
            break
    price = (_text(soup, '[data-testid="price-amount"]') or
             (data.get("offerPrice") if isinstance(data.get("offerPrice"), str) else None))
    if price:
        record.update(parse_price_block(price))
    elif not offer or record.get("price") is None:
        price = _text(soup, '[data-name="PriceInfo"] [itemprop="price"], [data-name="PriceInfo"]')
        if price:
            record.update(parse_price_block(price))
    if date := _text(soup, 'meta[itemprop="datePublished"], time[itemprop="datePublished"]'):
        record["date_published"] = _date(date)
    record["seller_name"] = record.get("seller_name") or _text(soup, '[data-name="AuthorName"]')
    phone = soup.select_one('a[href^="tel:"]')
    if phone:
        digits = "".join(char for char in phone["href"][4:] if char.isdecimal() and char.isascii())
        if len(digits) in (10, 11):
            record["seller_phone"] = digits
    record["cian_explicit_facts"] = facts
    record["cian_auth_required"] = soup.select_one('[data-name="AuthRequiredBlock"]') is not None
    if record["cian_auth_required"]:
        record["notes"].append("Циан просит войти для просмотра всей информации. Собраны доступные данные; полнота требует проверки после входа.")
    secondary_rate = None
    if any(facts.get(label) for label in ("цена за метр", "цена за сотку", "цена за гектар")):
        secondary_rate = record.get("source_price_per_m2"), record.get("source_price_per_m2_rent_period")
    normalize_listing(record)
    if secondary_rate is not None:
        record["source_price_per_m2"], record["source_price_per_m2_rent_period"] = secondary_rate
    if record["area_m2"] is None:
        record["notes"].append("На карточке не найдена площадь с известной единицей; запись в БД может быть пропущена.")
    if not offer and record["area_m2"] is None and record.get("price") is None:
        raise SourceError("Не распознаны ни площадь, ни цена Циана: проверьте разметку или доступ к карточке.")
    return record


def search_url(kind, operation, page):
    prefix = "REMA_CIAN_LAND" if kind == "land" else "REMA_CIAN"
    default = "cat.php?" + urlencode({"deal_type": operation, "engine_version": 2,
                                      "offer_type": "suburban" if kind == "land" else "commercial",
                                      "region": 5016, **({"object_type[0]": 3} if kind == "land" else {})})
    parts = urlsplit(_url(os.getenv(f"{prefix}_{operation.upper()}_URL") or urljoin(BASE, default)))
    query = [(key, value) for key, value in parse_qsl(parts.query, keep_blank_values=True) if key != "p"]
    if page > 1:
        query.append(("p", str(page)))
    return parts._replace(query=urlencode(query)).geturl()


def catalog(html, url, operation, kind):
    soup = _check_page(html)
    cards = soup.select(CATALOG_CARDS)
    if not cards:
        if soup.select_one(CATALOG_EMPTY):
            return [], False
        raise SourceError("Нет карточек и явного признака пустой выдачи Циана; проверьте доступ и разметку.")
    links = {}
    for card in cards:
        for link in card.select('a[href]'):
            try:
                external_id, href = _card_url(link["href"], operation, kind, url)
            except SourceError:
                continue
            links[external_id] = href
    if not links:
        raise SourceError("В выдаче Циана не найдены ссылки выбранного раздела.")
    current = int(dict(parse_qsl(urlsplit(url).query)).get("p", "1"))
    has_next = bool(soup.select_one('a[rel="next"]'))
    for link in soup.select('[data-name="Pagination"] a[href]'):
        value = dict(parse_qsl(urlsplit(link["href"]).query)).get("p")
        has_next |= value == str(current + 1)
    return list(links.items()), has_next


@contextmanager
def open_browser(wait_seconds=600, *, login=False, local_captcha=False):
    try:
        from playwright.sync_api import Error, TimeoutError, sync_playwright
    except ImportError as error:
        raise SourceError(r"Для Циана установите Chromium: scripts\install_media.bat.") from error
    profile = PROJECT_ROOT / "config/cian-browser"
    profile.mkdir(parents=True, exist_ok=True)
    try:
        with sync_playwright() as playwright:
            context = playwright.chromium.launch_persistent_context(
                str(profile), headless=False, viewport={"width": 1366, "height": 900}, locale="ru-RU")
            try:
                page = context.pages[0] if context.pages else context.new_page()
                if login:
                    page.goto(BASE, wait_until="domcontentloaded", timeout=45000)
                    print("[cian] Войдите в свой аккаунт вручную в Chromium. Парсер ожидает вход "
                          f"до {wait_seconds} сек.; пароль/SMS вводятся только на сайте.", flush=True)
                    deadline = time.monotonic() + wait_seconds
                    login_captcha_attempted = False
                    while True:
                        if local_captcha and not login_captcha_attempted:
                            if any(frame.locator('.captcha-root .captcha-img img').count() for frame in page.frames):
                                login_captcha_attempted = True
                                from .cian_captcha import try_solve
                                try_solve(page, '[data-name="HeaderLayout"]')
                        soup = BeautifulSoup(page.content(), "html.parser")
                        authenticated = any(obj.get("isAuthenticated") is True
                                            for value in _json_values(soup) for obj in _walk(value))
                        authenticated |= (soup.select_one('[data-name="UserRelated"]') is not None and
                                          soup.select_one('[data-name="LoginButton"]') is None)
                        if authenticated:
                            print("[cian] Вход подтверждён сайтом; начинается сбор.", flush=True)
                            break
                        if time.monotonic() >= deadline:
                            raise CianAccessError("Вход в аккаунт Циана не подтверждён за время ожидания.")
                        page.wait_for_timeout(1500)

                def load(url, selector):
                    _url(url)
                    try:
                        response = page.goto(url, wait_until="domcontentloaded", timeout=45000)
                    except Error as error:
                        if page.is_closed():
                            raise
                        reason = str(error).splitlines()[0]
                        raise SourceError(f"Не удалось загрузить {url}: {reason}") from error
                    status = response.status if response else None
                    debug_path = PROJECT_ROOT / "logs/cian-last-page.html"
                    debug_path.parent.mkdir(parents=True, exist_ok=True)
                    debug_path.write_text(page.content(), encoding="utf-8")
                    if status in (404, 410) or "Страница не найдена" in page.locator("body").inner_text():
                        raise SourceError(f"Страница Циана не найдена (HTTP {status}). Проверьте URL поиска/объявления.")
                    try:
                        page.locator(selector).first.wait_for(timeout=15000)
                        _check_page(page.content())
                    except (TimeoutError, SourceError):
                        debug_path.write_text(page.content(), encoding="utf-8")
                        challenge = "captcha" in page.url.casefold()
                        try:
                            _check_page(page.content())
                        except SourceError:
                            challenge = True
                        if not challenge:
                            raise SourceError("Не распознана разметка Циана. HTML сохранён в logs/cian-last-page.html; "
                                              "это не подтверждает необходимость авторизации.")
                        if local_captcha:
                            from .cian_captcha import try_solve
                            if try_solve(page, selector):
                                html = page.content()
                                _check_page(html)
                                return html, _url(page.url)
                        print("[cian] Пройдите проверку в окне Chromium. Если сайт требует вход, "
                              f"войдите самостоятельно. Ожидание до {wait_seconds} сек.", flush=True)
                        try:
                            page.locator(selector).first.wait_for(timeout=wait_seconds * 1000)
                        except TimeoutError as error:
                            raise CianAccessError(f"Циан: карточка/выдача не загрузилась (HTTP {status}). "
                                              "Сессия сохранена; повторите запуск после ручной проверки.") from error
                    final = _url(page.url)
                    html = page.content()
                    _check_page(html)
                    sample = PROJECT_ROOT / "logs/cian-pages"
                    sample.mkdir(parents=True, exist_ok=True)
                    name = urlsplit(final).path.strip("/").replace("/", "_") or "index"
                    (sample / f"{name[:150]}.html").write_text(html, encoding="utf-8")
                    return html, final

                yield load, page
            finally:
                context.close()
    except Error as error:
        raise SourceError("Ошибка Chromium для Циана. Проверьте установку Chromium и закройте "
                          "другой процесс, использующий config/cian-browser. " +
                          (str(error).splitlines()[0] if str(error) else type(error).__name__)) from error


def collect_public(args, *, defer_screenshot=False):
    directory = getattr(args, "cian_html_dir", None)
    errors = []
    seen = set()
    processed_paths = set()
    if directory:
        paths = sorted((PROJECT_ROOT / directory).glob("*.html"))
        if not paths:
            raise SourceError("В --cian-html-dir нет HTML-файлов.")
        from contextlib import nullcontext
        manager = nullcontext((None, None))
    else:
        manager = open_browser(getattr(args, "cian_wait_seconds", 600), login=getattr(args, "cian_login", False),
                               local_captcha=getattr(args, "cian_local_captcha", False))
    with manager as (load, page):
        for kind in property_kinds(args):
            for operation in operations(args.operation):
                count = 0
                section_seen = set()
                try:
                    if directory:
                        candidates = ((path, None) for path in paths)
                    else:
                        candidates = _live_cards(load, args, operation, kind)
                    for path_or_id, url in candidates:
                        if url and path_or_id in section_seen:
                            continue
                        try:
                            if directory:
                                if path_or_id in processed_paths:
                                    continue
                                soup = BeautifulSoup(path_or_id.read_text(encoding="utf-8-sig"), "html.parser")
                                if soup.select_one('[data-name="SearchEngineResultsPage"], [data-name="SearchEngineResultsPageContainer"]'):
                                    processed_paths.add(path_or_id)
                                    continue
                                canonical = soup.select_one('link[rel="canonical"][href]')
                                if canonical:
                                    parts = urlsplit(_url(canonical["href"])).path.strip("/").split("/")
                                    if len(parts) == 3 and (parts[0] != operation or (kind == "commercial" and parts[1] != "commercial")):
                                        continue
                                html = soup
                            else:
                                section_seen.add(path_or_id)
                                html, url = load(url, DETAIL_READY)
                            record = detail(html, operation, kind=kind, url=url)
                            if directory and record is not None:
                                processed_paths.add(path_or_id)
                                record.update(archive_snapshot=True, checked_at=datetime.fromtimestamp(path_or_id.stat().st_mtime, TOMSK_TIMEZONE))
                        except CianAccessError:
                            raise
                        except (SourceError, OSError, UnicodeError) as error:
                            print(f"[cian/{kind}/{operation}] {error}", flush=True)
                            errors.append(f"{kind}/{operation}: {error}")
                            continue
                        if record is None or record["external_id"] in seen:
                            continue
                        seen.add(record["external_id"])
                        count += 1
                        if page is not None and defer_screenshot:
                            record["_screenshot_page"] = page
                        elif page is not None:
                            try:
                                capture_browser_listing(page, PROJECT_ROOT / (getattr(args, "media_dir", None) or "media"), "cian", record)
                            except MediaError as error:
                                print(f"[cian/{record['external_id']}] {error}", flush=True)
                                errors.append(f"{record['external_id']}: {error}")
                        yield record
                        if args.limit and count >= args.limit:
                            break
                        if not directory:
                            time.sleep(1)
                except CianAccessError:
                    raise
                except SourceError as error:
                    errors.append(f"{kind}/{operation}: {error}")
    if errors:
        raise SourceError(" | ".join(errors))


def _live_cards(load, args, operation, kind):
    prefix = "REMA_CIAN_LAND" if kind == "land" else "REMA_CIAN"
    searches = [None]
    if kind == "land" and not os.getenv(f"{prefix}_{operation.upper()}_URL"):
        searches.append(urljoin(BASE, "kupit-kommercheskiy-uchastok/" if operation == "sale" else "snyat-kommercheskiy-uchastok/"))
    seen = set()
    for search in searches:
        page_seen = set()
        for number in range(1, args.pages + 1):
            target = search_url(kind, operation, number) if search is None else search + (f"?p={number}" if number > 1 else "")
            html, url = load(target, CATALOG_READY)
            links, has_next = catalog(html, url, operation, kind)
            new = [(external_id, href) for external_id, href in links if external_id not in page_seen]
            if links and not new:
                raise SourceError("Циан повторил страницу выдачи; сбор остановлен.")
            for external_id, href in new:
                page_seen.add(external_id)
                if external_id not in seen:
                    seen.add(external_id)
                    yield external_id, href
            if not has_next:
                break
            time.sleep(1)


def audit_records(records, destination):
    from .description_ai import FIELDS

    fields = tuple(dict.fromkeys((*FIELDS, "object_view", "description", "price", "price_basis", "rent_period", "source_price_per_m2",
                                 "source_price_per_m2_rent_period", "area_raw", "area_unit_raw")))
    report = {"complete": False, "error": None,
              "missing_meaning": "Поле не найдено в распознанных данных. Это не доказывает, что оно закрыто авторизацией.",
              "records": [], "fields": {key: {"present": 0, "missing": 0} for key in fields}}
    try:
        for record in records:
            values = {key: record.get(key) for key in fields}
            for key, value in values.items():
                report["fields"][key]["missing" if value is None or value == "" or value == [] else "present"] += 1
            report["records"].append({"id": record["external_id"], "url": record["url"], "values": values,
                                      "auth_required": record.get("cian_auth_required"),
                                      "explicit_facts": record.get("cian_explicit_facts", {}), "notes": record["notes"]})
            yield record
        report["complete"] = True
    except SourceError as error:
        report["error"] = str(error)
        raise
    finally:
        path = PROJECT_ROOT / destination
        path.parent.mkdir(parents=True, exist_ok=True)
        report["record_count"] = len(report["records"])
        report["auth_required_count"] = sum(row.get("auth_required") is True for row in report["records"])
        path.write_text(json.dumps(report, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
        print(f"[cian] Отчёт по полям ({report['record_count']} объявлений): {path}")
