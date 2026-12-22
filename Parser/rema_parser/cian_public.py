"""Публичная выдача Циана и характеристики отдельных карточек.

Не обращается к закрытым API контактов. Локальное решение CAPTCHA включается отдельно.
Неизвестная разметка и страницы проверки не считаются пустой выдачей.
"""
import json
import os
import time
from contextlib import contextmanager
from copy import copy
from datetime import datetime
from functools import partial
from urllib.parse import parse_qsl, urlencode, urljoin, urlsplit

from bs4 import BeautifulSoup
from .browser_retry import TEMPORARY_HTTP, retry_after_seconds, transient_navigation_error
from .collection_progress import collection_sections, write_json_atomic
from .delisting import ListingReview
from .recovery import network_failure
from .media import MediaError, capture_browser_media
from .cian_network import CianNetwork, CianPacing, NetworkPause, check_retry_after, network_guard, save_retry_after
from .cian_auth import access_check, login_state

from .records import (
    PROPERTY_VIEWS, STATUS_FOUND, STATUS_REMOVED, TOMSK_TIMEZONE, SourceError, SourcePaused, _number_and_unit,
    address_fields, area_to_m2, building_measurements, new_listing, normalize_listing, operations, parse_price_block,
    property_kinds, remove_old_prices, sanitize_text, to_float, to_int, listing_pages, unsupported_rent_period,
)
from .settings import PROJECT_ROOT
from .runner import windows_service_session as _windows_service_session

BASE = "https://tomsk.cian.ru/"
CATALOG_CARDS = '[data-name="CardComponent"], [data-name="CommercialOfferCard"]'
CATALOG_EMPTY = '[data-name="EmptyOffers"], [data-name="EmptySearch"], [data-name="EmptyListingBanner"]'
EMPTY_BANNER = '[data-name="Offers"] [data-name="EmptyStateBanner"]'
CATALOG_READY = CATALOG_CARDS + ', ' + CATALOG_EMPTY + ', ' + EMPTY_BANNER
DETAIL_READY = 'h1, [data-name="OfferTitle"]'
STATUS_BLOCKS = 'h1, [data-name="OfferStatus"], [data-name="ArchiveBanner"], [data-name="OfferArchive"]'
REMOVAL_READY = DETAIL_READY + ', ' + STATUS_BLOCKS
OTHER_OFFERS = (
    CATALOG_CARDS + ', [data-name*="recommend" i], [data-testid*="recommend" i], '
    '[data-name*="SimilarOffer" i], [data-testid*="similar-offer" i]'
)
FACT_ROWS = (
    '[data-name="OfferSummaryInfoItem"], [data-name="ObjectFactoidsItem"], '
    '[data-name="GeneralInfoSectionRow"], [data-name="OfferSummaryInfoGroup"], '
    '[data-name="AdditionalFeaturesItem"], [data-name="AdditionalFeatureItem"], '
    '[data-name="OfferFactItem"], tr'
)


class CianAccessError(SourcePaused):
    """Повторять тот же запрос в других разделах до ручной проверки бессмысленно."""


class CianLoginError(CianAccessError):
    """Причина остановки для окна входа и журнала службы."""

    def __init__(self, state):
        self.state = state
        super().__init__({
            "captcha": "Циан запросил CAPTCHA. Пройдите проверку вручную в окне Циана.",
            "checking": "Циан не завершил проверку браузера за отведённое время.",
            "restricted": "Циан сообщил об ограничении доступа. Повторите попытку позже.",
            "guest": "Циан открыл страницу для гостей. Обновите cookies через пункт C главного меню.",
            "partial": "Циан подтвердил аккаунт, но не открыл полную карточку.",
            "redirect": "Вход не завершён. Браузер ещё не вернулся на сайт Циана.",
            "unknown": "Не удалось определить состояние входа по загруженной странице Циана.",
        }[state])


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


def _node_text(node):
    if node is not None:
        return sanitize_text(node.get("content") or node.get_text(" ", strip=True)) or None


def _text(soup, selectors):
    for selector in selectors.split(","):
        if value := _node_text(soup.select_one(selector.strip())):
            return value


def _check_page(html):
    soup = html if isinstance(html, BeautifulSoup) else BeautifulSoup(html, "html.parser")
    if access_check(soup):
        raise CianAccessError("Циан показывает CAPTCHA/проверку браузера. Пройдите её вручную в Chromium.")
    return soup


def _navigate(page, url, *, service=False):
    """До трёх попыток только для временных ошибок; CAPTCHA здесь не повторяем."""
    from playwright.sync_api import Error

    for attempt in range(3):
        delay = 2 * (attempt + 1)
        try:
            pacing = getattr(page, "_rema_pacing", None)
            if isinstance(pacing, CianPacing):
                pacing.wait()
            guard = network_guard(page)
            if guard:
                guard.before_page()
            if isinstance(pacing, CianPacing):
                pacing.start_page()
            response = page.goto(url, wait_until="domcontentloaded", timeout=45000)
        except Error as error:
            if page.is_closed() or not transient_navigation_error(error):
                raise
            if attempt == 2:
                if service:
                    raise NetworkPause("Циан: три неудачных перехода подряд. Сбор отложен.") from error
                raise
            reason = "Временная ошибка сети или таймаут"
        else:
            status = response.status if response else None
            if service and (status in (403, 429) or status in TEMPORARY_HTTP):
                requested = retry_after_seconds(response.headers)
                if status == 429:
                    pause = save_retry_after(PROJECT_ROOT, requested, limited=True)
                    raise CianAccessError(f"Циан ограничил частоту запросов (HTTP 429). Пауза {pause} сек.")
                if requested:
                    save_retry_after(PROJECT_ROOT, requested)
                    raise CianAccessError(f"Циан: HTTP {status}. Сайт запросил паузу на {requested} сек.")
            if status == 403:
                raise CianAccessError("Циан отклонил доступ (HTTP 403). Проверьте доступ в Chromium.")
            if status != 429 and status not in TEMPORARY_HTTP:
                if status is not None and status >= 400:
                    raise SourceError(f"Ошибка загрузки Циана: HTTP {status}.")
                return response
            if attempt == 2:
                if service:
                    raise NetworkPause(f"Циан: HTTP {status} после 3 попыток загрузки. Сбор отложен.")
                error_type = CianAccessError if status == 429 else SourceError
                raise error_type(f"Циан: HTTP {status} после 3 попыток загрузки.")
            if status == 429:
                # Длинный Retry-After не сокращаем: завершаем сбор вместо раннего запроса.
                retry_after = response.headers.get("retry-after", "").strip()
                if retry_after and not (retry_after.isascii() and retry_after.isdecimal() and len(retry_after) <= 9):
                    raise CianAccessError("Циан ограничил запросы (HTTP 429). Повторите сбор позднее.")
                delay = max(10, int(retry_after or 0))
                if delay > 60:
                    raise CianAccessError(f"Циан ограничил запросы (HTTP 429); ожидание {delay} сек. Повторите сбор позднее.")
            reason = f"HTTP {status}"
        print(f"[cian] {reason}. Повтор {attempt + 2}/3 через {delay} сек.", flush=True)
        page.wait_for_timeout(delay * 1000)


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


