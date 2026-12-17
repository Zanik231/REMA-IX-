"""Сбор ru09: только отдельные HTML-поля, без регулярных выражений."""
import concurrent.futures
import threading
import time
from collections import deque, namedtuple
from datetime import date, datetime, timedelta, timezone
from itertools import islice
from pathlib import Path

from urllib.parse import parse_qs, urlsplit

from bs4 import BeautifulSoup
from .settings import PROJECT_ROOT
from .performance import measured, measurements
from .vat import apply_vat, log_missing_vat
from .records import (
    RU09_SOURCE as SOURCE_NAME, TOMSK_TIMEZONE, HTTP_TIMEOUT, USER_AGENT,
    STATUS_FOUND, STATUS_UNAVAILABLE, STATUS_FAILED, STATUS_SKIPPED,
    STATUS_MAYBE_REMOVED, STATUS_REMOVED, SourceError,
    TOMSK_CITY_DISTRICTS, _number_and_unit, area_to_m2, area_unit_code,
    sanitize_text, to_float, to_int, now_dt, parse_price, parse_price_block, split_address,
    settlement_from_address, operations, new_listing, normalize_listing, listing_pages,
    PROPERTY_VIEWS, VIEW_COMMERCIAL, VIEW_LAND, property_kinds,
)

try:
    from lxml import etree
except ImportError:
    etree = None


def _has_class(name):
    # Не нормализуем class каждого элемента страницы при поиске редких классов.
    return (f"contains(@class,'{name}') and "
            f"contains(concat(' ',normalize-space(@class),' '),' {name} ')")


_PRICE_NODE = f"div[{_has_class('realty_detail_price')}]"
_DETAIL_NODES = etree.XPath(
    "//link[@rel='canonical' and @href] | //meta[@property='og:url' and @content] | "
    f"//tr[{_has_class('realty_detail_attr')}] | //td[{_has_class('navigation')}] | "
    f"(//td[{_has_class('tableh1')}])[1] | //{_PRICE_NODE} | "
    f"//{_PRICE_NODE}/ancestor::td[1][parent::tr]/parent::tr | "
    f"//td[{_has_class('realty_detail_date')}]/parent::tr | "
    f"//table[{_has_class('realty_detail_additional_block')}]["
    ".//strong[normalize-space(.)='Описание' or normalize-space(.)='Условия'] "
    "or (not(.//strong) and count(.//tr)=1)]"
) if etree is not None else None
_LISTING_LINKS = etree.XPath(f"//table[{_has_class('realty')}]//a[@href]") if etree is not None else None
_LISTING_STATS = etree.XPath(f"//*[{_has_class('realty_stat')}]") if etree is not None else None
_LISTING_HEADING = etree.XPath(f"string(ancestor::td[{_has_class('tableh1')}][1])") if etree is not None else None

# ─── Источник ───
DEFAULT_REGION = "Томская область"         # сайт ru09 собирает объявления Томской области
RU09_HOST = "https://www.tomsk.ru09.ru"
RU09_LIST_URLS = {
    "sale": f"{RU09_HOST}/realty/?otype=3&type=1&perpage=50",
    "rent": f"{RU09_HOST}/realty/?otype=3&type=2&perpage=50",
}
RU09_LIST_URL = RU09_LIST_URLS["sale"]  # совместимость для внешних скриптов
RU09_LAND_URLS = {
    "sale": f"{RU09_HOST}/realty/?otype=5&type=1&perpage=50",
    "rent": f"{RU09_HOST}/realty/?otype=5&type=2&perpage=50",
}
RU09_VIEWS = {"3": VIEW_COMMERCIAL, "5": VIEW_LAND}
RU09_DETAIL_URL = RU09_HOST + "/realty?subaction=detail&id={id}"

PAGES_RU09 = 20            # в разделе ~410 объявлений → ~9 страниц по 50

RETRY_ATTEMPTS = 3
RETRY_BACKOFF = 2.0
SLEEP_BETWEEN_PAGES = 1.0  # пауза между страницами выдачи
DETAIL_THREADS = 3
DETAIL_SLEEP = 0.4         # пауза после каждой детальной страницы (на поток)


