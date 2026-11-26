"""Авито: выдача и сохранённые карточки House-Research."""
import json
import os
import time
from contextlib import ExitStack, contextmanager
from math import isfinite
from datetime import datetime
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urljoin, urlsplit

import requests
from bs4 import BeautifulSoup

from .performance import measurements
from .media import MediaError, capture_browser_listing
from .records import (
    HTTP_TIMEOUT, STATUS_FOUND, USER_AGENT, SourceError, _number_and_unit, area_unit_code,
    new_listing, normalize_listing, operations, parse_price, parse_price_block, sanitize_text,
    address_fields, to_float, to_int, PROPERTY_VIEWS, VIEW_LAND, property_kinds,
)
from .settings import PROJECT_ROOT

SOURCE_NAME = "Авито"
BASE_URL = "https://www.avito.ru/"
DETAIL_TITLE = '[data-marker="item-view/title-info"], h1[itemprop="name"]'
CATALOG_LINK = '[data-marker="item"] a[data-marker="item-title"][href]'
CATALOG_EMPTY = '[data-marker="catalog-serp/empty"]'
CATALOG_READY = f"{CATALOG_LINK}, {CATALOG_EMPTY}"
BROWSER_CHECK_STATUSES = {403, 429, 439}
BROWSER_CHECK_TIMEOUT_MS = 120_000
SECTIONS = {"commercial": "kommercheskaya_nedvizhimost", "land": "zemelnye_uchastki"}


class AvitoRateLimited(SourceError):
    pass


def _url(value, base=BASE_URL, kind="commercial"):
    try:
        url = urlsplit(urljoin(base, value))
    except ValueError as error:
        raise SourceError("Некорректная ссылка Авито.") from error
    if url.scheme != "https" or url.hostname not in ("avito.ru", "www.avito.ru"):
        raise SourceError("Ожидается HTTPS-ссылка на avito.ru.")
    if SECTIONS[kind] not in url.path.split("/"):
        raise SourceError(f"Ожидается раздел «{PROPERTY_VIEWS[kind]}» на Авито.")
    return url._replace(fragment="").geturl()


def _card_url(value, base=BASE_URL, kind="commercial"):
    url = urlsplit(_url(value, base, kind))
    external_id = url.path.rstrip("/").rpartition("_")[2]
    if not external_id.isascii() or not external_id.isdecimal() or len(external_id) > 100:
        raise SourceError("В ссылке карточки отсутствует числовой ID.")
    return external_id, url._replace(query="").geturl()


def _text(soup, selector):
    for node in soup.select(selector):
        value = sanitize_text(node.get("content") or node.get_text(" ", strip=True))
        if value:
            return value
    return None


def _saved_card_url(soup):
    canonical = soup.select_one('link[rel="canonical"][href], meta[property="og:url"][content]')
    if canonical is not None:
        return canonical.get("href") or canonical.get("content")

    prefix = "window.__staticRouterHydrationData = JSON.parse("
    for script in soup.find_all("script"):
        content = (script.string or "").lstrip()
        if not content.startswith(prefix):
            continue
        try:
            serialized, _ = json.JSONDecoder().raw_decode(content[len(prefix):].lstrip())
            data = json.loads(serialized)
            item = data["loaderData"]["catalog-or-main-or-item"]["buyerItem"]["item"]
            url = item["url"]
        except (KeyError, TypeError, ValueError):
            continue
        if isinstance(url, str) and url:
            return url
    return None