def _offer_data(soup, external_id):
    """Обёртка с характеристиками приоритетнее плоского JSON с тем же ID."""
    fallback = {}
    for value in _json_values(soup):
        for item in _walk(value):
            offer = item.get("offer")
            if isinstance(offer, dict) and "category" in offer and str(offer.get("id") or offer.get("cianId")) == external_id:
                return item
            if fallback:
                continue
            if not ("category" in item and ("totalArea" in item or "landArea" in item or "land" in item)):
                continue
            item_id = item.get("id") or item.get("cianId")
            if item_id is not None:
                if str(item_id) == external_id:
                    fallback = {"offer": item}
                continue
            href = item.get("fullUrl") or item.get("url")
            if isinstance(href, str):
                try:
                    if urlsplit(_url(href)).path.rstrip("/").rsplit("/", 1)[-1] == external_id:
                        fallback = {"offer": item}
                except SourceError:
                    continue
    return fallback


def _offer(soup, external_id):
    return _offer_data(soup, external_id).get("offer", {})


def _fact_value(value, *, multiple=False):
    if isinstance(value, bool):
        return "Да" if value else "Нет"
    unique = {}
    for raw in str(value).splitlines():
        if line := sanitize_text(raw):
            unique.setdefault(line.casefold(), line)
    return ("; " if multiple else " ").join(unique.values())


def _data_facts(data):
    facts = {}

    def add(items, key):
        if not isinstance(items, list):
            return
        for item in items:
            if not isinstance(item, dict) or not isinstance(item.get(key), str):
                continue
            label = sanitize_text(item[key]).casefold().rstrip(":")
            value = item.get("value")
            if label and isinstance(value, (str, int, float)):
                if text := _fact_value(value, multiple=label == "парковка"):
                    facts[label] = text

    sections = data.get("features")
    if isinstance(sections, list):
        for section in sections:
            if isinstance(section, dict):
                add(section.get("features"), "label")
    for key in ("factoids", "sidebar"):
        add(data.get(key), "title")
    return facts


def _facts(soup):
    facts = {}
    for term in soup.select("dt"):
        value = term.find_next_sibling(("dt", "dd"))
        if value and value.name == "dd":
            label = sanitize_text(term.get_text(" ", strip=True)).casefold().rstrip(":")
            text = _fact_value(value.get_text("\n", strip=True), multiple=label == "парковка")
            if label and text:
                facts[label] = text
    for row in soup.select(FACT_ROWS):
        if row.get("data-name") == "ObjectFactoidsItem":
            children = row.select("span")
        else:
            children = [child for child in row.find_all(recursive=False) if child.get_text(strip=True)]
        if len(children) == 2:
            label = sanitize_text(children[0].get_text(" ", strip=True)).casefold().rstrip(":")
            value = _fact_value(children[1].get_text("\n", strip=True), multiple=label == "парковка")
            if label and value:
                facts[label] = value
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
            stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
            return (stamp.astimezone(TOMSK_TIMEZONE) if stamp.tzinfo else stamp).date()
    except (ValueError, OverflowError, OSError):
        pass
    return None


def _structured(record, offer):
    building = offer.get("building") if isinstance(offer.get("building"), dict) else {}
    terms = offer.get("bargainTerms") if isinstance(offer.get("bargainTerms"), dict) else {}
    materials = {"brick": "Кирпич", "panel": "Панель", "monolith": "Монолит",
                 "block": "Блок", "wood": "Дерево", "monolithBrick": "Монолит-кирпич"}
    record["wall_material"] = (materials.get(sanitize_text(building.get("materialType"))) or
                               materials.get(sanitize_text(building.get("houseMaterialType"))))
    for target, source, key, convert in (
        ("floors_total", building, "floorsCount", to_int),
        ("building_year", building, "buildYear", to_int),
        ("ceiling_height_m", offer, "ceilingHeight", to_float),
        ("ceiling_height_m", building, "ceilingHeight", to_float),
        ("power_kw", offer, "electricityPower", to_int),
        ("has_security", building, "hasSecurity", _bool),
        ("monthly_income", terms, "monthlyIncome", to_float),
    ):
        if source.get(key) is not None and (value := convert(source[key])) is not None:
            record[target] = value
    for key in ("publicationDate", "creationDate", "addedTimestamp"):
        if date := _date(offer.get(key)):
            record["date_published"] = date
            break
    record["cadastral_number"] = sanitize_text(offer.get("cadastralNumber")) or None
    record["object_form"] = "building" if str(offer.get("category", "")).startswith("building") else None
    record["has_separate_entrance"] = {"separate": True, "common": False,
        "separateFromStreet": True, "separateFromYard": True,
        "commonFromStreet": False, "commonFromYard": False}.get(sanitize_text(offer.get("inputType")))
    record["cian_vat_type"] = terms.get("vatType")
    # Подписанная характеристика страницы ниже имеет приоритет над кодом API.
    # Не переводим коды в собственную шкалу состояния отделки.
    record["finish_state"] = next((value.strip() for key in ("conditionType", "repairType")
                                   if isinstance(value := offer.get(key), str) and value.strip()), None)
    land = offer.get("land") if isinstance(offer.get("land"), dict) else {}
    if record.get("object_view") == PROPERTY_VIEWS["land"] and land.get("area") is not None:
        record["area_raw"] = land["area"]
        record["area_unit_raw"] = {"hectare": "га", "sotka": "сотка", "squareMeter": "м²"}.get(
            sanitize_text(land.get("areaUnitType")))
    engineering = []
    for key, label, mapping in (
        ("heatingType", "Отопление", {"autonomous": "автономное", "central": "центральное", "no": "нет"}),
        ("ventilationType", "Вентиляция", {"forced": "принудительная", "natural": "естественная", "no": "нет"}),
        ("conditioningType", "Кондиционирование", {"central": "центральное", "local": "местное", "no": "нет"}),
    ):
        if value := mapping.get(sanitize_text(building.get(key))):
            engineering.append(f"{label}: {value}")
    if engineering:
        record["engineering"] = "; ".join(engineering)
    parking = building.get("parking") if isinstance(building.get("parking"), dict) else {}
    parking_type = {"ground": "наземная", "underground": "подземная", "multilevel": "многоуровневая"}.get(
        sanitize_text(parking.get("type")))
    if parking_type:
        record["logistics"] = f"Парковка: {parking_type}"
    contract = {"sale": "Прямая продажа / Свободная продажа", "direct": "Прямая аренда",
                "sublease": "Субаренда"}.get(sanitize_text(terms.get("contractType")))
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
                 "mikroraion": "microdistrict_or_zone"}.get(sanitize_text(part.get("type")))
        if part.get("type") == "location" and part.get("locationTypeId") in (2, 3, 4):
            field = "region"
        if field:
            record[field] = sanitize_text((part.get("fullName") or part["name"]) if field == "region" else part["name"])
            if field == "settlement" and part.get("type") in ("city", "settlement"):
                record["structured_settlement"] = record[field]


    phones = offer.get("phones") if isinstance(offer.get("phones"), list) else []
    for phone in phones:
        if not isinstance(phone, dict):
            continue
        value = str(phone.get("countryCode") or "") + str(phone.get("number") or "")
        digits = "".join(char for char in value if char.isdecimal() and char.isascii())
        if len(digits) in (10, 11):
            record["seller_phone"] = digits
            break


