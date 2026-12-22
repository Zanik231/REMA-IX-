"""Авито: выдача и сохранённые карточки House-Research."""
import json
import os
import time
from collections import defaultdict
from contextlib import ExitStack, contextmanager, suppress
from functools import partial
from math import ceil, isfinite
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urljoin, urlsplit

import requests
from bs4 import BeautifulSoup, NavigableString

from .browser_retry import TEMPORARY_HTTP, retry_after_seconds, transient_navigation_error
from .collection_progress import collection_sections, write_json_atomic
from .delisting import ListingReview
from .performance import measurements
from .property_types import OBJECT_TYPES, type_key
from .quality import land_use
from .land_purpose import named_use
from .media import MediaError, capture_browser_media, capture_avito_photos, _avito_photo_url
from .records import (
    HTTP_TIMEOUT, STATUS_FOUND, STATUS_REMOVED, TOMSK_TIMEZONE, USER_AGENT, SourceError, SourcePaused,
    _number_and_unit, area_unit_code, building_measurements,
    new_listing, normalize_listing, operations, parse_price_block, remove_old_prices, sanitize_text,
    unsupported_rent_period,
    address_fields, to_float, to_int, PROPERTY_VIEWS, VIEW_LAND, property_kinds, listing_pages,
)
from .settings import PROJECT_ROOT
from .runner import windows_service_session
from .vat import apply_vat

SOURCE_NAME = "Авито"
BASE_URL = "https://www.avito.ru/"
DETAIL_TITLE = '[data-marker="item-view/title-info"], h1[itemprop="name"]'
CATALOG_LINK = '[data-marker="item"] a[data-marker="item-title"][href]'
CATALOG_EMPTY = '[data-marker="catalog-serp/empty"]'
CATALOG_READY = f"{CATALOG_LINK}, {CATALOG_EMPTY}"
BROWSER_CHECK_STATUSES = {403, 429, 439}
BROWSER_CHECK_TIMEOUT_MS = 120_000
SESSION_FILE = "avito-browser-cookies.json"
SERVICE_PAGE_INTERVAL = 5
SECTIONS = {"commercial": "kommercheskaya_nedvizhimost", "land": "zemelnye_uchastki"}


class AvitoRateLimited(SourcePaused):
    pass


_browser_resume_at = 0.0


def _pause_path():
    # Локальный каталог установки, даже если журнал сбора перенесён на сетевой диск.
    return PROJECT_ROOT / 'logs/avito-pause.json'


def _read_pause():
    try:
        state = json.loads(_pause_path().read_text(encoding="utf-8"))
        until, attempts = float(state["until"]), int(state["attempts"])
        if isfinite(until) and 0 <= attempts <= 5 and isinstance(state["requested"], bool):
            return until, attempts, state["requested"]
    except FileNotFoundError:
        return 0, 0, False
    except (OSError, KeyError, TypeError, ValueError, OverflowError, RecursionError):
        pass
    raise AvitoRateLimited("Не удалось прочитать logs/avito-pause.json. Запрос к Авито не отправлен.")


def _save_pause(delay, attempts, requested):
    write_json_atomic(_pause_path(), dict(until=time.time() + delay, attempts=attempts, requested=requested))


def _browser_limit(status, headers, *, service=False, ip_problem=False):
    global _browser_resume_at
    delay = retry_after_seconds(headers)
    requested = delay > 0
    persisted = False
    if service and (status == 429 or ip_problem or requested):
        _, attempts, _ = _read_pause()
        if not requested:
            # При повторных ограничениях без Retry-After пропускаем целые циклы Авито.
            attempts = min(attempts + 1, 5)
            delay = min(24, 2 ** attempts) * 3600
        try:
            _save_pause(delay, attempts, requested)
            persisted = True
        except OSError:
            print("[avito] Пауза сохранена только в памяти. Проверьте права на logs.", flush=True)
    if delay and (requested or not persisted):
        _browser_resume_at = max(_browser_resume_at, time.monotonic() + delay)
    reason = "Авито ограничил частоту запросов" if status == 429 else "Авито требует проверки доступа"
    if status in TEMPORARY_HTTP:
        reason = "Авито временно недоступен"
    if ip_problem:
        reason = "Авито сообщил об ограничении доступа с IP сервера"
    wait = f" Сайт запросил паузу на {delay} сек." if requested else ""
    if delay and not requested:
        wait = f" Пауза службы для Авито — {delay // 3600} ч."
    suffix = f" (HTTP {status})" if status else ""
    return AvitoRateLimited(f"{reason}{suffix}. Сбор Авито остановлен.{wait}")


def _check_browser_pause(*, service=False):
    remaining = _browser_resume_at - time.monotonic()
    until, attempts, requested = _read_pause()
    if service or requested:
        remaining = max(remaining, until - time.time())
    if remaining > 0:
        raise AvitoRateLimited(f"Пауза для Авито. Осталось {ceil(remaining)} сек. Запрос не отправлен.", planned=True)
    return attempts


def clear_browser_pause():
    """Сбросить счётчик после успешного прохода или подтверждения выдачи вручную."""
    until, _, requested = _read_pause()
    if until and (not requested or time.time() >= until):
        try:
            _pause_path().unlink(missing_ok=True)
        except OSError:
            print("[avito] Не удалось удалить прежний файл паузы.", flush=True)