MONTHS_MAP = {
    "января": 1, "февраля": 2, "марта": 3, "апреля": 4,
    "мая": 5, "июня": 6, "июля": 7, "августа": 8,
    "сентября": 9, "октября": 10, "ноября": 11, "декабря": 12,
}

# Только точные значения отдельных полей, без поиска слов в описании.
WALL_MATERIALS = {
    "кирпич": "Кирпич", "панель": "Железобетонные панели",
    "монолит": "Монолит", "монолит-кирпич": "Монолит-кирпич",
    "дерево": "Дерево", "брус": "Брус",
}
@measured("html_tree")
def make_soup(html, subset=None):
    if etree is not None and subset == "detail":
        try:
            tree = etree.HTML(html, parser=etree.HTMLParser(no_network=True, collect_ids=False))
            nodes = _DETAIL_NODES(tree) if tree is not None else []
            # Не дублируем вложенные выбранные узлы.
            selected = set(nodes)
            fragments = (etree.tostring(node, encoding="unicode", method="html", with_tail=False)
                         for node in nodes if not any(parent in selected for parent in node.iterancestors()))
            body = "".join(fragments)
            html = f"<html><body><table>{body}</table></body></html>"
        except (etree.ParserError, ValueError, TypeError):
            pass  # При неподдерживаемой разметке остаётся прежний полный разбор.
    try:
        return BeautifulSoup(html, "lxml")
    except Exception:
        return BeautifulSoup(html, "html.parser")


def parse_ru_date(text, reference_date=None):
    value = sanitize_text(text).lower()
    if not value:
        return None
    for prefix in ("добавлено", "опубликовано"):
        if value == prefix or value.startswith((prefix + " ", prefix + ":")):
            value = value[len(prefix):].lstrip(" :")
            break
    parts = value.rstrip(".").split()
    # Время допустимо только как отдельный корректный суффикс даты.
    if parts and ":" in parts[-1]:
        clock = parts[-1].split(":")
        if (len(clock) not in (2, 3) or not all(len(c) <= 2 and c.isascii() and c.isdigit() for c in clock)
                or not 0 <= int(clock[0]) < 24 or not 0 <= int(clock[1]) < 60
                or (len(clock) == 3 and not 0 <= int(clock[2]) < 60)):
            return None
        parts.pop()
        if parts and parts[-1] == "в":
            parts.pop()
    today = reference_date if reference_date is not None else now_dt().astimezone(TOMSK_TIMEZONE).date()
    if parts == ["сегодня"]:
        return today
    if parts == ["вчера"]:
        return today - timedelta(days=1)
    if parts == ["позавчера"]:
        return today - timedelta(days=2)
    if len(parts) == 1:
        for fmt in ("%d.%m.%Y", "%Y-%m-%d"):
            try:
                return datetime.strptime(parts[0], fmt).date()
            except ValueError:
                pass
    if len(parts) == 3 and parts[1] in MONTHS_MAP:
        try:
            return date(int(parts[2]), MONTHS_MAP[parts[1]], int(parts[0]))
        except (ValueError, OverflowError):
            pass
    return None


Fetch = namedtuple("Fetch", "kind code text error")   # kind: ok | gone | failed
_tls = threading.local()


def _session():
    import requests

    s = getattr(_tls, "session", None)
    if s is None:
        s = requests.Session()
        s.headers.update({
            "User-Agent": USER_AGENT,
            "Accept-Language": "ru-RU,ru;q=0.9",
        })
        _tls.session = s
    return s