def description_fields(record, kind):
    """Читаем подписанные характеристики без предположений о назначении объекта."""
    text = record.get("description")
    if not text:
        return {}
    from .description_ai import _description_fragments, _listed_rooms

    facts = {}
    fragments, current = [], []
    for index, char in enumerate(text):
        decimal = (char == "." and index > 0 and index + 1 < len(text) and
                   text[index - 1].isdigit() and text[index + 1].isdigit())
        if char in "\n;!?" or char == "." and not decimal:
            fragments.append("".join(current))
            current = []
        else:
            current.append(char)
    fragments.append("".join(current))
    for fragment in fragments:
        label, separator, value = fragment.partition(":")
        label, value = sanitize_text(label).casefold(), sanitize_text(value)
        if separator and 2 <= len(label) <= 65 and value:
            facts[label] = value
    additions = {}
    _apply_facts(additions, facts, kind)
    # Не смешиваем число и единицу (или период) из разных источников.
    for amount, unit in (("area_raw", "area_unit_raw"), ("source_price_per_m2", "source_price_per_m2_rent_period")):
        if amount in additions:
            value, suffix = additions.pop(amount), additions.pop(unit, None)
            if record.get(amount) is None:
                record[amount], record[unit] = value, suffix
    # Источник со структурированными значениями имеет приоритет.
    for key, value in additions.items():
        if record.get(key) is None and value is not None:
            record[key] = value
    if not record.get("rooms"):
        rooms = [room for room, _ in _listed_rooms(_description_fragments(text))]
        if rooms:
            record["rooms"] = rooms
    return facts


def _merge_facts(existing, additions):
    """Новое подписанное значение заменяет только одноимённый пункт."""
    parts = {}
    for value in [*(existing or "").split(";"), *additions]:
        text = sanitize_text(value)
        if text:
            label, separator, _ = text.partition(":")
            parts[(label if separator else text).casefold()] = text
    return "; ".join(parts.values())


def _apply_facts(record, facts, kind, *, offer=None):
    def get(*labels):
        return next((facts[label] for label in labels if facts.get(label)), None)

    # У офиса «Площадь» относится к предложению, а «Общая площадь» часто
    # приведена ниже в блоке здания. Диапазон нескольких помещений тоже
    # нельзя заменять метражом здания.
    area = get("площадь участка") if kind == "land" else get("площадь")
    if kind != "land" and not area and not get("площади"):
        area = get("общая площадь")
        building = (offer or {}).get("building")
        if area and isinstance(building, dict):
            building_area = to_float(building.get("totalArea"))
            if (building_area is not None and area_to_m2(*_number_and_unit(area)) == building_area
                    and to_float(record.get("area_raw")) != building_area):
                area = None
    if area:
        value, unit = _number_and_unit(area)
        if area_to_m2(value, unit) is not None:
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
    record.update(building_measurements(facts))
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
    if value := get("форма объекта"):
        form = {"здание": "building", "помещение": "premises"}.get(value.casefold())
        if form is not None:
            record["object_form"] = form
    if (value := to_float(get("срок размещения, мес", "срок размещения в месяцах"))) is not None and 0 <= value <= 999.9:
        record["exposure_months"] = value
    if value := get("отделка", "состояние отделки", "состояние", "ремонт"):
        record["finish_state"] = value
    for target, labels in {
        "has_security": ("охрана",), "is_gab": ("готовый арендный бизнес",),
        "land_fenced": ("ограждение",),
    }.items():
        if (value := _bool(get(*labels))) is not None:
            record[target] = value
    if value := get("вход"):
        entrance = {"отдельный": True, "общий": False,
            "отдельный с улицы": True, "отдельный со двора": True,
            "общий с улицы": False, "общий со двора": False}.get(value.casefold())
        if entrance is not None:
            record["has_separate_entrance"] = entrance
    if value := get("месячный арендный поток", "мап"):
        parsed = parse_price_block(value)
        if parsed.get("price_basis") == "total" and parsed.get("rent_period") in (None, "month"):
            record["monthly_income"] = parsed["price"]
    independent_rate = False
    rate_labels = (("цена за метр", 1),)
    if kind == "land":
        rate_labels += (("цена за сотку", 100), ("цена за гектар", 10000))
    for label, factor in rate_labels:
        if not (value := get(label)) or not (rate := parse_price_block(value)):
            continue
        amount = rate["price"] if rate["price_basis"] == "per_sqm" else round(rate["price"] / factor, 2)
        period = rate["rent_period"]
        if period is None and amount == record.get("source_price_per_m2"):
            period = record.get("source_price_per_m2_rent_period")
        record.update(source_price_per_m2=amount, source_price_per_m2_rent_period=period)
        independent_rate = True
    if published := _date(get("дата публикации")):
        record["date_published"] = published
    engineering = [f"{label}: {facts[label]}" for label in
                   ("отопление", "водоснабжение", "канализация", "вентиляция", "кондиционирование", "электричество", "газ") if facts.get(label)]
    if engineering:
        field = "land_communications" if kind == "land" else "engineering"
        record[field] = _merge_facts(record.get(field), engineering)
    logistics = [f"{label}: {facts[label]}" for label in ("парковка", "ворота", "погрузка и разгрузка") if facts.get(label)]
    if logistics:
        record["logistics"] = _merge_facts(record.get("logistics"), logistics)
    return independent_rate