def _check_browser_timeout(page, status, selector, *, service=False):
    # Не записываем в журнал HTML, данные аккаунта или параметры адреса.
    state = page.evaluate("""() => {
        const text = (document.body?.innerText || '').trim().slice(0, 1500);
        if (/проблем[аы]? с.ip|проблем с.ip|ограничен.*ip/i.test(document.title + ' ' + text))
            return 'ip';
        if (document.querySelector('iframe[src*="captcha"], [data-marker*="captcha"]') ||
            /проверка браузера|пройдите проверку|подтвердите,? что вы|я не робот/i.test(text))
            return 'verification';
        if (/доступ (временно )?ограничен|слишком много запросов/i.test(text))
            return 'restricted';
        return text ? 'unknown' : 'empty';
    }""")
    suffix = f" (HTTP {status})" if status is not None else ""
    if state == "ip":
        raise _browser_limit(status, {}, service=service, ip_problem=True)
    if state == "verification":
        raise AvitoRateLimited(f"Авито запросил ручную проверку{suffix}. Проверьте доступ через меню 1 → 2.")
    if state == "restricted":
        raise AvitoRateLimited(f"Авито ограничил доступ{suffix}. Сбор Авито остановлен.")
    if selector == CATALOG_READY:
        reason = "страница пуста" if state == "empty" else "не найдена разметка выдачи"
        raise AvitoRateLimited(f"Авито: {reason}{suffix}. Сбор Авито остановлен.")


def expired_page(html):
    return isinstance(html, str) and _expired_card(BeautifulSoup(html, 'html.parser'))


def _expired_card(soup):
    if soup.select_one(DETAIL_TITLE):
        return False
    # Упоминание в подсказке или рекомендации не подтверждает снятие.
    messages = {"объявление истекло", "объявление не посмотреть. объявление истекло"}
    for node in soup.find_all(string=True):
        if type(node) is not NavigableString or "истекло" not in node.casefold():
            continue
        if _in_recommendations(node) or any(
               parent.name in ("aside", "footer", "template", "noscript", "head")
               or parent.has_attr("hidden") or parent.get("aria-hidden") == "true"
               or _hidden_style(parent)
               or parent.get("data-marker") == "item-view/item-description"
               or parent.get("itemprop") == "description" for parent in node.parents):
            continue
        block = node.find_parent(["p", "div", "h1", "h2", "li", "section"])
        text = block.get_text(" ", strip=True) if block else node
        if sanitize_text(text).casefold().rstrip(" .!") in messages:
            return True
    return False


def _hidden_style(tag):
    style = "".join(tag.get("style", "").casefold().split())
    return "display:none" in style or "visibility:hidden" in style


def mark_expired(config, identifier, url, checked_at=None):
    """Использовать обычный путь записи статусов, сохранив объект и историю."""
    from .database import DbWriter
    record = new_listing(SOURCE_NAME, identifier, url, 'sale')
    record['check_status'] = STATUS_REMOVED
    if checked_at is not None: record['checked_at'] = checked_at
    writer = DbWriter(config, source_name=SOURCE_NAME)
    try:
        writer.save(record)
        if writer.stats['errors']:
            raise SourceError('Не удалось записать неактивный статус Авито')
        writer.commit()
        return writer.stats['deactivated']
    finally:
        writer.close()


def _url(value, base=BASE_URL, kind="commercial"):
    try:
        url = urlsplit(urljoin(base, value))
        valid = (url.scheme == "https" and url.hostname in ("avito.ru", "www.avito.ru")
                 and url.username is None and url.password is None and url.port in (None, 443))
    except ValueError as error:
        raise SourceError("Некорректная ссылка Авито.") from error
    if not valid:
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


def _in_recommendations(node):
    return any(parent.get("data-marker") == "item" or
               "recommend" in parent.get("data-marker", "").casefold() for parent in node.parents)


def _detail_markers(soup):
    """Собрать data-marker за один обход, сохраняя повторные блоки цены и параметров."""
    markers = defaultdict(list)
    for node in soup.find_all(True):
        marker = node.get("data-marker", "")
        if not marker.startswith("item-view/") and marker not in ("item-price", "item-map-wrapper"):
            continue
        if not _in_recommendations(node):
            markers[marker].append(node)
    return markers


def _first_text(nodes):
    for node in nodes:
        if _in_recommendations(node):
            continue
        value = sanitize_text(node.get("content") or node.get_text(" ", strip=True))
        if value:
            return value
    return None


def _saved_card_url(declared_urls, items):
    if declared_urls:
        return declared_urls[0]

    for item in items:
        url = item.get("url")
        if isinstance(url, str) and url:
            return url
    return None


def _hydration_items(soup):
    prefix = 'window.__staticRouterHydrationData = JSON.parse('
    for script in soup.find_all('script'):
        text = (script.string or '').lstrip()
        if not text.startswith(prefix):
            continue
        try:
            serialized, _ = json.JSONDecoder().raw_decode(text[len(prefix):].lstrip())
            item = json.loads(serialized)['loaderData']['catalog-or-main-or-item']['buyerItem']['item']
        except (KeyError, TypeError, ValueError):
            continue
        if isinstance(item, dict):
            yield item