def _detail(html, operation, url=None, *, kind="commercial"):
    soup = BeautifulSoup(html, "html.parser")
    if url is None:
        url = _saved_card_url(soup)
        if url is None:
            raise SourceError("В сохранённой карточке отсутствует ссылка на объявление.")
    external_id, url = _card_url(url, kind=kind)
    title = _text(soup, DETAIL_TITLE)
    if not title:
        raise SourceError("На странице отсутствует заголовок карточки.")

    params = {}
    params_selector = ('[data-marker="item-view/item-params"] li, '
                       '[data-marker="item-view/item-params"] [data-marker="item-view/item-params-item"]')
    for node in soup.select(params_selector):
        label, separator, value = node.get_text(" ", strip=True).partition(":")
        if separator:
            params[sanitize_text(label).lower()] = sanitize_text(value)
    is_land = PROPERTY_VIEWS[kind] == VIEW_LAND
    area_labels = ("площадь участка", "площадь") if is_land else (
        "площадь", "общая площадь", "площадь помещения")
    area_raw, area_unit = None, ""
    for label, value in params.items():
        name, _, unit = label.partition(",")
        if name in area_labels and (not unit or is_land and area_unit_code(unit)):
            area_raw, area_unit = _number_and_unit(value)
            area_unit = area_unit or unit.strip()
            if area_raw is not None:
                break
    if area_raw is not None and not area_unit and not is_land:
        area_unit = "м²"
    if area_raw is None or not area_unit:
        # Авито указывает площадь в заголовке некоторых карточек.
        area_raw, area_unit = _number_and_unit(title.rsplit(", ", 1)[-1])

    address = _text(soup, '[data-marker="item-view/item-address"] [itemprop="address"], '
                           '[data-marker="item-view/item-address"], [itemprop="address"]')
    if not address:
        address = _text(soup, '#item-view-address span')
    record = new_listing(SOURCE_NAME, external_id, url, operation)
    record.update(
        check_status=STATUS_FOUND, title=title, object_view=PROPERTY_VIEWS[kind],
        description=_text(soup, '[data-marker="item-view/item-description"], [itemprop="description"]'),
        object_type_raw=(params.get("категория земель") if is_land
                         else params.get("тип помещения") or params.get("вид объекта")),
        cadastral_number=params.get("кадастровый номер"),
        area_raw=area_raw, area_unit_raw=area_unit or None,
        floor=to_int(params.get("этаж")), **address_fields(address),
    )
    price_selector = '[data-marker="item-view/item-price"], [data-marker="item-price"]'
    price_node = soup.select_one(price_selector)
    if price_node:
        price_text = price_node.get_text("", strip=True)
        price = parse_price_block(price_text)
        # У Авито единица цены может стоять отдельным элементом рядом с суммой.
        suffix = price_node.find_next_sibling()
        if suffix is not None:
            suffix_text = suffix.get_text("", strip=True)
            combined = parse_price_block(price_text + suffix_text)
            rate = parse_price(suffix_text)
            if combined:
                price.update(combined)
            elif price.get("price_basis") == "total" and rate.get("price_basis") == "per_sqm":
                price.update(source_price_per_m2=rate["price"],
                             source_price_per_m2_rent_period=rate["rent_period"])
        record.update(price)
    normalize_listing(record)
    if record["area_m2"] is None:
        raise SourceError("В карточке отсутствует площадь с поддерживаемой единицей.")
    return record


def _get(session, url, *, label="Авито"):
    try:
        with measurements.time("http"):
            response = session.get(url, timeout=HTTP_TIMEOUT, allow_redirects=False)
    except requests.RequestException as error:
        raise SourceError(f"Ошибка запроса ({type(error).__name__}).") from error
    if response.status_code in BROWSER_CHECK_STATUSES:
        retry_after = response.headers.get("Retry-After")
        wait = f" Retry-After: {retry_after}." if retry_after else ""
        raise AvitoRateLimited(f"{label}: HTTP {response.status_code}. Прямой сбор остановлен до следующего запуска.{wait}")
    if response.status_code != 200:
        raise SourceError(f"{label}: HTTP {response.status_code}.")
    return response.text


@contextmanager
def _open_browser():
    try:
        from playwright.sync_api import Error, TimeoutError, sync_playwright
    except ImportError as error:
        raise SourceError(r"Для запуска Chromium установите зависимости через scripts\install_media.bat.") from error

    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=False)
            try:
                page = browser.new_page(locale="ru-RU")

                def load(url, selector):
                    with measurements.time("http"):
                        response = page.goto(url, wait_until="commit", timeout=HTTP_TIMEOUT * 1000)
                        status = response.status if response else None
                        if status is not None and status >= 400 and status not in BROWSER_CHECK_STATUSES:
                            raise SourceError(f"Авито: HTTP {status}.")
                        try:
                            page.wait_for_selector(selector, state="attached", timeout=HTTP_TIMEOUT * 1000)
                        except TimeoutError as error:
                            if selector != CATALOG_READY and status not in BROWSER_CHECK_STATUSES:
                                raise SourceError("Браузер не дождался карточки Авито.") from error
                            print("[avito] Если браузер показывает проверку Авито, пройдите её вручную. "
                                  "Ожидаю загрузку до двух минут.", flush=True)
                            try:
                                page.wait_for_selector(selector, state="attached", timeout=BROWSER_CHECK_TIMEOUT_MS)
                            except TimeoutError as wait_error:
                                detail = f" (HTTP {status})" if status in BROWSER_CHECK_STATUSES else ""
                                raise AvitoRateLimited(
                                    f"Авито{detail}: страница не загрузилась. Сбор через Chromium остановлен."
                                ) from wait_error
                        return page.content(), page.url

                yield load, page
            finally:
                browser.close()
    except Error as error:
        raise SourceError(f"Ошибка Chromium при сборе Авито: {str(error).splitlines()[0] if str(error) else type(error).__name__}. "
                          r"Проверьте графическую сессию и установку scripts\install_media.bat.") from error