def http_get(url):
    """
    ok     — страница получена (200);
    gone   — HTTP 404/410 подтверждает снятие только при отсутствии ID в полной выдаче;
    failed — сеть/таймаут/403/5xx: сбой загрузки, о снятии ничего не говорит.
    """
    import requests

    last_err, code = None, None
    for attempt in range(1, RETRY_ATTEMPTS + 1):
        try:
            with measurements.time("http_request"):
                r = _session().get(url, timeout=HTTP_TIMEOUT)
        except requests.RequestException as e:
            last_err = f"{type(e).__name__}: {e}"
            if attempt < RETRY_ATTEMPTS:
                with measurements.time("retry_pause"):
                    time.sleep(RETRY_BACKOFF * attempt)
            continue
        code = r.status_code
        if code in (200, 404, 410) and r.history:
            requested_id = _detail_id(url)
            if requested_id and _detail_id(r.url) != requested_id:
                # Чужая карточка или страница ошибки не подтверждают снятие.
                return Fetch("failed", code, None, "После перенаправления изменился адрес карточки ru09.")
            if not requested_id and not _same_listing_page(url, r.url):
                return Fetch("failed", code, None, "После перенаправления изменился раздел или страница выдачи ru09.")
        if code == 200:
            if not r.encoding or r.encoding.lower() == "iso-8859-1":
                r.encoding = "windows-1251"
            return Fetch("ok", code, r.text, None)
        if code in (404, 410):
            return Fetch("gone", code, None, f"HTTP {code}")
        last_err = f"HTTP {code}"
        if code == 429 or code >= 500:
            if attempt < RETRY_ATTEMPTS:
                with measurements.time("retry_pause"):
                    time.sleep(RETRY_BACKOFF * attempt * (3 if code == 429 else 1))
            continue
        break                               # 403 и прочее — не повторяем
    return Fetch("failed", code, None, last_err)


def _query(href):
    try:
        url = urlsplit(href or "")
    except ValueError:
        return {}
    if url.scheme not in ("", "http", "https") or url.hostname not in (None, "www.tomsk.ru09.ru", "tomsk.ru09.ru"):
        return {}
    if url.path.rstrip("/") != "/realty":
        return {}
    return parse_qs(url.query, keep_blank_values=True)


def _detail_id(href):
    query = _query(href)
    ids = query.get("id", [])
    if query.get("subaction") == ["detail"] and len(ids) == 1 and valid_id(ids[0]):
        return ids[0]
    return None


def _same_listing_page(requested, redirected):
    source, target = _query(requested), _query(redirected)
    if "otype" not in source or "type" not in source:
        return True
    # Дополнительный фильтр (например, агентство) тоже сужает список ID.
    source.setdefault("page", ["1"])
    target.setdefault("page", ["1"])
    return source == target


def valid_id(value):
    return isinstance(value, str) and value.isascii() and value.isdecimal() and len(value) <= 100


@measured("listing_parse")
def parse_listing_page(html):
    """Выдача служит только источником ID; текст карточек не разбирается."""
    if etree is not None:
        try:
            tree = etree.HTML(html, parser=etree.HTMLParser(no_network=True, collect_ids=False))
            if tree is not None:
                return _listing_values(
                    (node.get("href") for node in _LISTING_LINKS(tree)),
                    ((" ".join(stat.itertext()), _LISTING_HEADING(stat))
                     for stat in _LISTING_STATS(tree)))
        except (etree.ParserError, ValueError, TypeError):
            pass
    soup = make_soup(html)
    return _listing_values(
        (anchor["href"] for table in soup.find_all("table", class_="realty")
         for anchor in table.find_all("a", href=True)),
        ((stat.get_text(" "), heading.get_text(" ") if (heading := stat.find_parent("td", class_="tableh1")) else "")
         for stat in soup.find_all(class_="realty_stat")))


def _listing_values(links, labels):
    cards = {}
    # Заголовок, фото и кнопки в строке ведут на один и тот же URL.
    for href in dict.fromkeys(links):
        ext_id = _detail_id(href)
        if ext_id:
            cards.setdefault(ext_id, {})
    totals = set()
    for text, heading in labels:
        label = sanitize_text(text).strip("() ")
        # У блока «Похожие варианты (0)» в карточке тот же класс realty_stat.
        if label == "0" and sanitize_text(heading).startswith(("Продаю", "Сдаю")):
            totals.add(0)
        prefix, separator, count = label.partition(" ")
        if prefix == "Найдено" and separator:
            digits = count.replace(" ", "")
            totals.add(to_int(digits) if digits.isascii() and digits.isdecimal() else None)
    return cards, totals.pop() if len(totals) == 1 else None