def _breadcrumb_type(item):
    crumbs = item.get("breadcrumbs")
    if isinstance(crumbs, list) and crumbs and isinstance(crumbs[-1], dict):
        name = sanitize_text(crumbs[-1].get("name"))
        if type_key(name) in OBJECT_TYPES:
            return name
    return None


def title_type(title, operation, area_m2):
    """Стандартный заголовок Авито целиком, с проверкой площади, если она указана."""
    label, separator, suffix = sanitize_text(title).partition(", ")
    if separator:
        value, unit = _number_and_unit(suffix)
        if area_unit_code(unit) != "sq_m" or value is None or value != to_float(area_m2):
            return None
    label = type_key(label).removeprefix({"sale": "продам ", "rent": "сдам "}.get(operation, ""))
    return OBJECT_TYPES.get(label)


_OFFER_PREFIXES = {
    "rent": ("сдам в аренду ", "сдается в аренду ", "сдаю в аренду ", "сдается ", "сдаются ",
             "сдам ", "сдаю ", "аренда ", "в аренду "),
    "sale": ("продается ", "продаются ", "продам ", "продаю ", "продажа "),
}
_TYPE_PHRASES = {
    "офиса": "Офис", "офисного помещения": "Офис", "офисный блок": "Офис",
    "склада": "Склад", "складского помещения": "Склад", "складской комплекс": "Склад",
    "производственного помещения": "Производство", "производственный цех": "Производство",
    "торгового помещения": "Торговля", "торговой площади": "Торговля", "магазина": "Торговля",
    "нежилого помещения": "Нежилое", "помещения свободного назначения": "Нежилое",
    "готового бизнеса": "Бизнес", "здания": "Здание", "отдельно стоящее здание": "Здание",
}
_TYPE_PREFIXES = sorted({**OBJECT_TYPES, **_TYPE_PHRASES}.items(), key=lambda p: len(p[0]), reverse=True)


def _offer_type(text, operation, *, description=False, land=False):
    """Тип объекта в начале предложения, а не примеры возможного использования."""
    phrase = type_key(text).lstrip(" •–—-")
    for kind, starts in _OFFER_PREFIXES.items():
        if phrase.startswith(starts):
            if kind != operation:
                return None
            phrase = next(phrase[len(prefix):] for prefix in starts if phrase.startswith(prefix))
            break
    else:
        if description:
            return None
    for adjective in ("теплый ", "холодный ", "сухой ", "просторный ", "светлый ", "отапливаемый "):
        phrase = phrase.removeprefix(adjective)
    if land:
        if phrase.startswith(("коммерческий участок", "коммерческого участка")):
            return "Коммерческий участок"
        if phrase.startswith(("земельный участок", "земельного участка", "участок ", "участок,",
                              "участка ", "участка,")) or phrase == "участок":
            return "Земельный участок"
        return None
    for name, category in _TYPE_PREFIXES:
        if phrase == name:
            return category
        if not phrase.startswith(name):
            continue
        suffix = phrase[len(name):]
        if suffix[0] not in " ,.:(":
            continue
        suffix = suffix.lstrip(" ,:(")
        if (not suffix or suffix[0].isdigit() or suffix.startswith(
                (".", "в ", "на ", "с ", "у ", "по ", "рядом ", "от ", "площадью ", "общей площадью "))):
            return category
        return None
    return None


def _title_size(title, operation, land):
    """В заголовке без запятой проверяем и тип, и полную подпись площади."""
    amount, unit = _number_and_unit(title.rsplit(", ", 1)[-1])
    if amount is not None and area_unit_code(unit):
        return amount, unit
    phrase = title.strip()
    if land and phrase.endswith(")"):
        prefix, _, use = phrase[:-1].partition("(")
        if named_use(use) or land_use(use, from_text=True):
            phrase = prefix.strip()
    start = next((i for i, char in enumerate(phrase) if char.isdecimal()), None)
    label = phrase[:start].rstrip(" ,")
    if land and not type_key(label).endswith(("участок", "участка")):
        return amount, unit
    if start and phrase[start - 1].isspace() and _offer_type(label, operation, land=land):
        size, suffix = _number_and_unit(phrase[start:])
        if area_unit_code(suffix):
            return size, suffix
    return amount, unit


def _classify_offer(record, params):
    land = record["object_view"] == VIEW_LAND
    title = record.get("title") or ""
    operation = record["operation_kind"]
    if record.get("object_type") and type_key(record["object_type"]) not in ("не указано", "не указан", "другое"):
        record["_object_type_source"] = "site"
        return
    if not land:
        for field in ("тип объекта", "вид помещения", "назначение помещения", "назначение", "категория"):
            raw = params.get(field)
            if category := OBJECT_TYPES.get(type_key(raw)):
                record.update(object_type_raw=raw, object_type=category, _object_type_source="parameters")
                return
        category = title_type(title, operation, record["area_m2"])
        if category:
            record.update(object_type=category, _object_type_source="title")
            return
        # Не обходить проверку площади обычного заголовка расширенным правилом.
        amount, unit = _title_size(title, operation, land)
        if area_unit_code(unit) == "sq_m" and amount and amount != record["area_m2"]:
            return
    category = _offer_type(title, operation, land=land)
    source = "title"
    if not category:
        category = _offer_type(record.get("description"), operation, description=True, land=land)
        source = "description"
    if category:
        record.update(object_type=category, _object_type_source=source)