def _detail_soup(html):
    """Архивное дерево может повторно использоваться для другого раздела."""
    soup = _check_page(html)
    if soup is html:
        soup = copy(soup)
    for node in reversed(soup.select(OTHER_OFFERS)):
        node.decompose()
    remove_old_prices(soup.select('[data-name="PriceInfo"], [data-testid="price-amount"]'))
    return soup


def _apply_price(record, soup, data, *, independent_rate=False):
    """Возвращаем текст ценового блока для определения НДС."""
    amount = next((node for node in soup.select('[data-testid="price-amount"]') if _node_text(node)), None)
    container = amount.find_parent(attrs={"data-name": "PriceInfo"}) if amount else None
    info = _node_text(container or soup.select_one('[data-name="PriceInfo"]'))
    if info:
        info = info.partition("Другие валюты")[0].strip()
    offer_price = data.get("offerPrice") if isinstance(data.get("offerPrice"), str) else None
    price = _node_text(amount) or offer_price
    if not price and record.get("price") is None:
        price = _text(soup, '[data-name="PriceInfo"] [itemprop="price"]') or info
    parsed = parse_price_block(price) if price else {}
    visible = parse_price_block(info) if info else {}
    # Внутри price-amount может быть только сумма, а единицы и ставка — рядом.
    # Число из content без валюты сверяем с видимой суммой.
    if container and parsed and info and info.startswith(price):
        if visible or unsupported_rent_period(info[len(price):]):
            parsed = visible
    elif visible and to_float(price) == visible["price"]:
        parsed = visible
    if parsed and parsed["rent_period"] is None:
        # Период может стоять рядом с суммой. Проверяем и число, и базу расчёта.
        fallback = parse_price_block(offer_price) if offer_price and offer_price != price else {}
        for other in (visible, fallback, record):
            if (other.get("rent_period") and other.get("price") == parsed["price"]
                    and other.get("price_basis") == parsed["price_basis"]):
                parsed["rent_period"] = other["rent_period"]
                break
    if independent_rate:
        parsed.pop("source_price_per_m2", None)
        parsed.pop("source_price_per_m2_rent_period", None)
    record.update(parsed)
    return info or price


def detail(html, operation, *, kind="commercial", url=None):
    from .cian import _base_record, _vat_fields

    soup = _detail_soup(html)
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
    offer = data.get("offer", {})
    if offer:
        record = _base_record(offer, operation, kind, url=url)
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
    facts = {**_data_facts(offer), **_facts(soup), **_data_facts(data)}
    container = soup.select_one('[data-name="AddressContainer"], [itemprop="address"]')
    address = None
    if container:
        items = container.select('[data-name="AddressItem"]')
        if items:
            address = ", ".join(item.get_text(" ", strip=True) for item in items)
        else:
            # Не включаем кнопку карты в адрес. Работаем с копией блока.
            address_soup = BeautifulSoup(str(container), "html.parser")
            for control in address_soup.select('[data-name="MapAnchor"], button'):
                control.decompose()
            address = address_soup.get_text(" ", strip=True)
    if address:
        for key, value in address_fields(address).items():
            if value is not None and (key == "address_raw" or record.get(key) is None):
                record[key] = value
    independent_rate = _apply_facts(record, facts, kind, offer=offer)
    agent = data.get("agent") if isinstance(data.get("agent"), dict) else {}
    record["seller_name"] = record.get("seller_name") or sanitize_text(agent.get("companyName") or agent.get("name")) or None
    record["seller_type"] = record.get("seller_type") or {"agency": "Агентство", "developer": "Застройщик",
        "private": "Частное лицо"}.get(sanitize_text(agent.get("accountType")))
    if offer.get("isByCommercialOwner") is True or offer.get("isByHomeowner") is True:
        record["seller_type"] = "Собственник"
    price = _apply_price(record, soup, data, independent_rate=independent_rate)
    from .collection_quality import price_state
    record["_price_state"] = price_state(record, price)
    record["_layout"] = {"canonical": bool(canonical), "offer": bool(offer),
                         "PriceInfo": bool(soup.select_one('[data-name="PriceInfo"],[data-testid="price-amount"]'))}
    for node in soup.select('meta[itemprop="datePublished"], time[itemprop="datePublished"]'):
        if published := _date(node.get("content") or node.get("datetime") or node.get_text(strip=True)):
            record["date_published"] = published
            break
    record["seller_name"] = record.get("seller_name") or _text(soup, '[data-name="AuthorName"]')
    phone = soup.select_one('a[href^="tel:"]')
    if phone:
        digits = "".join(char for char in phone["href"][4:] if char.isdecimal() and char.isascii())
        if len(digits) in (10, 11):
            record["seller_phone"] = digits
    description_fields(record, kind)
    record["cian_explicit_facts"] = facts
    record["cian_auth_required"] = soup.select_one('[data-name="AuthRequiredBlock"]') is not None
    offer_photos = offer.get("photos")
    record["cian_photo_urls"] = list(dict.fromkeys(
        photo["fullUrl"] for photo in (offer_photos if isinstance(offer_photos, list) else [])
        if isinstance(photo, dict) and isinstance(photo.get("fullUrl"), str)
    ))[:10]
    if record["cian_auth_required"]:
        record["notes"].append("Циан просит войти для просмотра всей информации. Собраны доступные данные; полнота требует проверки после входа.")
    from .vat import apply_vat
    apply_vat(record, _vat_fields(offer, facts), price, restricted=record["cian_auth_required"])
    normalize_listing(record, independent_rate=independent_rate)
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