def _table_fields(soup, reference_date=None):
    fields, single = {}, []
    for row in soup.find_all("tr"):
        attribute = "realty_detail_attr" in row.get("class", ())
        cells = row.find_all(["td", "th"], recursive=False, limit=3)
        if attribute and len(cells) == 1:
            single.append(cells[0])
        if len(cells) != 2:
            continue
        label, cell = cells
        if not attribute and "realty_detail_date" not in cell.get("class", ()):
            continue
        key = sanitize_text(label.get_text(" ")).rstrip(":").strip().lower()
        if key == "добавлено":
            key = "опубликовано"
        if key in ("опубликовано", "истекает"):
            # Абсолютная дата из подсказки точнее относительного «сегодня».
            exact = (parse_ru_date(cell.get("tooltip"), reference_date)
                     or parse_ru_date(cell.get("title"), reference_date))
            if exact:
                fields[key] = exact
            elif not fields.get(key):
                fields[key] = parse_ru_date(cell.get_text(" "), reference_date)
        elif attribute or key == "статус":
            # Не склеиваем «Без <b>НДС</b>», но сохраняем «м<sup>2</sup>» как м2.
            separator = " " if key in ("статус", "ндс", "налог", "налогообложение") else ""
            value = sanitize_text(cell.get_text(separator))
            if value:
                fields.setdefault(key, value)
    return fields, single


def _floor(value):
    names = {"цоколь": 0, "цоколь с окнами": 0, "цоколь без окон": 0, "цокольный": 0,
             "подвал": -1, "подвальный": -1}
    text = sanitize_text(value).lower()
    return names[text] if text in names else to_int(text)


def _additional_fields(soup):
    """Именованный блок описания и отдельный сформированный сайтом список признаков."""
    result = {}
    engineering = []
    known_engineering = {'телефон', 'интернет', 'отопление', 'электричество',
                         'электроснабжение', 'водоснабжение', 'водопровод', 'канализация',
                         'газ', 'газоснабжение', 'вентиляция'}
    for table in soup.find_all('table', class_='realty_detail_additional_block'):
        container = table.find('tbody', recursive=False) or table
        rows = container.find_all('tr', recursive=False)
        if not rows:
            continue
        heading = rows[0].find('strong')
        if heading and sanitize_text(heading.get_text()) == 'Описание':
            chunks = [row.get_text('\n', strip=True) for row in rows[1:] if row.get_text(strip=True)]
            if chunks:
                result.setdefault('description', '\n'.join(chunks))
        elif not table.find('strong') and len(table.find_all('tr')) == 1:
            text = sanitize_text(table.get_text(' ', strip=True)).lower()
            if not text.startswith('есть '):
                continue
            tokens = [token.strip() for token in text[5:].rstrip('.').split(',')]
            if 'охрана' in tokens:
                result['has_security'] = True
            for token in tokens:
                if token in known_engineering and token not in engineering:
                    engineering.append(token)
    if engineering:
        result['engineering'] = ', '.join(engineering)
    return result