def _image_size(key):
    width, _, height = str(key).partition('x')
    if width.isdecimal() and height.isdecimal() and max(len(width), len(height)) <= 6:
        return int(width) * int(height)
    return 0


def _image_urls(images):
    if not isinstance(images, list):
        return
    for variants in images:
        if isinstance(variants, dict):
            for key in sorted(variants, key=_image_size, reverse=True):
                if url := _avito_photo_url(variants[key]):
                    yield url
                    break
        elif url := _avito_photo_url(variants):
            yield url


def _photo_urls(galleries, item):
    urls = list(dict.fromkeys(_image_urls(item.get('imageUrls'))))
    layouts = list(_image_urls(item.get('realtyLayoutUrls')))
    declared = item.get("images")
    expected = len(declared) if isinstance(declared, list) else 0
    known = list(dict.fromkeys(urls + layouts))
    if not urls or len(known) < expected:
        rendered = []
        images = (image for gallery in galleries for image in gallery.find_all("img"))
        for node in images:
            srcset = node.get('srcset') or node.get('data-srcset') or ''
            candidates = [part.split()[0] for part in reversed(srcset.split(',')) if part.strip()]
            for value in (*candidates, node.get('data-src'), node.get('src')):
                if url := _avito_photo_url(value):
                    rendered.append(url)
                    break
        # Планировки хранятся отдельно. Смешивать размеры одного снимка с разными фото нельзя.
        candidates = list(dict.fromkeys(rendered + layouts))
        if not urls or (len(candidates) == expected and set(known).issubset(candidates)):
            return candidates
    return known


def _publication_date(soup, label, checked_at):
    dates = soup.find_all("meta", itemprop=("datePosted", "datePublished"), content=True)
    for node in dates + soup.find_all("time", datetime=True):
        if _in_recommendations(node):
            continue
        iso = node.get("datetime") or node.get("content", "")
        try:
            stamp = datetime.fromisoformat(iso.replace('Z', '+00:00'))
            return (stamp.astimezone(TOMSK_TIMEZONE) if stamp.tzinfo else stamp).date()
        except (ValueError, OverflowError):
            pass
    words = (label or '').casefold().replace('·', '').strip().split()
    today = checked_at.astimezone(TOMSK_TIMEZONE).date() if checked_at.tzinfo else checked_at.date()
    if words and words[0] in ('сегодня', 'вчера'):
        return today - timedelta(days=words[0] == 'вчера')
    months = ('января', 'февраля', 'марта', 'апреля', 'мая', 'июня',
              'июля', 'августа', 'сентября', 'октября', 'ноября', 'декабря')
    if len(words) >= 2 and words[0].isdecimal() and words[1] in months:
        explicit_year = len(words) > 2 and words[2].isdecimal() and len(words[2]) == 4
        try:
            month, day = months.index(words[1]) + 1, int(words[0])
            year = int(words[2]) if explicit_year else today.year
            if not explicit_year and (month, day) > (today.month, today.day):
                year -= 1
            return today.replace(year=year, month=month, day=day)
        except (ValueError, OverflowError):
            pass
    return None


def _add_sidebar_rate(containers, price):
    # В боковой колонке Авито ставка стоит за обёрткой повторной цены.
    # Сверяем основную сумму и период, чтобы не взять ставку другой карточки.
    for block in containers:
        total = parse_price_block(block.get_text(" ", strip=True))
        if any(total.get(key) != price.get(key) for key in ("price", "price_basis", "rent_period")):
            continue
        for wrapper in (block, block.parent):
            sibling = wrapper.find_next_sibling()
            if sibling is None or sibling.has_attr("data-marker") or sibling.has_attr("itemprop"):
                continue
            if sibling.select_one('[data-marker], [itemprop="description"]'):
                continue
            remove_old_prices([sibling])
            rate = parse_price_block(sibling.get_text(" ", strip=True))
            if rate.get("price_basis") == "per_sqm":
                price.update(source_price_per_m2=rate["price"],
                             source_price_per_m2_rent_period=rate["rent_period"])
                return


def _price_suffixes(node):
    """Собираем подпись по частям до первого постороннего поля."""
    ancestors = {id(parent) for parent in node.parents}
    last = node.find_all(string=True)[-1]
    adjacent = ""
    for fragment in last.find_all_next(string=True, limit=12):
        if type(fragment) is not NavigableString or not fragment.strip():
            continue
        if fragment.find_parent(("s", "del", "strike")):
            continue
        for parent in fragment.parents:
            if id(parent) in ancestors:
                break
            if parent.has_attr("data-marker") or parent.has_attr("itemprop") or parent.name in ("button", "a"):
                return
        adjacent = (adjacent + " " + fragment.strip()).strip()
        if len(adjacent) > 160:
            return
        yield adjacent


def _read_price(markers):
    containers = markers["item-view/item-price-container"]
    prices = markers["item-view/item-price"] + markers["item-price"]
    remove_old_prices(containers)
    remove_old_prices([node for node in prices if node.name])
    node = next((node for node in prices if node.name and node.get_text(strip=True)), None)
    if node is None:
        return {}, None

    text = node.get_text(" ", strip=True)
    price = parse_price_block(text)
    vat_text = text
    # Подпись бывает за пределами обёртки суммы. Читаем её до конца,
    # даже если первый фрагмент уже дал единицу площади или период.
    for adjacent in _price_suffixes(node):
        combined = f"{text} {adjacent}"
        if unsupported_rent_period(adjacent):
            return {}, combined
        if candidate := parse_price_block(combined):
            price, vat_text = candidate, combined
        elif price.get("price_basis") == "total":
            rate = parse_price_block(adjacent)
            if rate.get("price_basis") == "per_sqm":
                price.update(source_price_per_m2=rate["price"],
                             source_price_per_m2_rent_period=rate["rent_period"])
    if price.get("price_basis") == "total" and price.get("source_price_per_m2") is None:
        _add_sidebar_rate([block for block in containers if block.name], price)
    return price, vat_text