def catalog(html, url, operation, kind, *, recent=None, published=None):
    from .catalog_time import catalog_info
    soup = _check_page(html)
    cards = soup.select(CATALOG_CARDS)
    if not cards:
        if soup.select_one(CATALOG_EMPTY):
            return [], False
        banner = soup.select_one(EMPTY_BANNER)
        if banner and "нет вариантов по вашему запросу" in banner.get_text(" ", strip=True).casefold():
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
            if recent or published is not None:
                stamp, text = catalog_info(card)
                if published is not None and stamp:
                    published[external_id] = stamp
                if recent:
                    photos = [node.get("data-src") or node.get("src") for node in card.select("img")]
                    recent.observe(external_id, kind, href, text, photos)
    if not links:
        raise SourceError("В выдаче Циана не найдены ссылки выбранного раздела.")
    page_number = dict(parse_qsl(urlsplit(url).query)).get("p", "1")
    if not page_number.isascii() or not page_number.isdecimal() or len(page_number) > 9 or int(page_number) < 1:
        raise SourceError("В адресе выдачи Циана некорректный номер страницы.")
    current = int(page_number)
    has_next = bool(soup.select_one('a[rel="next"]'))
    for link in soup.select('[data-name="Pagination"] a[href]'):
        value = dict(parse_qsl(urlsplit(link["href"]).query)).get("p")
        has_next |= value == str(current + 1)
    return list(links.items()), has_next


def _login_page(context, page):
    if not page.is_closed():
        return page
    # Вход может открыть новую вкладку и закрыть исходную.
    for candidate in reversed(context.pages):
        if candidate.is_closed():
            continue
        try:
            _url(candidate.url)
        except SourceError:
            continue
        return candidate
    raise CianAccessError("Окно Chromium или вкладка Циана закрылись во время входа. "
                          "Сбор не начался; сохранённый профиль и cookies не удалены. "
                          "Не закрывайте окно браузера до завершения сбора.")


def _login_captcha_visible(page):
    from playwright.sync_api import Error

    for frame in page.frames:
        try:
            if not frame.is_detached() and frame.locator('.captcha-root .captcha-img img').count():
                return True
        except Error:
            # Между чтением page.frames и count() iframe проверки может исчезнуть.
            # Закрытие самого окна обрабатываем отдельно, а не как сбой iframe.
            if page.is_closed():
                raise
    return False


def _wait_for_login(context, page, wait_seconds, local_captcha, *, headless=False,
                    verify_only=False, stable=False):
    from playwright.sync_api import Error

    if headless:
        # Дать странице время восстановить авторизацию, без ожидания действий человека.
        wait_seconds = min(wait_seconds, 15)
        print(f"[cian] Проверяю сохранённую сессию (до {wait_seconds} сек.).", flush=True)
    elif verify_only:
        print("[cian] Проверяю перенос входа. Пройдите проверку сайта, если она появится. "
              "Повторно вводить пароль или код не нужно.", flush=True)
    else:
        print("[cian] Проверяю вход в аккаунт. Если сессия не принята, войдите вручную "
              f"в Chromium. Ожидание до {wait_seconds} сек.; пароль/SMS вводятся только на сайте.", flush=True)
    deadline = time.monotonic() + wait_seconds
    captcha_attempted = False
    state = "unknown"
    while True:
        page = _login_page(context, page)
        try:
            if local_captcha and not captcha_attempted and _login_captcha_visible(page):
                captcha_attempted = True
                from .cian_captcha import try_solve
                try_solve(page, '[data-name="HeaderLayout"]')
            previous = state
            state = login_state(page.content(), page.url)
            # Шапка меняется во время загрузки. Убедимся, что вход сохранился после отрисовки.
            if state == "authenticated" and (not stable or previous == state):
                try:
                    _url(page.url)
                except SourceError:
                    raise CianLoginError("redirect") from None
                print("[cian] Вход подтверждён сайтом.", flush=True)
                return page
            if state == "restricted":
                raise CianLoginError(state)
            if verify_only and not headless and state == previous == "guest":
                raise CianLoginError(state)
            if state == "captcha" and previous != state and not headless:
                print("[cian] Пройдите проверку сайта в открывшемся окне.", flush=True)
        except Error as error:
            state = "unknown"
            if page.is_closed():
                page = _login_page(context, page)
            elif not any(reason in str(error).lower() for reason in
                         ("execution context was destroyed", "page is navigating", "frame was detached")):
                raise
        if time.monotonic() >= deadline:
            if state == "authenticated":
                state = "unknown"
            if headless or verify_only or state in ("checking", "captcha"):
                raise CianLoginError(state)
            raise CianAccessError("Вход в аккаунт Циана не подтверждён за время ожидания.")
        try:
            page.wait_for_timeout(1500)
        except Error:
            if not page.is_closed():
                raise
            page = _login_page(context, page)