def _page_url(url, page):
    parts = urlsplit(url)
    query = [(key, value) for key, value in parse_qsl(parts.query, keep_blank_values=True) if key != "p"]
    if page > 1:
        query.append(("p", page))
    return parts._replace(query=urlencode(query)).geturl()


def _live_cards(load_page, url, pages, *, kind="commercial"):
    seen = set()
    url = _url(url, kind=kind)
    for page in range(1, pages + 1):
        page_url = _page_url(url, page)
        html, final_url = load_page(page_url, CATALOG_READY)
        final_url = _url(final_url, kind=kind)
        if page == 1:
            url = final_url
        soup = BeautifulSoup(html, "html.parser")
        links = soup.select(CATALOG_LINK)
        if not links and not soup.select_one(CATALOG_EMPTY):
            raise SourceError(f"Страница {page}: карточки и признак пустой выдачи отсутствуют.")
        added = 0
        for link in links:
            try:
                external_id, detail_url = _card_url(link["href"], final_url, kind)
            except SourceError:
                continue  # В выдаче могут быть рекомендации из других разделов.
            if external_id in seen:
                continue
            seen.add(external_id)
            added += 1
            yield external_id, detail_url
        if links and not added:
            raise SourceError(f"Страница {page}: отсутствуют новые карточки нужного раздела.")
        if not soup.select_one(f'a[rel="next"], a[data-marker="pagination-button/nextPage"], '
                               f'a[data-marker="pagination-button/page({page + 1})"]'):
            break
        if page < pages:
            time.sleep(1)


def _records(load_page, args, operation, *, kind="commercial", live_blocked=False):
    prefix = "REMA_AVITO_LAND" if kind == "land" else "REMA_AVITO"
    url_var = f"{prefix}_{operation.upper()}_URL"
    directory_var = f"{prefix}_{operation.upper()}_HTML_DIR"
    url, directory = os.getenv(url_var), os.getenv(directory_var)
    if kind == "land" and args.property_type == "both" and not (url or directory):
        print(f"[avito/land/{operation}] Задайте {url_var} или {directory_var} для сбора участков.")
        return
    if bool(url) == bool(directory):
        raise SourceError(f"Задайте одну из переменных {url_var} и {directory_var}.")
    failures = 0
    collected = 0
    if directory:
        folder = PROJECT_ROOT / Path(directory)
        try:
            files = sorted(
                path for path in folder.iterdir()
                if path.is_file() and path.suffix.lower() in {".htm", ".html"}
            ) if folder.is_dir() else []
        except OSError as error:
            raise SourceError(f"Не удалось прочитать папку {folder}.") from error
        if not files:
            raise SourceError(f"В папке {folder} отсутствуют HTML-карточки.")
        cards = ((path, None) for path in files)
    elif live_blocked:
        return
    else:
        cards = _live_cards(load_page, url, args.pages, kind=kind)

    seen = set()
    for identifier, detail_url in cards:
        try:
            if detail_url:
                html, final_url = load_page(detail_url, DETAIL_TITLE)
                if _card_url(final_url, kind=kind)[0] != identifier:
                    raise SourceError("Браузер открыл другую карточку.")
                record = _detail(html, operation, final_url, kind=kind)
            else:
                record = _detail(identifier.read_text(encoding="utf-8-sig"), operation, kind=kind)
                record.update(archive_snapshot=True, checked_at=datetime.fromtimestamp(identifier.stat().st_mtime).astimezone())
        except AvitoRateLimited:
            raise
        except (OSError, UnicodeError, SourceError) as error:
            print(f"[avito/{operation}] Карточка {identifier}: {error}")
            failures += 1
            continue
        if record["external_id"] in seen:
            continue
        seen.add(record["external_id"])
        yield record
        collected += 1
        if args.limit and collected >= args.limit:
            break
        if detail_url:
            time.sleep(0.5)
    if failures:
        raise SourceError(f"Ошибки разбора или загрузки карточек: {failures}.")


def _json_items(source):
    try:
        if source.lower().startswith("https://"):
            with requests.Session() as session:
                text = _get(session, source, label="JSON-лента Авито")
        else:
            text = (PROJECT_ROOT / source).read_text(encoding="utf-8-sig")
        payload = json.loads(text.removeprefix("\ufeff"))
    except (OSError, UnicodeError, ValueError) as error:
        raise SourceError("Не удалось прочитать JSON-выгрузку Авито.") from error
    items = payload.get("items") if isinstance(payload, dict) else payload
    if not isinstance(items, list):
        raise SourceError("В JSON Авито ожидается массив объявлений или объект с массивом items.")
    return items