def _verified_card_url(soup, url, kind, items):
    declared_urls = [tag["href"] for tag in soup.find_all("link", rel="canonical", href=True) if tag["href"]]
    declared_urls.extend(tag["content"] for tag in soup.find_all("meta", property="og:url", content=True)
                         if tag["content"])
    if url is None:
        url = _saved_card_url(declared_urls, items)
        if url is None:
            raise SourceError("В сохранённой карточке отсутствует ссылка на объявление.")
    external_id, url = _card_url(url, kind=kind)
    for declared in declared_urls:
        if _card_url(declared, url, kind)[0] != external_id:
            raise SourceError("В HTML Авито указан другой ID объявления.")
    return external_id, url


def _detail(html, operation, url=None, *, kind="commercial", checked_at=None):
    soup = BeautifulSoup(html, "html.parser")
    items = list(_hydration_items(soup))
    external_id, url = _verified_card_url(soup, url, kind, items)
    if _expired_card(soup):
        record = new_listing(SOURCE_NAME, external_id, url, operation)
        record['check_status'] = STATUS_REMOVED
        if checked_at is not None: record['checked_at'] = checked_at
        return record
    item = next((candidate for candidate in items if str(candidate.get('id')) == external_id), {})
    markers = _detail_markers(soup)
    title = (_first_text(markers["item-view/title-info"]) or _first_text(soup.find_all("h1", itemprop="name"))
             or _first_text(soup.find_all("meta", property="vk:title")))
    if not title:
        raise SourceError("На странице отсутствует заголовок карточки.")

    params = {}
    for group in markers["item-view/item-params"]:
        for node in group.select('li, [data-marker="item-view/item-params-item"]'):
            label, separator, value = node.get_text(" ", strip=True).partition(":")
            if separator:
                params[sanitize_text(label).lower()] = sanitize_text(value)
    is_land = PROPERTY_VIEWS[kind] == VIEW_LAND
    area_labels = ("площадь участка", "площадь") if is_land else (
        "площадь", "общая площадь", "площадь помещения")
    area_raw, area_unit = None, ""
    for label, value in params.items():
        name, _, unit = label.partition(",")
        if name not in area_labels:
            continue
        if unit:
            code = area_unit_code(unit)
            if not code or (not is_land and code != 'sq_m'):
                continue
        area_raw, area_unit = _number_and_unit(value)
        area_unit = area_unit or unit.strip()
        if area_raw is not None:
            break
    if area_raw is not None and not area_unit and not is_land:
        area_unit = "м²"
    title_area, title_unit = _title_size(title, operation, is_land)
    partial_rent = (
        operation == "rent" and not is_land
        and params.get("аренда части", "").casefold() == "возможна"
        and area_unit_code(title_unit) == "sq_m"
        and area_unit_code(area_unit) == "sq_m"
        and title_area and area_raw and 0 < title_area < area_raw
    )
    if partial_rent or area_raw is None or not area_unit:
        area_raw, area_unit = title_area, title_unit

    locations = markers["item-view/item-address"]
    location = locations[0] if locations else next(
        (node for node in soup.find_all(id="item-view-address") if not _in_recommendations(node)), None)
    district_raw = next((part for part in location.stripped_strings
                         if part.casefold().startswith("р-н ")), None) if location else None
    address = None
    if location:
        address = (_first_text(location.find_all(itemprop="address")) or _first_text(locations)
                   or _first_text(location.find_all("span")))
    address = address or _first_text(soup.find_all(itemprop="address"))
    if district_raw and address and address.endswith(" " + district_raw):
        address = address.removesuffix(district_raw).rstrip(" ,")
    record = new_listing(SOURCE_NAME, external_id, url, operation)
    if checked_at is not None:
        record['checked_at'] = checked_at
    record.update(
        check_status=STATUS_FOUND, title=title, object_view=PROPERTY_VIEWS[kind],
        description=(_first_text(markers["item-view/item-description"]) or
                     _first_text(soup.find_all(itemprop="description"))),
        object_type_raw=(params.get("категория земель") if is_land
                         else params.get("тип помещения") or params.get("вид объекта") or _breadcrumb_type(item)),
        cadastral_number=params.get("кадастровый номер"),
        area_raw=area_raw, area_unit_raw=area_unit or None,
        floor=to_int(params.get("этаж")), **address_fields(address),
    )
    if district_raw:
        record["district_raw"] = district_raw
    record['source_date'] = (_first_text(markers["item-view/item-date"]) or
                             sanitize_text(item.get('sortFormatedDate')) or '').strip(' ·') or None
    record['date_published'] = _publication_date(soup, record['source_date'], record['checked_at'])
    record['avito_photo_urls'] = _photo_urls(markers["item-view/main-gallery"], item)
    images = item.get('images')
    record['avito_expected_photos'] = max(len(images) if isinstance(images, list) else 0,
                                          len(record['avito_photo_urls']))
    record['finish_state'] = params.get('отделка') or params.get('ремонт') or params.get('состояние')
    record['floors_total'] = to_int(params.get('этажей в здании') or params.get('этажность'))
    floor_text = params.get('этаж', '').casefold().split(' из ')
    if len(floor_text) == 2:
        record['floor'], record['floors_total'] = map(to_int, floor_text)
    record['building_year'] = to_int(params.get('год постройки'))
    record['wall_material'] = params.get('материал стен')
    record.update(building_measurements(params))
    separate = params.get('отдельный вход')
    if separate and separate.casefold() in ('есть', 'да', 'нет'):
        record['has_separate_entrance'] = separate.casefold() != 'нет'
    if params.get('тип здания', '').casefold() == 'отдельно стоящее здание':
        record['object_form'] = 'building'
    # Берём метку этой карточки, а не центр карты города.
    for pin in markers["item-map-wrapper"]:
        if pin.get("data-item-id", external_id) != external_id:
            continue
        try:
            lat, lon = float(pin["data-map-lat"]), float(pin["data-map-lon"])
        except (KeyError, ValueError):
            continue
        if -90 <= lat <= 90 and -180 <= lon <= 180:
            record.update(latitude=lat, longitude=lon)
            break
    price, vat_price = _read_price(markers)
    record.update(price)
    from .collection_quality import price_state
    record["_price_state"] = price_state(record, vat_price)
    record["_layout"] = {key: bool(markers[key]) for key in
                         ("item-view/title-info","item-view/item-params","item-view/item-price")}
    apply_vat(record, ((key, params[key]) for key in ("ндс", "налог", "налогообложение") if key in params),
              vat_price)
    normalize_listing(record, land_params=params if is_land else None)
    if not record["area_m2"] or not isfinite(record["area_m2"]):
        raise SourceError("В карточке отсутствует площадь с поддерживаемой единицей.")
    _classify_offer(record, params)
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
    if response.status_code in (404, 410) and expired_page(response.text):
        return response.text
    if response.status_code != 200:
        raise SourceError(f"{label}: HTTP {response.status_code}.")
    return response.text