@measured("detail_parse")
def parse_detail_html(html, *, object_view=None, reference_date=None, operation_kind=None, expected_id=None):
    soup = make_soup(html, subset="detail")
    if expected_id is not None:
        # Сервер может отдать чужую карточку с HTTP 200 и без перенаправления.
        # Проверяем обе ссылки до чтения статуса, в том числе при импорте архива.
        for tag in soup.find_all(("link", "meta")):
            if tag.name == "link" and "canonical" in tag.get("rel", ()):
                url = tag.get("href")
            elif tag.name == "meta" and tag.get("property") == "og:url":
                url = tag.get("content")
            else:
                continue
            if url and _detail_id(url) != str(expected_id):
                raise SourceError("В HTML ru09 указан другой ID объявления или неверный адрес карточки.")
    fields, single = _table_fields(soup, reference_date)
    result = {"page_state": "invalid"}
    # Только навигация объявления, не меню/реклама/описание.
    nav = soup.find("td", class_="navigation")
    if nav:
        for link in nav.find_all("a", href=True):
            query = _query(link["href"])
            if query.get("type") in (["1"], ["2"]):
                result["operation_kind"] = "sale" if query["type"] == ["1"] else "rent"
            if query.get("otype"):
                object_view = RU09_VIEWS.get(query["otype"][0])
                if object_view is None:
                    result["page_state"] = "not_target"
                    return result
    status = fields.get("статус", "").lower()
    if status in ("снято", "снято с публикации", "снято с продажи", "истекло", "срок публикации истек", "удалено"):
        result["page_state"] = "removed"
        return result
    # Неизвестный статус/страница-заглушка не подтверждают наличие или снятие.
    if status and status != "опубликовано":
        return result
    object_type = fields.get("тип объекта")
    land_type = fields.get("тип участка")
    if ((land_type or fields.get("площадь участка")) and not object_type
            or sanitize_text(object_type).lower() in ("земля", "земельный участок", "участок")):
        object_view = VIEW_LAND
    if not object_type and object_view != VIEW_LAND:
        return result
    area_text = fields.get("площадь участка") if object_view == VIEW_LAND else None
    area, unit = _number_and_unit(area_text or fields.get("общая площадь"))
    if object_view == VIEW_LAND and area_to_m2(area, unit) is None:
        return result
    result["page_state"] = "ok"
    # Без навигации вид сделки известен из выдачи уже при проверке НДС.
    if operation_kind in ("sale", "rent"):
        result.setdefault("operation_kind", operation_kind)
    result["object_view"] = object_view or VIEW_COMMERCIAL
    result["object_type_raw"] = (land_type or object_type) if object_view == VIEW_LAND else object_type
    if sanitize_text(object_type).lower() == 'здание':
        result['object_form'] = 'building'
    result.update(_additional_fields(soup))
    title_cell = soup.find("td", class_="tableh1")
    title = title_cell.find("h3") if title_cell else None
    if title:
        result["title"] = sanitize_text(title.get_text(" ", strip=True))
    for source, target in (("отделка", "finish_state"), ("материал", "wall_material_raw"),
                           ("кадастровый номер", "cadastral_number"),
                           ("область", "region"), ("муниципальный район", "district_or_okrug"),
                           ("населённый пункт", "settlement"), ("улица", "street"),
                           ("номер дома", "house_number")):
        if fields.get(source):
            result[target] = fields[source]
    if area_unit_code(unit):
        result.update(area_raw=area, area_unit_raw=unit)
    if fields.get("этаж/этажность"):
        floor, separator, floors = fields["этаж/этажность"].partition("/")
        if separator:
            result.update(floor=_floor(floor), floors_total=to_int(floors))
    if "этаж" in fields:
        result["floor"] = _floor(fields["этаж"])
    if "этажность" in fields:
        result["floors_total"] = to_int(fields["этажность"])
    for source, target in (("опубликовано", "date_published"), ("истекает", "date_expires")):
        if source in fields:
            result[target] = fields[source]
    for cell in single:
        link = cell.find("a", class_="table_map_link")
        if link:
            result["address_raw"] = sanitize_text(link.get_text(" ", strip=True))
            street, house = split_address(result["address_raw"])
            if street:
                result.setdefault("street", street)
            if house:
                result.setdefault("house_number", house)
        else:
            text = sanitize_text(cell.get_text(" ", strip=True))
            if text.endswith(" область"):
                result.setdefault("region", text)
            elif text.endswith(" район") or text in ("Северск", "Область"):
                result["district_raw"] = text
            elif text:
                # Адрес без ссылки на карту: «Томская область, с. Кривошеино, ул. ...».
                result.setdefault("address_raw", text)
                street, house = split_address(text)
                if street:
                    result.setdefault("street", street)
                if house:
                    result.setdefault("house_number", house)
    terms = {}
    prices = soup.find_all("div", class_="realty_detail_price")
    for price in prices:
        text = price.get_text("", strip=True)
        candidate = parse_price_block(text)
        if candidate.get("price_basis") == "total" and "source_price_per_m2" not in candidate:
            trailing = "".join(
                sibling.get_text() if hasattr(sibling, "get_text") else str(sibling)
                for sibling in price.next_siblings
            ).lstrip()
            if trailing.startswith("("):
                candidate = parse_price_block(f"{text} {trailing}")
            cell = price.find_parent("td")
            adjacent = cell.find_next_sibling("td") if cell and cell.parent.name == "tr" else None
            if adjacent and "source_price_per_m2" not in candidate:
                rate_text = adjacent.get_text().lstrip()
                if rate_text.startswith("("):
                    candidate = parse_price_block(f"{text} {rate_text}")
        if not terms:
            terms = candidate
        if (candidate.get("price_basis") == terms.get("price_basis") == "total"
                and candidate["price"] == terms["price"]
                and "source_price_per_m2" in candidate):
            if terms.get("rent_period") is None:
                terms["rent_period"] = candidate["rent_period"]
            terms.update(source_price_per_m2=candidate["source_price_per_m2"],
                         source_price_per_m2_rent_period=candidate["source_price_per_m2_rent_period"])
            break
    result.update(terms)
    apply_vat(result, ((key, fields[key]) for key in ("ндс", "налог", "налогообложение") if key in fields),
              " ".join(node.get_text(" ", strip=True) for node in prices))
    return result


