"""Авито: коммерческая выдача и сохранённые карточки House-Research."""
import os
import time
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urljoin, urlsplit

import requests
from bs4 import BeautifulSoup

from .performance import measurements
from .records import (
    HTTP_TIMEOUT, STATUS_FOUND, USER_AGENT, SourceError, _number_and_unit,
    new_listing, normalize_listing, operations, parse_price, sanitize_text,
    address_fields, to_int,
)
from .settings import PROJECT_ROOT

SOURCE_NAME = "Авито"
BASE_URL = "https://www.avito.ru/"
DETAIL_TITLE = '[data-marker="item-view/title-info"], h1[itemprop="name"]'


def _url(value, base=BASE_URL):
    try:
        url = urlsplit(urljoin(base, value))
    except ValueError as error:
        raise SourceError("Некорректная ссылка Авито.") from error
    if url.scheme != "https" or url.hostname not in ("avito.ru", "www.avito.ru"):
        raise SourceError("Ожидается HTTPS-ссылка на avito.ru.")
    if "kommercheskaya_nedvizhimost" not in url.path.split("/"):
        raise SourceError("Ожидается раздел коммерческой недвижимости Авито.")
    return url._replace(fragment="").geturl()


def _card_url(value, base=BASE_URL):
    url = urlsplit(_url(value, base))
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


def _detail(html, operation, url=None):
    soup = BeautifulSoup(html, "html.parser")
    if url is None:
        canonical = soup.select_one('link[rel="canonical"][href], meta[property="og:url"][content]')
        if canonical is None:
            raise SourceError("В сохранённой карточке отсутствует каноническая ссылка.")
        url = canonical.get("href") or canonical["content"]
    external_id, url = _card_url(url)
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
    area = next((params[label] for label in ("площадь", "общая площадь", "площадь помещения")
                 if params.get(label)), "")
    area_raw, area_unit = _number_and_unit(area)
    if area_raw is not None and not area_unit:
        area_unit = "м²"
    if area_raw is None:
        # Авито указывает площадь в заголовке некоторых карточек.
        area_raw, area_unit = _number_and_unit(title.rsplit(", ", 1)[-1])

    address = _text(soup, '[data-marker="item-view/item-address"] [itemprop="address"], '
                           '[data-marker="item-view/item-address"], [itemprop="address"]')
    record = new_listing(SOURCE_NAME, external_id, url, operation)
    record.update(
        check_status=STATUS_FOUND, title=title,
        description=_text(soup, '[data-marker="item-view/item-description"], [itemprop="description"]'),
        object_type_raw=params.get("тип помещения") or params.get("вид объекта"),
        area_raw=area_raw, area_unit_raw=area_unit or None,
        floor=to_int(params.get("этаж")), **address_fields(address),
    )
    # Блок основной цены может содержать справочную ставку в скобках.
    price_text = _text(soup, '[data-marker="item-view/item-price"], [data-marker="item-price"]')
    if price_text:
        record.update(parse_price(price_text.partition("(")[0]))
    normalize_listing(record)
    if record["area_m2"] is None:
        raise SourceError("В карточке отсутствует площадь с поддерживаемой единицей.")
    return record


def _get(session, url):
    try:
        with measurements.time("http"):
            response = session.get(url, timeout=HTTP_TIMEOUT, allow_redirects=False)
    except requests.RequestException as error:
        raise SourceError(f"Ошибка запроса ({type(error).__name__}).") from error
    if response.status_code != 200:
        raise SourceError(f"Авито вернуло HTTP {response.status_code}.")
    return response.text


def _page_url(url, page):
    parts = urlsplit(url)
    query = [(key, value) for key, value in parse_qsl(parts.query, keep_blank_values=True) if key != "p"]
    if page > 1:
        query.append(("p", page))
    return parts._replace(query=urlencode(query)).geturl()


def _live_cards(session, url, pages):
    seen = set()
    url = _url(url)
    for page in range(1, pages + 1):
        page_url = _page_url(url, page)
        soup = BeautifulSoup(_get(session, page_url), "html.parser")
        links = soup.select('[data-marker="item"] a[data-marker="item-title"][href]')
        if not links and not soup.select_one('[data-marker="catalog-serp/empty"]'):
            raise SourceError(f"Страница {page}: карточки и признак пустой выдачи отсутствуют.")
        added = 0
        for link in links:
            try:
                external_id, detail_url = _card_url(link["href"], page_url)
            except SourceError:
                continue  # В выдаче могут быть рекомендации из других разделов.
            if external_id in seen:
                continue
            seen.add(external_id)
            added += 1
            yield external_id, detail_url
        if links and not added:
            raise SourceError(f"Страница {page}: отсутствуют новые коммерческие карточки.")
        if not soup.select_one(f'a[rel="next"], a[data-marker="pagination-button/nextPage"], '
                               f'a[data-marker="pagination-button/page({page + 1})"]'):
            break
        if page < pages:
            time.sleep(1)


def _records(session, args, operation):
    url_var = f"REMA_AVITO_{operation.upper()}_URL"
    directory_var = f"REMA_AVITO_{operation.upper()}_HTML_DIR"
    url, directory = os.getenv(url_var), os.getenv(directory_var)
    if bool(url) == bool(directory):
        raise SourceError(f"Задайте одну из переменных {url_var} и {directory_var}.")
    failures = 0
    collected = 0
    if directory:
        folder = PROJECT_ROOT / Path(directory)
        try:
            files = sorted(folder.glob("*.html")) if folder.is_dir() else []
        except OSError as error:
            raise SourceError(f"Не удалось прочитать папку {folder}.") from error
        if not files:
            raise SourceError(f"В папке {folder} отсутствуют HTML-карточки.")
        cards = ((path, None) for path in files)
    else:
        cards = _live_cards(session, url, args.pages)

    seen = set()
    for identifier, detail_url in cards:
        try:
            html = _get(session, detail_url) if detail_url else identifier.read_text(encoding="utf-8-sig")
            record = _detail(html, operation, detail_url)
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


def collect(args, _db):
    errors = []
    seen = set()
    with requests.Session() as session:
        session.headers.update({"User-Agent": USER_AGENT, "Accept-Language": "ru-RU,ru;q=0.9"})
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