def browser_storage_state():
    configured = os.getenv('REMA_AVITO_STORAGE_STATE')
    path = PROJECT_ROOT / configured if configured else PROJECT_ROOT / 'config' / SESSION_FILE
    if not configured and not path.is_file():
        path = PROJECT_ROOT / 'config/avito-firefox-cookies.json'
    return path if path.is_file() else None


def _navigate(page, url, *, before_navigation=None):
    """Один повтор временного сбоя. Все попытки соблюдают интервал службы."""
    from playwright.sync_api import Error

    for attempt in range(2):
        if before_navigation:
            before_navigation()
        try:
            response = page.goto(url, wait_until="commit", timeout=HTTP_TIMEOUT * 1000)
        except Error as error:
            if page.is_closed() or not transient_navigation_error(error):
                raise
            reason = "временная ошибка сети или таймаут"
        else:
            if response is None or response.status not in TEMPORARY_HTTP:
                return response
            if retry_after_seconds(response.headers):
                raise _browser_limit(response.status, response.headers, service=before_navigation is not None)
            reason = f"HTTP {response.status}"
        if attempt:
            if before_navigation is None:
                raise SourceError(f"Авито: {reason} после двух попыток.")
            raise SourcePaused(f"Авито: {reason} после двух попыток. Сбор приостановлен.")
        print(f"[avito] {reason}. Повторю переход один раз.", flush=True)
        page.wait_for_timeout(2000)