def new_record(ext_id, operation_kind=None):
    return new_listing(SOURCE_NAME, ext_id, RU09_DETAIL_URL.format(id=ext_id),
                       operation_kind, checked_at=now_dt())


def confirms_monthly_rent(description, amount, area_m2=None):
    """Проверяем период уже известной общей суммы по явно подписанной строке."""
    if not description or not amount:
        return False
    labels = ("стоимость аренды", "цена аренды", "оплата за аренду", "арендная плата",
              "общая стоимость офисного блока", "стоимость", "цена")
    if area_m2:
        labels += (f"аренда всех {area_m2:g} м²",)
    text = description.casefold().replace("•", "\n")
    if any(token in text for token in ("в год", "/год", "за год", "в сутки", "/сут", "посуточно")):
        return False
    for line in text.splitlines():
        line = " ".join(line.split())
        for label in labels:
            pos = line.find(label)
            if pos < 0:
                continue
            prefix = line[:pos].strip(" ·-–—")
            if prefix and not prefix.endswith((".", "!", "?")):
                continue
            start = pos + len(label)
            if line[start:start + 1] not in " :–—-":
                continue
            value = line[start:].lstrip(" :–—-")
            for period in ("в месяц", "/месяц", "/мес.", "/мес"):
                money, marker, tail = value.partition(period)
                if not marker or len(money) > 40 or (tail and tail[0] not in " .,+(!;"):
                    continue
                if tail.lstrip(" .(").startswith(("/", "за ", "с м", "на м", "м²", "м2", "кв")):
                    continue
                money = money.strip()
                price = parse_price(money + "." if money.endswith("т.р") else money)
                if price.get("price_basis") == "total" and price["price"] == amount:
                    return True
    return False


def finalize(rec):
    """Нормализация полей карточки."""
    material = sanitize_text(rec.get("wall_material_raw"))
    rec["wall_material"] = WALL_MATERIALS.get(material.lower(), material or None)
    rec["region"] = sanitize_text(rec.get("region")) or DEFAULT_REGION
    district = sanitize_text(rec.get("district_or_okrug"))
    district_raw = sanitize_text(rec.get("district_raw"))
    if not district and district_raw.endswith(" район"):
        rec["district_or_okrug"] = district_raw
    settlement = sanitize_text(rec.get("settlement"))
    if not settlement:
        settlement = settlement_from_address(rec.get("address_raw"))
    if not settlement and sanitize_text(rec.get("district_or_okrug")).lower() in TOMSK_CITY_DISTRICTS:
        settlement = "г. Томск"
    if settlement:
        rec["settlement"] = settlement
    normalize_listing(rec)
    if (rec.get("operation_kind") == "rent" and rec.get("price_basis") == "total"
            and not rec.get("rent_period") and not rec.get("source_price_per_m2_rent_period")
            and confirms_monthly_rent(rec.get("description"), rec.get("price"), rec.get("area_m2"))):
        rec["rent_period"] = "month"
    return rec


def process_one(ext_id, card_text, fetch_details=True, operation_kind=None, *, object_view=None):
    """Текст выдачи игнорируется: данные берутся только из полей страницы."""
    rec = new_record(ext_id, operation_kind)
    if object_view:
        rec["object_view"] = object_view
    if not fetch_details:
        rec["check_status"] = STATUS_FAILED
        rec["notes"].append("для чтения отдельных полей требуется детальная страница")
        return rec
    response = http_get(rec["url"])
    with measurements.time("detail_pause"):
        time.sleep(DETAIL_SLEEP)
    if response.kind != "ok":
        rec["check_status"] = STATUS_UNAVAILABLE if response.kind == "gone" else STATUS_FAILED
        rec["notes"].append(response.error)
        return rec
    return _read_card(rec, response.text, object_view=object_view)