def _json_record(item, *, kind, operation):
    external_id, url = _card_url(item["url"], kind=kind)
    title = sanitize_text(item.get("title"))
    unit = item.get("area_unit")
    if not title or not isinstance(unit, str):
        raise SourceError("Обязательны title и area_unit.")
    price = to_float(item.get("price"))
    basis = item.get("price_basis")
    period = item.get("rent_period")
    if item.get("price") is not None:
        if price is None or price < 0 or basis not in ("total", "per_sqm"):
            raise SourceError("Укажите неотрицательную цену в рублях и price_basis (total или per_sqm).")
    if period is not None and (operation != "rent" or period not in ("month", "year")):
        raise SourceError("rent_period допустим для аренды и должен быть month или year.")
    record = new_listing(SOURCE_NAME, external_id, url, operation)
    record.update(
        check_status=STATUS_FOUND, title=title, object_view=PROPERTY_VIEWS[kind],
        area_raw=item.get("area"), area_unit_raw=unit, price=price,
        price_basis=basis if price is not None else None, rent_period=period,
        description=sanitize_text(item.get("description")) or None,
        object_type_raw=item.get("object_type"), floor=to_int(item.get("floor")),
        cadastral_number=item.get("cadastral_number"), **address_fields(item.get("address")),
    )
    normalize_listing(record)
    if not record["area_m2"] or not isfinite(record["area_m2"]):
        raise SourceError("Отсутствует площадь с поддерживаемой единицей.")
    return record


def _collect_json(args, source):
    selected = {(kind, operation) for kind in property_kinds(args) for operation in operations(args.operation)}
    counts = dict.fromkeys(selected, 0)
    seen = set()
    failures = 0
    for index, item in enumerate(_json_items(source), 1):
        try:
            if not isinstance(item, dict):
                raise SourceError("Ожидается объект объявления.")
            kind, operation = item.get("property_type"), item.get("operation")
            if (kind not in ("land", "commercial") or operation not in ("sale", "rent")
                    or not isinstance(item.get("url"), str)):
                raise SourceError("Обязательны property_type (land или commercial), operation (sale или rent) и url.")
            section = kind, operation
            if section not in selected or (args.limit and counts[section] >= args.limit):
                continue
            record = _json_record(item, kind=kind, operation=operation)
        except SourceError as error:
            print(f"[avito/json] Запись {index}: {error}")
            failures += 1
            continue
        external_id = record["external_id"]
        if external_id not in seen:
            seen.add(external_id)
            counts[section] += 1
            yield record
    if failures:
        raise SourceError(f"Ошибки импорта JSON: {failures}.")


def collect(args, _db):
    if json_source := getattr(args, "avito_json", None):
        yield from _collect_json(args, json_source)
        return
    errors = []
    live_blocked = False
    seen = set()
    with ExitStack() as stack:
        page = None
        if getattr(args, "avito_browser", False):
            browser_load = None

            def load_page(url, selector):
                nonlocal browser_load, page
                if browser_load is None:
                    browser_load, page = stack.enter_context(_open_browser())
                return browser_load(url, selector)
        else:
            session = stack.enter_context(requests.Session())
            session.headers.update({"User-Agent": USER_AGENT, "Accept-Language": "ru-RU,ru;q=0.9"})

            def load_page(url, _selector):
                return _get(session, url), url

        for kind in property_kinds(args):
            for operation in operations(args.operation):
                try:
                    for record in _records(load_page, args, operation, kind=kind, live_blocked=live_blocked):
                        external_id = record["external_id"]
                        if external_id not in seen:
                            seen.add(external_id)
                            if page is not None and not record.get("archive_snapshot"):
                                if _db is not None:
                                    record["_screenshot_page"] = page
                                else:
                                    try:
                                        capture_browser_listing(page, PROJECT_ROOT / (getattr(args, "media_dir", None) or "media"), "avito", record)
                                    except MediaError as error:
                                        print(f"[avito/{external_id}] {error}", flush=True)
                                        errors.append(f"{external_id}: {error}")
                            yield record
                except AvitoRateLimited as error:
                    live_blocked = True
                    errors.append(f"{kind}/{operation}: {error}")
                except SourceError as error:
                    errors.append(f"{kind}/{operation}: {error}")
    if errors:
        raise SourceError(" | ".join(errors))