@contextmanager
def open_browser(wait_seconds=600, *, login=False, local_captcha=False, cookies_file=None, headless=False,
                 service=False, collecting=False):
    from .cian_cookies import read_browser_cookies

    pacing = None
    if collecting or service:
        state = check_retry_after(PROJECT_ROOT)
        if service and state:
            pacing = CianPacing(state)
            if pacing.interval:
                print(f"[cian] После HTTP 429 интервал страниц от {pacing.interval} с, "
                      f"до {pacing.batch} карточек за плановый обход.", flush=True)
    guard = CianNetwork.configured(PROJECT_ROOT) if collecting else None
    if guard:
        guard.confirm_connection = service
        guard.check()
        print("[cian] Включена защита игрового сервера. Интервал страниц от 5 с, "
              "Chromium 2 Мбит/с, фото 0,8 Мбит/с.", flush=True)

    cookies = read_browser_cookies(cookies_file)
    try:
        from playwright.sync_api import Error, TimeoutError, sync_playwright
    except ImportError as error:
        raise SourceError(r"Для Циана установите Chromium: scripts\install_media.bat.") from error
    profile = PROJECT_ROOT / "config/cian-browser"
    profile.mkdir(parents=True, exist_ok=True)
    try:
        with sync_playwright() as playwright:
            # В службе оставляем короткое ожидание без ручного входа. Для самого
            # браузера используем тот же режим, в котором проверена сессия Циана.
            background_desktop = headless and service and _windows_service_session()
            if background_desktop:
                print("[cian] Обычный Chromium в фоновом сеансе Windows.", flush=True)
            context = playwright.chromium.launch_persistent_context(
                str(profile), channel="chromium", headless=headless and not background_desktop,
                viewport={"width": 1366, "height": 900}, locale="ru-RU")
            try:
                if cookies:
                    try:
                        context.add_cookies(cookies)
                    except Error:
                        raise CianAccessError("Chromium отклонил cookies Циана; проверьте формат экспорта.") from None
                    print(f"[cian] Импортировано cookies: {len(cookies)}. Вход проверяется на сайте.", flush=True)
                page = context.pages[0] if context.pages else context.new_page()
                if guard:
                    guard.attach(page)
                if pacing:
                    page._rema_pacing = pacing
                if login or cookies:
                    if collecting and service:
                        _navigate(page, BASE, service=True)
                    else:
                        if guard:
                            guard.before_page()
                        page.goto(BASE, wait_until="domcontentloaded", timeout=45000)
                    page = _wait_for_login(context, page, wait_seconds, local_captcha,
                                           headless=headless, stable=service)
                    if pacing:
                        page._rema_pacing = pacing
                    if guard and network_guard(page) is not guard:
                        guard.attach(page)

                partial_streak = 0

                def load(url, selector, *, retry_partial=True):
                    _url(url)
                    try:
                        response = _navigate(page, url, service=service)
                    except Error as error:
                        if page.is_closed():
                            raise
                        reason = str(error).splitlines()[0]
                        if service and network_failure(error):
                            raise NetworkPause(f"Циан: {reason}") from error
                        raise SourceError(f"Не удалось загрузить {url}: {reason}") from error
                    status = response.status if response else None
                    if status in (404, 410) or "Страница не найдена" in page.locator("body").inner_text():
                        raise SourceError(f"Страница Циана не найдена (HTTP {status}). Проверьте URL поиска/объявления.")
                    try:
                        page.locator(selector).first.wait_for(timeout=15000)
                        html = page.content()
                        soup = _check_page(html)
                    except (TimeoutError, SourceError):
                        html = page.content()
                        challenge = "captcha" in page.url.casefold()
                        try:
                            _check_page(html)
                        except SourceError:
                            challenge = True
                        if not challenge:
                            debug_path = PROJECT_ROOT / "logs/cian-last-page.html"
                            debug_path.parent.mkdir(parents=True, exist_ok=True)
                            debug_path.write_text(html, encoding="utf-8")
                            raise SourceError("Не распознана разметка Циана. HTML сохранён в logs/cian-last-page.html; "
                                              "это не подтверждает необходимость авторизации.")
                        if headless:
                            raise CianAccessError("Циан требует ручной проверки. Пройдите её через меню 1 → 3 и повторите сбор.")
                        if local_captcha:
                            from .cian_captcha import try_solve
                            if try_solve(page, selector):
                                html = page.content()
                                return finish_load(url, selector, html, _check_page(html), retry_partial)
                        print("[cian] Пройдите проверку в окне Chromium. Если сайт требует вход, "
                              f"войдите самостоятельно. Ожидание до {wait_seconds} сек.", flush=True)
                        try:
                            page.locator(selector).first.wait_for(timeout=wait_seconds * 1000)
                        except TimeoutError as error:
                            raise CianAccessError(f"Циан: карточка/выдача не загрузилась (HTTP {status}). "
                                              "Сессия сохранена; повторите запуск после ручной проверки.") from error
                        html = page.content()
                        soup = _check_page(html)
                    return finish_load(url, selector, html, soup, retry_partial)

                def finish_load(url, selector, html, soup, retry_partial):
                    nonlocal partial_streak
                    # Проверяем и сохраняем одну и ту же версию страницы.
                    state = login_state(soup, page.url) if login or cookies else None
                    if headless and selector in (DETAIL_READY, REMOVAL_READY) and state == "partial":
                        card_id = urlsplit(url).path.rstrip("/").rsplit("/", 1)[-1]
                        if retry_partial:
                            print(f"[cian] Карточка {card_id} загрузилась не полностью. Проверяю повторно.", flush=True)
                            page.wait_for_timeout(2000)
                            html = page.content()
                            state = login_state(html, page.url)
                            if state == "partial":
                                return load(url, selector, retry_partial=False)
                        if state == "partial":
                            partial_streak += 1
                            if partial_streak >= 3:
                                raise CianAccessError("Три карточки подряд требуют входа. Сбор Циана остановлен.")
                            raise SourceError(f"Карточка {card_id} доступна не полностью. Пропущена без замены архива.")
                    if state and state != "authenticated":
                        print('[cian] Проверяю, сохранился ли вход на сайте.', flush=True)
                        signed_in_page = _wait_for_login(context, page, wait_seconds, local_captcha, headless=headless)
                        if signed_in_page is not page:
                            raise CianAccessError('После входа открылась новая вкладка; сессия сохранена. Повторите запуск сбора.')
                        # Logging in may move the browser to the home page.
                        _navigate(page, url, service=service)
                        page.locator(selector).first.wait_for(timeout=15000)
                        html = page.content()
                        if login_state(html, page.url) != "authenticated":
                            raise CianAccessError('Авторизация не сохранилась при открытии карточки; сбор остановлен.')
                    final = _url(page.url)
                    if selector in (DETAIL_READY, REMOVAL_READY):
                        if urlsplit(final).path.rstrip("/") != urlsplit(url).path.rstrip("/"):
                            raise SourceError("Вместо запрошенной карточки Циан открыл другую страницу.")
                        partial_streak = 0
                        if selector == REMOVAL_READY:
                            # При проверке статуса не заменяем HTML последней активной карточки.
                            return html, final
                    sample = PROJECT_ROOT / "logs/cian-pages"
                    sample.mkdir(parents=True, exist_ok=True)
                    name = urlsplit(final).path.strip("/").replace("/", "_") or "index"
                    (sample / f"{name[:150]}.html").write_text(html, encoding="utf-8")
                    return html, final

                yield load, page
            finally:
                try:
                    context.close()
                except Error:
                    pass  # Закрытый браузер не должен подменять исходную ошибку.
    except Error as error:
        reason = str(error).splitlines()[0] if str(error) else type(error).__name__
        if "has been closed" in reason or "Target closed" in reason:
            raise CianAccessError("Chromium закрыл вкладку, контекст или соединение во время работы с Цианом. "
                                  "Это не ошибка импорта cookies. Проверьте, что окно не закрывается вручную "
                                  "или другим процессом; повторите запуск. " + reason) from error
        raise SourceError("Ошибка Chromium для Циана: " + reason) from error