def _read_card(rec, html, *, object_view=None):
    try:
        detail = parse_detail_html(html, object_view=object_view, operation_kind=rec.get("operation_kind"),
                                   expected_id=rec["external_id"],
                                   reference_date=rec["checked_at"].astimezone(TOMSK_TIMEZONE).date())
    except Exception as error:
        rec["check_status"] = STATUS_FAILED
        rec["notes"].append(f"ошибка разбора детальной страницы: {error}")
        return rec
    state = detail.pop("page_state")
    if state != "ok":
        rec["check_status"] = {"removed": STATUS_REMOVED, "not_target": STATUS_SKIPPED}.get(state, STATUS_FAILED)
        return rec
    rec["notes"].extend(detail.pop("notes", []))
    rec.update({key: value for key, value in detail.items() if value is not None})
    log_missing_vat(rec)
    if rec.get("operation_kind") not in ("sale", "rent"):
        rec["check_status"] = STATUS_FAILED
        rec["notes"].append("вид сделки не указан в навигации или разделе выдачи")
        return rec
    rec["check_status"] = STATUS_FOUND
    return finalize(rec)


def crawl_listing(max_pages, limit=None, operation_kind="sale", *, start_page=1, object_view=VIEW_COMMERCIAL,
                  errors=None):
    cards, total = {}, None
    complete = False
    stable_total = True
    urls = RU09_LAND_URLS if object_view == VIEW_LAND else RU09_LIST_URLS
    for page in listing_pages(max_pages, start_page):
        url = urls[operation_kind] + (f"&page={page}" if page > 1 else "")
        response = http_get(url)
        if response.kind != "ok":
            if errors is not None:
                errors.append(f"{object_view}/{operation_kind}, стр.{page}: {response.error}")
            print(f"[ru09] стр.{page}: {response.error} — обход выдачи прерван.")
            return cards, False
        page_cards, page_total = parse_listing_page(response.text)
        if page_total is None:
            # Пропавший или неоднозначный счётчик не позволяет подтвердить полноту.
            stable_total = False
        else:
            if total is not None and total != page_total:
                stable_total = False
            total = page_total
        previous_count = len(cards)
        cards.update(page_cards)
        new = len(cards) - previous_count
        print(f"[ru09] стр.{page}: новых +{new} (всего {len(cards)})")
        if limit and len(cards) >= limit:
            break
        if total is not None and len(cards) >= total:
            # Счётчик может измениться между страницами. Найденные ID сохраняем,
            # но смещение выдачи могло скрыть часть активных объявлений.
            if not stable_total or len(cards) != total:
                if errors is not None:
                    errors.append(f"{object_view}/{operation_kind}, стр.{page}: счётчик выдачи отсутствует, изменился "
                                  f"или не совпадает с числом ID ({total} / {len(cards)}).")
            else:
                complete = start_page == 1
            break
        # Повтор/пустая выдача без подтверждённого счётчика — сбой, не конец.
        if new == 0:
            if errors is not None:
                errors.append(f"{object_view}/{operation_kind}, стр.{page}: нет новых ID или признака конца.")
            break
        if max_pages is None or page < start_page + max_pages - 1:
            time.sleep(SLEEP_BETWEEN_PAGES)
    if limit:
        cards = dict(list(cards.items())[:limit])
    return cards, complete


def _archive_records(args):
    newest = {}
    errors = []
    for directory in args.ru09_html_dir:
        folder = PROJECT_ROOT / Path(directory)
        files = [p for p in folder.glob("*.html") if valid_id(p.stem)]
        if not files:
            raise SourceError(f"В папке {folder} нет карточек вида ID.html.")
        for path in files:
            try:
                snapshot = (path.stat().st_mtime, path)
            except OSError as error:
                errors.append(f"{path.name}: {error}")
                continue
            if path.stem not in newest or snapshot > newest[path.stem]:
                newest[path.stem] = snapshot
    views = {PROPERTY_VIEWS[kind] for kind in property_kinds(args)}
    counts = {}
    for ext_id, (mtime, path) in sorted(newest.items()):
        rec = new_record(ext_id)
        rec.update(archive_snapshot=True, checked_at=datetime.fromtimestamp(mtime, TOMSK_TIMEZONE))
        try:
            row = _read_card(rec, path.read_text(encoding="utf-8-sig"))
        except (OSError, UnicodeError) as error:
            errors.append(f"{path.name}: {error}")
            continue
        if row["check_status"] != STATUS_FOUND:
            if row["check_status"] == STATUS_FAILED:
                errors.append(f"Не удалось распознать сохранённую карточку {path.name}.")
            continue
        section = row["object_view"], row["operation_kind"]
        if section[0] not in views or section[1] not in operations(args.operation):
            continue
        if args.limit and counts.get(section, 0) >= args.limit:
            continue
        counts[section] = counts.get(section, 0) + 1
        yield row
    if errors:
        raise SourceError(" | ".join(errors))