@contextmanager
def _open_browser(*, headless=False, service=False):
    attempts = _check_browser_pause(service=service)
    interval = SERVICE_PAGE_INTERVAL * (1 + min(attempts, 2))
    if service and attempts:
        print(f"[avito] После ограничения доступа интервал переходов увеличен до {interval} с.", flush=True)
    try:
        from playwright.sync_api import Error, TimeoutError, sync_playwright
    except ImportError as error:
        raise SourceError(r"Для запуска Chromium установите зависимости через scripts\install_media.bat.") from error

    try:
        with sync_playwright() as playwright:
            background_desktop = headless and service and windows_service_session()
            if background_desktop:
                print("[avito] Обычный Chromium в фоновом сеансе Windows.", flush=True)
            browser = playwright.chromium.launch(headless=headless and not background_desktop)
            try:
                context_options = dict(locale="ru-RU")
                state = browser_storage_state()
                if state is not None:
                    context_options['storage_state'] = str(state)
                context = browser.new_context(**context_options)
                page = context.new_page()
                next_navigation = 0.0

                def before_navigation():
                    nonlocal next_navigation
                    remaining = next_navigation - time.monotonic()
                    if remaining > 0:
                        time.sleep(remaining)
                    next_navigation = time.monotonic() + interval

                def load(url, selector):
                    with measurements.time("http"):
                        response = _navigate(page, url, before_navigation=before_navigation if service else None)
                        status = response.status if response else None
                        if headless and status in BROWSER_CHECK_STATUSES:
                            ip_problem = False
                            try:
                                page.wait_for_load_state("domcontentloaded", timeout=3000)
                                ip_problem = "проблема с ip" in " ".join(page.title().casefold().split())
                            except Error:
                                pass
                            raise _browser_limit(status, response.headers, service=service, ip_problem=ip_problem)
                        if status is not None and status >= 400 and status not in BROWSER_CHECK_STATUSES and status not in (404, 410):
                            raise SourceError(f"Авито: HTTP {status}.")
                        try:
                            if selector == DETAIL_TITLE:
                                page.wait_for_function("""selector => Boolean(document.querySelector(selector)) ||
                                    (document.body?.innerText || '').toLowerCase().includes('объявление истекло')""",
                                    arg=selector, timeout=HTTP_TIMEOUT * 1000)
                            else:
                                page.wait_for_selector(selector, state="attached", timeout=HTTP_TIMEOUT * 1000)
                        except TimeoutError as error:
                            if headless:
                                _check_browser_timeout(page, status, selector, service=service)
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
                        html = page.content()
                        if selector == DETAIL_TITLE and status in BROWSER_CHECK_STATUSES and expired_page(html):
                            raise AvitoRateLimited(f"Авито: HTTP {status}. Снятие объявления не подтверждено.")
                        return html, page.url

                yield load, page
            finally:
                # Сбой закрытия уже отключённого браузера не должен скрыть причину паузы.
                with suppress(Error):
                    browser.close()
    except Error as error:
        reason = str(error).splitlines()[0] if str(error) else type(error).__name__
        if service and ("has been closed" in reason or "Target closed" in reason):
            raise SourcePaused("Соединение с Chromium закрыто. Сбор Авито отложен.") from error
        raise SourceError(f"Ошибка Chromium при сборе Авито: {reason}. "
                          r"Проверьте графическую сессию и установку scripts\install_media.bat.") from error


def _page_url(url, page):
    parts = urlsplit(url)
    query = [(key, value) for key, value in parse_qsl(parts.query, keep_blank_values=True) if key != "p"]
    if page > 1:
        query.append(("p", page))
    return parts._replace(query=urlencode(query)).geturl()


def _live_cards(load_page, url, pages, *, kind="commercial", active=None, signals=None):
    seen = set()
    url = _url(url, kind=kind)
    for page in listing_pages(pages):
        page_url = _page_url(url, page)
        html, final_url = load_page(page_url, CATALOG_READY)
        final_url = _url(final_url, kind=kind)
        if page == 1:
            url = final_url
        soup = BeautifulSoup(html, "html.parser")
        links = soup.select(CATALOG_LINK)
        if not links and not soup.select_one(CATALOG_EMPTY):
            raise SourceError(f"Страница {page}: карточки и признак пустой выдачи отсутствуют.")
        fresh = []
        published = {}
        for link in links:
            try:
                external_id, detail_url = _card_url(link["href"], final_url, kind)
            except SourceError:
                continue  # В выдаче могут быть рекомендации из других разделов.
            if external_id in seen:
                continue
            seen.add(external_id)
            if active or signals:
                from .catalog_time import catalog_info
                card = link.find_parent(attrs={"data-marker":"item"})
                if card:
                    published[external_id], _ = catalog_info(card)
                if card and signals:
                    summary = [link.get_text(" ",strip=True)]
                    for part in card.select('[data-marker*="price"], [itemprop="price"], [data-marker*="description"]'):
                        summary.append(part.get("content") or part.get_text(" ",strip=True))
                    signals.observe(external_id,kind,detail_url," ".join(summary),
                                    [img.get("src") for img in card.select("img")])
            fresh.append((external_id, detail_url))
        if links and not fresh:
            raise SourceError(f"Страница {page}: отсутствуют новые карточки нужного раздела.")
        if active or signals:
            from .collection_plan import page_order
            fresh = page_order(fresh, active or (), signals, published)
        yield from fresh
        if not links or not soup.select_one(f'a[rel="next"], a[data-marker="pagination-button/nextPage"], '
                               f'a[data-marker="pagination-button/page({page + 1})"]'):
            break
        if pages is None or page < pages:
            time.sleep(1)


def _records(load_page, args, operation, *, kind="commercial", live_blocked=False, progress=None, review=None):
    prefix = "REMA_AVITO_LAND" if kind == "land" else "REMA_AVITO"
    url_var = f"{prefix}_{operation.upper()}_URL"
    directory_var = f"{prefix}_{operation.upper()}_HTML_DIR"
    url, directory = os.getenv(url_var), os.getenv(directory_var)
    if getattr(args, "full", False) and (not url or directory):
        raise SourceError(f"Для полного сбора задайте {url_var} и уберите {directory_var}.")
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
        active = review.active(kind, operation) if review else {}
        signals = getattr(args,"catalog_signals",None)
        cards = _live_cards(load_page, url, args.pages, kind=kind, active=active,
                            **({"signals":signals} if signals else {}))

    seen = set()
    catalog_ids = set()
    ordered = (review.ordered(cards,active,lambda link: _card_url(link,kind=kind))
               if review and not directory else ((i,url,False) for i,url in cards))
    for identifier, detail_url, queued in ordered:
        try:
            if detail_url:
                if not queued:
                    catalog_ids.add(identifier)
                if identifier in seen:
                    continue
                if progress and not (signals and identifier in signals.changed) and progress.should_skip(identifier):
                    continue
                html, final_url = load_page(detail_url, DETAIL_TITLE)
                if _card_url(final_url, kind=kind)[0] != identifier:
                    raise SourceError("Браузер открыл другую карточку.")
                try:
                    record = _detail(html, operation, final_url, kind=kind)
                except SourceError as error:
                    if getattr(args,"page_samples",None) and not isinstance(error,SourcePaused):
                        args.page_samples.observe(html,kind,operation,None,error)
                    raise
                if getattr(args,"page_samples",None):
                    args.page_samples.observe(html,kind,operation,record)
            else:
                observed = datetime.fromtimestamp(identifier.stat().st_mtime).astimezone()
                record = _detail(identifier.read_text(encoding="utf-8-sig"), operation, kind=kind, checked_at=observed)
                record['archive_snapshot'] = True
        except SourcePaused:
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
    if review and not directory:
        review.complete(kind, operation, active, catalog_ids)
    if failures:
        raise SourceError(f"Ошибки разбора или загрузки карточек: {failures}.")