def _archive_records(args, directory):
    paths = sorted((PROJECT_ROOT / directory).glob("*.html"))
    if not paths:
        raise SourceError("В --cian-html-dir нет HTML-файлов.")
    # Читаем каждый файл один раз. До своего раздела ждут только готовые
    # записи, без HTML и дерева страницы. Порядок разделов совпадает с живым сбором.
    sections = [(kind, op) for kind in property_kinds(args) for op in operations(args.operation)]
    counts = dict.fromkeys(sections, 0)
    deferred = {section: [] for section in sections[1:]}
    errors = []
    seen = set()
    for path in paths:
        if args.limit and all(count >= args.limit for count in counts.values()):
            break
        try:
            soup = BeautifulSoup(path.read_text(encoding="utf-8-sig"), "html.parser")
            if soup.select_one('[data-name="SearchEngineResultsPage"], [data-name="SearchEngineResultsPageContainer"]'):
                continue
            canonical = soup.select_one('link[rel="canonical"][href]')
            if not canonical:
                _check_page(soup)
                raise SourceError("В сохранённой карточке Циана отсутствует canonical-ссылка.")
            parts = urlsplit(_url(canonical["href"])).path.strip("/").split("/")
            if len(parts) != 3:
                raise SourceError("Некорректная canonical-ссылка карточки Циана.")
            operation, category, identifier = parts
            if identifier in seen:
                continue
            for section in sections:
                kind, op = section
                if op != operation or (kind == "commercial" and category != "commercial"):
                    continue
                if args.limit and counts[section] >= args.limit:
                    continue
                record = detail(soup, operation, kind=kind)
                if record is None:
                    continue  # Участки также встречаются в /commercial/.
                record.update(archive_snapshot=True, checked_at=datetime.fromtimestamp(path.stat().st_mtime, TOMSK_TIMEZONE))
                seen.add(identifier)
                counts[section] += 1
                if section in deferred:
                    deferred[section].append(record)
                else:
                    yield record
                break
        except (SourceError, OSError, UnicodeError) as error:
            print(f"[cian/архив] {path.name}: {error}", flush=True)
            errors.append(f"{path.name}: {error}")
    for rows in deferred.values():
        yield from rows
    if errors:
        raise SourceError(" | ".join(errors))


def _check_missing(load, identifier, saved_url, kind, operation):
    if not isinstance(saved_url, str) or not saved_url.startswith("https://"):
        raise SourceError("Нет проверенной ссылки Циана.")
    expected, url = _card_url(saved_url, operation, kind)
    if expected != identifier:
        raise SourceError("ID в сохранённой ссылке Циана не совпадает с объявлением.")
    check_retry_after(PROJECT_ROOT)
    html, final_url = load(url, REMOVAL_READY)
    if _card_url(final_url, operation, kind)[0] != identifier:
        raise SourceError("Вместо запрошенной карточки Циана открылась другая страница.")
    soup = _detail_soup(html)
    if soup.select_one('[data-name="AuthRequiredBlock"], [data-name="LoginButton"]'):
        raise CianAccessError("Для подтверждения снятия нужен вход в Циан.")
    for tag in soup.select('link[rel="canonical"][href], meta[property="og:url"][content]'):
        if _card_url(tag.get("href") or tag.get("content"), operation, kind)[0] != identifier:
            raise SourceError("В HTML Циана указан другой ID объявления.")
    offer = _offer(soup, identifier)
    if offer.get("isActive") is True or offer.get("status") in ("published", "active"):
        return False
    for node in reversed(soup.select('aside, footer, template, noscript, [hidden], [aria-hidden="true"], '
                                     '[itemprop="description"], [data-name*="Description"]')):
        node.decompose()
    for node in reversed(soup.select("[style]")):
        style = "".join(node.get("style").casefold().split())
        if "display:none" in style or "visibility:hidden" in style:
            node.decompose()
    messages = {"объявление снято с публикации", "объявление в архиве", "объявление удалено",
                "объявление снято с размещения", "объявление больше не публикуется"}
    return any(sanitize_text(node.get_text(" ", strip=True)).casefold().rstrip(" .!") in messages
               for node in soup.select(STATUS_BLOCKS))


def collect_public(args, *, db=None, defer_screenshot=False, progress=None):
    directory = getattr(args, "cian_html_dir", None)
    if directory:
        yield from _archive_records(args, directory)
        return
    errors = []
    seen = set()
    review = ListingReview(args, db)
    manager = open_browser(getattr(args, "cian_wait_seconds", 600), login=getattr(args, "cian_login", False),
                           local_captcha=getattr(args, "cian_local_captcha", False),
                           cookies_file=getattr(args, "cian_cookies", None),
                           headless=getattr(args, "headless", False), service=getattr(args, "service", False), collecting=True)
    with manager as (load, page):
        pacing = getattr(page, "_rema_pacing", None)
        batch = pacing.batch if progress and isinstance(pacing, CianPacing) else 0
        attempts = 0
        for kind, operation in collection_sections(args, progress):
            count = 0
            active = review.active(kind, operation)
            catalog_ids = set()
            try:
                cards = (_live_cards(load, args, operation, kind, active=active) if active else
                         _live_cards(load, args, operation, kind))
                for external_id, url, queued in review.ordered(cards, active,
                        lambda link: _card_url(link, operation, kind)):
                    if not queued:
                        catalog_ids.add(external_id)
                    signals = getattr(args,"catalog_signals",None)
                    changed = signals and external_id in signals.changed
                    if external_id in seen or (not changed and progress and progress.should_skip(external_id)):
                        continue
                    if (not changed and external_id not in review.priority and getattr(args, "cian_recent", None)
                            and args.cian_recent.skip(external_id, active)):
                        continue
                    if batch and attempts >= batch:
                        raise NetworkPause(f"Уменьшенная порция после HTTP 429 завершена ({batch} карточек).",
                                           planned=True)
                    attempts += 1
                    try:
                        html, url = load(url, DETAIL_READY)
                        if _card_url(url, operation, kind)[0] != external_id:
                            raise SourceError(f"Вместо карточки {external_id} Циан открыл другое объявление.")
                        try:
                            record = detail(html, operation, kind=kind, url=url)
                        except SourceError as error:
                            if getattr(args,"page_samples",None) and not isinstance(error,(CianAccessError,NetworkPause)):
                                args.page_samples.observe(html,kind,operation,None,error)
                            raise
                        if record and getattr(args,"page_samples",None):
                            args.page_samples.observe(html,kind,operation,record)
                    except (CianAccessError, NetworkPause):
                        raise
                    except (SourceError, OSError, UnicodeError) as error:
                        print(f"[cian/{kind}/{operation}] {error}", flush=True)
                        errors.append(f"{kind}/{operation}: {error}")
                        continue
                    if record is None:
                        continue
                    seen.add(record["external_id"])
                    count += 1
                    if page is not None and defer_screenshot:
                        record["_screenshot_page"] = page
                    elif page is not None:
                        try:
                            capture_browser_media(page, PROJECT_ROOT / (getattr(args, "media_dir", None) or "media"), "cian", record)
                        except MediaError as error:
                            print(f"[cian/{record['external_id']}] {error}", flush=True)
                            errors.append(f"{record['external_id']}: {error}")
                    yield record
                    if args.limit and count >= args.limit:
                        break
                    time.sleep(1)
                review.complete(kind, operation, active, catalog_ids)
            except (CianAccessError, NetworkPause) as error:
                if errors and error.planned:
                    raise NetworkPause(" | ".join([*errors, str(error)])) from error
                raise
            except SourceError as error:
                errors.append(f"{kind}/{operation}: {error}")
        if not errors:
            yield from review.check_missing(PROJECT_ROOT, "cian", "Циан", partial(_check_missing, load))
    if errors:
        raise SourceError(" | ".join(errors))