def collect(args, db):
    if getattr(args, "ru09_html_dir", None):
        try:
            yield from _archive_records(args)
        except (OSError, UnicodeError) as error:
            raise SourceError(f"Ошибка чтения архива RU09: {error}") from error
        return
    jobs_by_id = {}
    complete_sections = {}
    views = tuple(PROPERTY_VIEWS[kind] for kind in property_kinds(args))
    section_errors = []
    if args.ids:
        expected = None if args.operation == "both" else args.operation
        jobs_by_id = {i.strip(): (i.strip(), "", expected, None)
                      for i in args.ids.split(",") if i.strip()}
    else:
        sections = [(operation, view) for view in views for operation in operations(args.operation)]
        for operation, view in sections:
            print(f"[ru09] раздел: {view} / {operation}")
            cards, complete = crawl_listing(args.pages, args.limit, operation, object_view=view, errors=section_errors)
            if complete:
                complete_sections[operation, view] = set(cards)
            for ext_id, card in cards.items():
                jobs_by_id.setdefault(ext_id, (ext_id, card, operation, view))
    if not jobs_by_id and not complete_sections:
        raise SourceError(" | ".join(section_errors) or "Объявлений не найдено или выдача недоступна.")

    # 2. Пропавшие из выдачи → «возможно снято», проверяем отдельно
    if db and not args.no_removal_check and not args.limit and not args.ids:
        for (operation, view), seen in complete_sections.items():
            missing = db.active_external_ids(operation, object_view=view) - seen - jobs_by_id.keys()
            if missing:
                print(f"[ru09/{view}/{operation}] пропали из выдачи: {len(missing)} → проверяю страницы")
            for ext_id in missing:
                jobs_by_id.setdefault(ext_id, (ext_id, None, operation, view))

    fetch_details = not args.no_details

    def run(job):
        ext_id, card_text, operation, view = job
        try:
            rec = process_one(ext_id, card_text or "", fetch_details or card_text is None, operation,
                              object_view=view)
        except Exception as e:
            rec = new_record(ext_id, operation)
            rec["check_status"] = STATUS_FAILED
            rec["notes"].append(f"ошибка: {e}")
        if rec["check_status"] == STATUS_FOUND and rec["object_view"] not in views:
            rec["check_status"] = STATUS_SKIPPED
        if card_text is None:            # проверка пропавшего
            if rec["check_status"] == STATUS_UNAVAILABLE:
                rec["check_status"] = STATUS_REMOVED
            elif rec["check_status"] in (STATUS_FAILED, None):
                rec["check_status"] = STATUS_MAYBE_REMOVED
                rec["notes"].append("нет в выдаче, проверка не удалась — повторить")
        return rec

    # Не загружаем весь раздел вперёд, пока основной поток сохраняет медиа.
    # Забираем результаты в порядке выдачи, при остановке отменяем очередь.
    workers = max(1, args.threads)
    jobs = iter(jobs_by_id.values())
    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as executor:
        pending = deque(executor.submit(run, job) for job in islice(jobs, 2 * workers))
        try:
            for number in range(1, len(jobs_by_id) + 1):
                yield pending.popleft().result()
                if number % 25 == 0 or number == len(jobs_by_id):
                    print(f"[ru09] обработано {number}/{len(jobs_by_id)}")
                job = next(jobs, None)
                if job is not None:
                    pending.append(executor.submit(run, job))
        finally:
            for future in pending:
                future.cancel()
    if section_errors:
        raise SourceError(" | ".join(section_errors))