def _check_missing(load, identifier, saved_url, kind, operation):
    if not isinstance(saved_url, str) or not saved_url.startswith("https://"):
        raise SourceError("Нет проверенной ссылки Авито.")
    expected, url = _card_url(saved_url, kind=kind)
    if expected != identifier:
        raise SourceError("ID в сохранённой ссылке Авито не совпадает с объявлением.")
    _check_browser_pause(service=True)
    html, final_url = load(url, DETAIL_TITLE)
    soup = BeautifulSoup(html, "html.parser")
    if _verified_card_url(soup, final_url, kind, ())[0] != identifier:
        raise SourceError("Вместо запрошенной карточки Авито открылась другая страница.")
    title = soup.title.get_text(" ", strip=True).casefold() if soup.title else ""
    if (soup.select_one('iframe[src*="captcha"], [data-marker*="captcha"]')
            or any(t in title for t in ("проверка браузера", "доступ ограничен", "captcha", "проблема с ip"))):
        raise AvitoRateLimited("Авито запросил проверку доступа. Снятие не подтверждено.")
    return _expired_card(soup)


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
    apply_vat(record, ((key, item[key]) for key in ("has_nds", "vatIncluded", "vatType", "ндс") if key in item))
    normalize_listing(record)
    if not record["area_m2"] or not isfinite(record["area_m2"]):
        raise SourceError("Отсутствует площадь с поддерживаемой единицей.")
    _classify_offer(record, {})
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


def collect(args, _db, *, progress=None):
    if json_source := getattr(args, "avito_json", None):
        yield from _collect_json(args, json_source)
        return
    errors = []
    live_blocked = False
    seen = set()
    review = ListingReview(args, _db)
    with ExitStack() as stack:
        page = None
        if getattr(args, "avito_browser", False):
            browser_load = None

            def load_page(url, selector):
                nonlocal browser_load, page
                if browser_load is None:
                    browser_load, page = stack.enter_context(_open_browser(
                        headless=getattr(args, "headless", False), service=getattr(args, "service", False)))
                return browser_load(url, selector)
        else:
            session = stack.enter_context(requests.Session())
            session.headers.update({"User-Agent": USER_AGENT, "Accept-Language": "ru-RU,ru;q=0.9"})

            def load_page(url, _selector):
                return _get(session, url), url

        for kind, operation in collection_sections(args, progress):
            try:
                for record in _records(load_page, args, operation, kind=kind, live_blocked=live_blocked,
                                       progress=progress, review=review):
                    external_id = record["external_id"]
                    if external_id not in seen:
                        seen.add(external_id)
                        if page is not None and not record.get("archive_snapshot") and record['check_status'] == STATUS_FOUND:
                            if _db is not None or getattr(args, "full", False):
                                record["_screenshot_page"] = page
                            else:
                                try:
                                    capture_browser_media(page, PROJECT_ROOT / (getattr(args, "media_dir", None) or "media"), "avito", record)
                                except MediaError as error:
                                    print(f"[avito/{external_id}] {error}", flush=True)
                                    errors.append(f"{external_id}: {error}")
                        elif _db is not None and record.get('avito_photo_urls'):
                            # CLI дождётся решения БД о свежести снимка перед заменой фото.
                            record["_avito_photos_only"] = True
                        elif record.get('avito_photo_urls'):
                            try:
                                capture_avito_photos(None, PROJECT_ROOT / (getattr(args, 'media_dir', None) or 'media'), record)
                            except MediaError as error:
                                print(f'[avito/{external_id}] {error}', flush=True)
                                errors.append(f'{external_id}: {error}')
                        yield record
            except AvitoRateLimited as error:
                if error.planned and not errors:
                    raise
                live_blocked = True
                errors.append(f"{kind}/{operation}: {error}")
                if progress:
                    break  # Полный обход службы не смешивается с импортом файлов.
            except SourcePaused:
                raise
            except SourceError as error:
                errors.append(f"{kind}/{operation}: {error}")
        if not errors and not live_blocked and getattr(args, "avito_browser", False):
            yield from review.check_missing(PROJECT_ROOT, "avito", SOURCE_NAME, partial(_check_missing, load_page))
    if live_blocked:
        raise AvitoRateLimited(" | ".join(errors))
    if errors:
        raise SourceError(" | ".join(errors))
    if getattr(args, "service", False) and page is not None and (seen or (progress and progress.skipped)):
        clear_browser_pause()