def _search_cards(load, pages, operation, kind, search, *, active=None, recent=None, signals=None):
    page_seen = set()
    for number in listing_pages(pages):
        target = search_url(kind, operation, number) if search is None else search + (f"?p={number}" if number > 1 else "")
        html, url = load(target, CATALOG_READY)
        published = {}
        links, has_next = catalog(html, url, operation, kind, recent=recent or signals, published=published)
        if recent and signals:
            for identifier,_ in links:
                signals.note(identifier,recent.current.get(identifier))
        new = [(external_id, href) for external_id, href in links if external_id not in page_seen]
        if links and not new:
            raise SourceError("Циан повторил страницу выдачи; сбор остановлен.")
        if active or signals or published:
            from .collection_plan import page_order
            new = page_order(new, active or (), signals, published)
        for external_id, href in new:
            page_seen.add(external_id)
            yield external_id, href
        if not has_next or number == pages:
            break
        time.sleep(1)


def _live_cards(load, args, operation, kind, *, active=None):
    prefix = "REMA_CIAN_LAND" if kind == "land" else "REMA_CIAN"
    searches = [None]
    if kind == "land" and not os.getenv(f"{prefix}_{operation.upper()}_URL"):
        searches.append(urljoin(BASE, "kupit-kommercheskiy-uchastok/" if operation == "sale" else "snyat-kommercheskiy-uchastok/"))
    seen = set()
    errors = []
    for search in searches:
        try:
            for external_id, href in _search_cards(load, args.pages, operation, kind, search, active=active,
                                                   recent=getattr(args, "cian_recent", None),
                                                   signals=getattr(args,"catalog_signals",None)):
                if external_id not in seen:
                    seen.add(external_id)
                    yield external_id, href
        except (CianAccessError, NetworkPause):
            raise
        except SourceError as error:
            # Разделы земли независимы. Ошибку первой выдачи учитываем
            # в отчёте даже при успешной загрузке второй.
            if len(searches) == 1:
                raise
            label = "Коммерческие участки" if search else "Земельные участки"
            errors.append(f"{label}: {error}")
    if errors:
        raise SourceError(" | ".join(errors))


def audit_records(records, destination, *, progress=None, recent=None):
    from .description_ai import FIELDS

    fields = tuple(dict.fromkeys((*FIELDS, "object_view", "description", "price", "price_basis", "rent_period", "source_price_per_m2",
                                 "source_price_per_m2_rent_period", "area_raw", "area_unit_raw")))
    report = {"complete": False, "error": None,
              "missing_meaning": "Поле не найдено в распознанных данных. Это не доказывает, что оно закрыто авторизацией.",
              "records": [], "fields": {key: {"present": 0, "missing": 0} for key in fields}}
    paused = False
    try:
        for record in records:
            if record.get("check_status") == STATUS_REMOVED:
                # Снятые объявления не участвуют в проверке заполненности.
                yield record
                continue
            values = {key: record.get(key) for key in fields}
            for key, value in values.items():
                report["fields"][key]["missing" if value is None or value == "" or value == [] else "present"] += 1
            report["records"].append({"id": record["external_id"], "url": record["url"], "values": values,
                                      "auth_required": record.get("cian_auth_required"),
                                      "explicit_facts": record.get("cian_explicit_facts", {}),
                                      "vat_diagnostic": record.get("vat_diagnostic"), "notes": record["notes"]})
            yield record
        report["complete"] = True
    except SourceError as error:
        report["error"] = str(error)
        paused = isinstance(error, SourcePaused)
        raise
    except (GeneratorExit, KeyboardInterrupt):
        paused = True
        raise
    finally:
        path = PROJECT_ROOT / destination
        report["record_count"] = len(report["records"])
        if progress is not None:
            report["previously_saved_count"] = len(progress.skipped)
        if recent:
            report["recently_checked_count"] = len(recent.deferred)
        report["auth_required_count"] = sum(row.get("auth_required") is True for row in report["records"])
        if recent and recent.deferred and not report["records"] and path.is_file():
            print(f"[cian] Карточки проверены недавно. Сохранён предыдущий отчёт по полям: {path}")
        elif progress is not None and paused and not report["records"] and path.is_file():
            print(f"[cian] До паузы карточек не получено. Сохранён предыдущий отчёт по полям: {path}")
        else:
            try:
                write_json_atomic(path, report, indent=2)
            except OSError as error:
                if not paused:
                    raise
                # Не подменяем причину паузы и даём службе сохранить последнюю партию.
                print(f"[cian] Не удалось сохранить отчёт по полям: {error}", flush=True)
            else:
                print(f"[cian] Отчёт по полям ({report['record_count']} объявлений): {path}")
