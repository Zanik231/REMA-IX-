"""Единый файловый архив скриншотов и фотографий площадок."""
import io
import hashlib
import time
import json
import shutil
import stat
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, closing, contextmanager, suppress
from datetime import timezone
from pathlib import Path, PurePosixPath
from tempfile import TemporaryDirectory
from threading import Event
from threading import Lock
from urllib.parse import urljoin, urlsplit

import requests

from . import ru09
from .browser_retry import retry_after_seconds
from .cian_network import network_guard
from . import photo_queue
from .records import HTTP_TIMEOUT, RU09_SOURCE, USER_AGENT, TOMSK_TIMEZONE, SourceError, SourcePaused, now_dt, price_terms
from .media_store import listing_folder, read_manifest, write_manifest, store_screenshot, preserve_file, publish_file
from .media_store import normalize_listing as normalize_media_listing

WIDTH, HEIGHT = 1024, 768
PHOTO_LIMIT = 10
PHOTO_NAMES = tuple(f"photo-{i:02d}.webp" for i in range(1, PHOTO_LIMIT + 1))
PHOTO_SIZE_LIMIT = 20 * 1024 * 1024
CIAN_SCREENSHOT_FORMAT = 'cian-print-v3'
AVITO_SCREENSHOT_FORMAT = 'avito-card-v2'
GALLERY = "#realty_gallery_images"
TITLE = "td.tableh1 h3"


class MediaError(Exception):
    pass


class CardUnavailable(MediaError):
    pass


class PhotoAccessError(MediaError):
    def __init__(self, status, delay):
        super().__init__(f"Фотография недоступна (HTTP {status})")
        self.delay = delay


def _nonempty(path, *, follow_symlinks=True):
    try:
        info = path.stat(follow_symlinks=follow_symlinks)
    except FileNotFoundError:
        return False
    return stat.S_ISREG(info.st_mode) and info.st_size > 0


def _cached_photos(folder, manifest, source, identifier):
    """Индекс по ссылке оригинала. Позиция фотографии в галерее может измениться."""
    photos = manifest.get("photos")
    if (not isinstance(photos, list) or manifest.get("source", source) != source
            or str(manifest.get("external_id", identifier)) != str(identifier)):
        return {}
    cached = {}
    for item in photos:
        if not isinstance(item, dict) or item.get("file") not in PHOTO_NAMES:
            continue
        url = item.get("original_url", item.get("url")) if source == "ru09" else item.get("url")
        path = folder / item["file"]
        if isinstance(url, str) and url and _nonempty(path, follow_symlinks=False):
            cached[url] = item
    return cached


def _ru09_photos_ready(folder, manifest, record):
    photos = manifest.get("photos", [])
    if not manifest.get("photos_complete") or not isinstance(photos, list) or len(photos) > PHOTO_LIMIT:
        return False
    current = _record_photo_urls(record)
    if current and len(current) != len(photos):
        return False
    for number, item in enumerate(photos, 1):
        filename = f"photo-{number:02d}.webp"
        if not isinstance(item, dict) or item.get("file") != filename or not _nonempty(folder / filename):
            return False
        if current and current[number - 1] != item.get("original_url", item.get("url")):
            return False
    return True


def _snapshot_base(name):
    """При повторной съёмке той же цены store_screenshot добавляет время захвата."""
    stem, marker, stamp = name.removesuffix(".png").rpartition("-capture-")
    if marker and len(stamp) == 20 and stamp.isascii() and stamp.isdecimal() and name.endswith(".png"):
        return stem + ".png"
    return name


def _current_screenshot_ready(folder, manifest, name):
    current = manifest.get("current_snapshot")
    # В history могут одновременно лежать версии из БД и пробных запусков.
    # Проверяем именно опубликованный снимок, включая повторную съёмку.
    return (isinstance(current, str) and _snapshot_base(current) == f"history/{name}"
            and _nonempty(folder / current) and _nonempty(folder / "screenshot.png"))


def _screenshot_name(folder, record, price_version=None):
    if price_version is not None:
        recorded_at, history_id = price_version
        timestamp = recorded_at.astimezone(timezone.utc).strftime("%Y%m%d%H%M%S%f")
        return f"screenshot-price-{timestamp}-{history_id:019d}.png"
    terms = price_terms(record)
    if terms is None:
        return "screenshot.png"
    # В режиме без БД сравниваем с последней успешно снятой ценой.
    digest = hashlib.sha256(json.dumps(terms[0]).encode()).hexdigest()[:16]
    previous = max((_snapshot_base(path.name) for directory in (folder, folder / "history")
                    for path in directory.glob("screenshot-price-*-local-*.png")), default="")
    if previous.endswith(f"-local-{digest}.png"):
        return previous
    timestamp = record["checked_at"].astimezone(timezone.utc).strftime("%Y%m%d%H%M%S%f")
    return f"screenshot-price-{timestamp}-local-{digest}.png"


def capture_browser_listing(page, root, source, record, price_version=None):
    """Сохранить открытую карточку для текущей версии цены."""
    from playwright.sync_api import Error

    identifier = str(record["external_id"])
    if source not in ("avito", "cian") or not (identifier.isascii() and identifier.isdecimal()
                                                and len(identifier) <= 100):
        raise MediaError("Некорректная площадка или ID для скриншота.")
    folder = listing_folder(root, source, identifier)
    expected = urlsplit(record["url"])
    def same_card():
        actual = urlsplit(page.url)
        return (actual.hostname, actual.path.rstrip("/")) == (expected.hostname, expected.path.rstrip("/"))

    try:
        if folder.is_dir() and any(path.name != 'screenshot.png' for path in folder.glob('*.png')):
            normalize_media_listing(root, source, identifier)
        name = _screenshot_name(folder, record, price_version)
        manifest = read_manifest(folder)
        if not same_card():
            raise MediaError("В браузере открыта другая страница.")
        if source == 'cian':
            from .cian_auth import authenticated_html
            if not authenticated_html(page.content()):
                raise MediaError('Циан: вход в аккаунт не подтверждён; гостевой скриншот не сохранён. '
                                 'Повторите запуск с --cian-login и войдите в Chromium.')
        date_label = _cian_print_date(page) if source == "cian" else record.get('source_date')
        expected_format = CIAN_SCREENSHOT_FORMAT if source == 'cian' else AVITO_SCREENSHOT_FORMAT
        if (manifest.get('screenshot_format') == expected_format
                and (source != 'cian' or manifest.get('authenticated') is True)
                and manifest.get('source_date') == date_label
                and _current_screenshot_ready(folder, manifest, name)):
            return False
        folder.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(dir=folder) as tmp:
            image = Path(tmp) / "screenshot.png"
            if source == "cian":
                _save_cian_print_screenshot(page, image, date_label)
            else:
                _save_avito_screenshot(page, image, date_label)
            if not same_card():
                raise MediaError("Страница изменилась во время съёмки.")
            if source == 'cian' and not authenticated_html(page.content()):
                raise MediaError('Циан: авторизация потеряна во время съёмки; гостевой снимок не сохранён.')
            store_screenshot(folder, image, name, source, record, format_name=expected_format,
                             price_version=price_version, source_date=date_label,
                             authenticated=True if source == 'cian' else None)
            return True
    except (OSError, Error) as error:
        raise MediaError(f"Не удалось сохранить скриншот: {error}") from error


def _save_avito_screenshot(page, path, date_label):
    captured = now_dt().astimezone(TOMSK_TIMEZONE).strftime('%d.%m.%Y, %H:%M')
    source_date = 'Дата на Авито: ' + date_label if date_label else 'Дата на Авито не указана'
    header = f'Авито · {source_date} · Снимок сохранён: {captured} (Томск, UTC+7)'
    style = ('body::before { content: ' + json.dumps(header, ensure_ascii=False) +
             '; display:block !important; color:#000 !important; background:#fff !important; '
             'font:16px/20px sans-serif !important; padding:12px !important; '
             'position:absolute !important; top:var(--rema-header-top,0px) !important; '
             'left:0 !important; right:0 !important; height:20px !important; '
             'z-index:2147483647 !important; box-sizing:content-box !important; } '
             'body { position:relative !important; }')
    try:
        bounds = page.evaluate(_AVITO_SCREENSHOT_BOUNDS, style)
        options = dict(clip=bounds) if isinstance(bounds, dict) else {}
        page.screenshot(path=str(path), full_page=True, animations='disabled', timeout=20000, style=style, **options)
    finally:
        page.evaluate("""() => {
            document.getElementById('rema-avito-capture-style')?.remove();
            document.querySelectorAll('[data-rema-hide-fixed]').forEach(el => el.removeAttribute('data-rema-hide-fixed'));
        }""")


_AVITO_SCREENSHOT_BOUNDS = r"""style => {
    const sheet = document.createElement('style');
    sheet.id = 'rema-avito-capture-style';
    sheet.textContent = style;
    document.head.append(sheet);
    // Floating account widgets can contain private messages. Keep them out of
    // archived public listing screenshots and restore them after the capture.
    for (const el of document.querySelectorAll('body *')) {
        if (['fixed', 'sticky'].includes(getComputedStyle(el).position))
            el.setAttribute('data-rema-hide-fixed', '');
    }
    sheet.textContent += '[data-rema-hide-fixed] { visibility:hidden !important; }';
    const nodes = [...document.querySelectorAll(
        '[data-marker="item-view/title-info"], h1[itemprop="name"], '
        + '[data-marker="item-view/main-gallery"], [data-marker="item-view/item-params"], '
        + '[data-marker="item-view/item-description"], [data-marker="item-view/item-date"], '
        + '[data-marker="item-view/item-price"], [data-marker="item-view/item-address"], #item-view-address')]
        .filter(el => { const r=el.getBoundingClientRect();
            return r.width>0 && r.height>0 && getComputedStyle(el).visibility !== 'hidden'; });
    if (!nodes.length) return null;
    const rects = nodes.map(el => el.getBoundingClientRect());
    const top = Math.min(...rects.map(r => r.top + scrollY));
    const bottom = Math.max(...rects.map(r => r.bottom + scrollY));
    const y = Math.max(0, Math.floor(top) - 48);
    const headerTop = y - (document.body.getBoundingClientRect().top + scrollY);
    sheet.textContent += `body { --rema-header-top:${headerTop}px; }`;
    return {x:0,y,width:document.documentElement.clientWidth,height:Math.ceil(bottom) - y + 12};
}"""


def _cian_print_date(page):
    """Читать именно подписанную дату из карточки, без подстановки даты сбора."""
    label = page.locator('#frontend-offer-card').evaluate("""card => {
        const prefixes = ['Обновлено:', 'Добавлено:', 'Опубликовано:',
                          'Дата публикации:', 'Дата обновления:'];
        const matches = el => !['SCRIPT', 'STYLE'].includes(el.tagName) &&
            prefixes.some(prefix => el.textContent.trim().startsWith(prefix)) &&
            el.textContent.trim().length <= 160;
        const node = [...card.querySelectorAll('*')].find(el =>
            matches(el) && ![...el.children].some(matches));
        return node ? node.textContent.trim() : null;
    }""")
    if not isinstance(label, str) or not label.strip():
        raise MediaError("На карточке Циана не найдена подписанная дата публикации/обновления; "
                         "печатный снимок не сохранён.")
    return " ".join(label.split())


def _save_cian_print_screenshot(page, path, date_label):
    # Печатные стили сайта, как при Ctrl+P. Дублируем точную строку сайта
    # вверху снимка, поскольку print CSS может скрывать исходный блок даты.
    captured = now_dt().astimezone(TOMSK_TIMEZONE).strftime('%d.%m.%Y, %H:%M')
    header = f"Циан · {date_label} · Снимок сохранён: {captured} (Томск, UTC+7)"
    style = ('body::before { content: ' + json.dumps(header, ensure_ascii=False) +
             '; display: block !important; visibility: visible !important; '
             'color: #000 !important; background: #fff !important; '
             'font: 16px/20px sans-serif !important; padding: 12px !important; '
             'position: absolute !important; top: var(--rema-header-top, 0px) !important; '
             'left: 0 !important; right: 0 !important; height: 20px !important; '
             'z-index: 2147483647 !important; '
             'box-sizing: content-box !important; white-space: nowrap !important; } '
             'html, body { margin: 0 !important; } '
             'body { position: relative !important; padding-top: 44px !important; }')
    try:
        page.emulate_media(media="print")
        bounds = page.evaluate(_CIAN_PRINT_BOUNDS, style)
        options = dict(clip=bounds) if isinstance(bounds, dict) else {}
        page.screenshot(path=str(path), full_page=True, animations="disabled", timeout=20000, style=style, **options)
    finally:
        try:
            page.evaluate("document.getElementById('rema-cian-print-style')?.remove()")
        finally:
            page.emulate_media(media="screen")


_CIAN_PRINT_BOUNDS = r"""style => {
    const sheet = document.createElement('style');
    sheet.id = 'rema-cian-print-style';
    sheet.textContent = style;
    document.head.append(sheet);
    const visible = el => {
        const css = getComputedStyle(el);
        return css.visibility === 'visible' && css.display !== 'none' && css.opacity !== '0';
    };
    const headings = [...document.querySelectorAll(
        'h1,h2,h3,h4,h5,h6,span,div,[role="heading"]')];
    const sections = headings.filter(el => visible(el) && el.getClientRects().length &&
        /^(?:Похожие объявления|Напишите автору|Написать автору|Позвоните автору)\s*$/i.test(el.textContent.trim()));
    const pageBottom = Math.max(document.documentElement.scrollHeight, document.body.scrollHeight);
    const bottom = Math.min(pageBottom, ...sections.map(el => el.getBoundingClientRect().top + scrollY));
    // Range даёт начало видимого текста, без отступов его контейнера.
    // SVG и изображения учитываем отдельно, чтобы сохранить логотип над текстом.
    let top = bottom;
    const consider = rect => {
        const y = rect.top + scrollY;
        if (rect.width > 0 && rect.height > 0 && y >= 0 && y < bottom) top = Math.min(top, y);
    };
    const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
    while (walker.nextNode()) {
        const node = walker.currentNode;
        if (!node.textContent.trim() || node.parentElement.closest('script,style,noscript') ||
            !visible(node.parentElement)) continue;
        const range = document.createRange();
        range.selectNodeContents(node);
        for (const rect of range.getClientRects()) consider(rect);
    }
    for (const el of document.querySelectorAll('img,svg,canvas')) {
        if (visible(el)) consider(el.getBoundingClientRect());
    }
    const y = Math.max(0, Math.floor(top) - 44);
    const headerTop = y - (document.body.getBoundingClientRect().top + scrollY);
    sheet.textContent += `body { --rema-header-top: ${headerTop}px; }`;
    if (bottom <= top) return null;
    return {x: 0, y, width: document.documentElement.clientWidth, height: Math.floor(bottom) - y};
}"""


def capture_browser_media(page, root, source, record, price_version=None):
    """Фото и скриншот независимы: сбой одного не отменяет сохранение другого."""
    errors, saved = [], False
    if source == "cian":
        try:
            saved = capture_cian_photos(page, root, record)
        except MediaError as error:
            errors.append(str(error))
    elif source == 'avito':
        try:
            saved = capture_avito_photos(page, root, record)
        except MediaError as error:
            errors.append(str(error))
    try:
        saved = capture_browser_listing(page, root, source, record, price_version) or saved
    except MediaError as error:
        errors.append(str(error))
    if errors:
        raise MediaError(" | ".join(errors))
    return saved


def _cian_photo_url(value):
    if not isinstance(value, str):
        return None
    try:
        parts = urlsplit(value)
        host = parts.hostname or ""
        if (parts.scheme == "https" and
                (host == "cdn-cian.ru" or host.endswith(".cdn-cian.ru") or
                 host == "cian.ru" or host.endswith(".cian.ru")) and
                not parts.username and not parts.password and parts.port in (None, 443)):
            return parts._replace(fragment="").geturl()
    except (TypeError, ValueError):
        pass
    return None


def _avito_photo_url(value):
    if not isinstance(value, str):
        return None
    try:
        parts = urlsplit('https:' + value if value.startswith('//') else value)
        host = parts.hostname or ''
        if (parts.scheme == 'https' and (host == 'img.avito.st' or host.endswith('.img.avito.st'))
                and not parts.username and not parts.password and parts.port in (None, 443)
                and parts.path.startswith('/image/')):
            return parts._replace(fragment='').geturl()
    except (TypeError, ValueError):
        pass
    return None


def capture_cian_photos(page, root, record):
    return _capture_source_photos(page, root, record, 'cian')


def capture_avito_photos(page, root, record):
    return _capture_source_photos(page, root, record, 'avito')


def _capture_source_photos(page, root, record, source):
    label = 'Циана' if source == 'cian' else 'Авито'
    identifier = str(record["external_id"])
    if not (identifier.isascii() and identifier.isdecimal() and len(identifier) <= 100):
        raise MediaError(f"Некорректный ID {label} для сохранения фотографий.")
    expected = urlsplit(record["url"])
    if page is not None:
        actual = urlsplit(page.url)
        if (actual.hostname, actual.path.rstrip("/")) != (expected.hostname, expected.path.rstrip("/")):
            raise MediaError(f"В браузере открыта другая карточка {label}; фотографии не сохранены.")
    else:
        host = expected.hostname or ''
        valid = ((host == 'cian.ru' or host.endswith('.cian.ru'))
                 and expected.path.strip('/').rsplit('/', 1)[-1] == identifier) if source == 'cian' else (
                 host in ('avito.ru', 'www.avito.ru') and expected.path.rstrip('/').endswith('_' + identifier))
        if expected.scheme != 'https' or expected.username or expected.password or not valid:
            raise MediaError(f'Некорректная ссылка сохранённой карточки {label}.')
    validate = _cian_photo_url if source == 'cian' else _avito_photo_url
    urls = list(dict.fromkeys(url for value in record.get(source + '_photo_urls', [])
                             if (url := validate(value))))[:PHOTO_LIMIT]
    if not urls:
        if source == 'avito' and record.get('avito_expected_photos', 0):
            raise MediaError('Авито: в карточке есть фотографии, но их адреса не получены.')
        return False
    folder = listing_folder(root, source, identifier)
    expected_count = len(urls)
    if source == "avito" and type(record.get("avito_expected_photos")) is int:
        expected_count = min(PHOTO_LIMIT, max(expected_count, record["avito_expected_photos"]))
    try:
        changed, errors = _sync_gallery(page, folder, record, source, urls, expected_count,
                                        actual.geturl() if page is not None else None)
    except OSError as error:
        raise MediaError(f"Не удалось сохранить фотографии {label}: {error}") from error
    if errors:
        numbers = ", ".join(str(PHOTO_NAMES.index(item["file"]) + 1) for item in errors)
        raise MediaError(f"Не удалось сохранить фото {label} № {numbers}. "
                         "Недостающие файлы будут повторены при следующем сборе.")
    if len(urls) < expected_count:
        raise MediaError(f"Авито: получено ссылок на фото {len(urls)} из {expected_count}. "
                         "Галерея будет проверена при следующем сборе.")
    return changed


def _sync_gallery(page, folder, record, source, urls, expected_count, original_page):
    identifier = record["external_id"]
    manifest = read_manifest(folder)
    cached = _cached_photos(folder, manifest, source, identifier)
    wanted = dict(zip(PHOTO_NAMES, urls))
    ready = {name for name, url in wanted.items() if cached.get(url, {}).get("file") == name}
    staged, errors = {}, []
    origin = record.get("_photo_urls_source", "live_card")

    def save_index():
        nonlocal manifest
        photos = [dict(file=name, url=url) for name, url in wanted.items() if name in ready]
        updates = dict(url=record["url"], photos=photos, expected_photos=expected_count,
                       photos_complete=len(photos) == expected_count,
                       photo_errors=list(errors), photo_urls_source=origin)
        if any(manifest.get(key) != value for key, value in updates.items()):
            manifest = write_manifest(folder, source, identifier, **updates)
        if errors:
            photo_queue.enqueue(folder, source, identifier)

    def publish():
        if page is not None and page.url != original_page:
            raise MediaError("Страница изменилась во время загрузки фотографий.")
        # При сбое замены старый индекс не должен связывать новый файл со старой ссылкой.
        if any((folder / name).is_file() for name in staged):
            save_index()
        for name, path in staged.items():
            target = folder / name
            try:
                if target.is_file() and not target.is_symlink():
                    preserve_file(target, folder / "history", "previous-" + name)
                publish_file(path, target)
                ready.add(name)
            except OSError as error:
                errors.append(dict(file=name, url=wanted[name], reason=str(error)[:400]))
        save_index()

    if len(ready) == len(wanted):
        save_index()
        return False, errors

    folder.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=folder) as tmp, requests.Session() as session:
        session.headers.update({"User-Agent": USER_AGENT})
        if source == "cian":
            session._rema_network = network_guard(page)
        # Сначала готовим перестановки, пока все прежние файлы на месте.
        for name, url in wanted.items():
            if name not in ready and url in cached:
                staged[name] = shutil.copy2(folder / cached[url]["file"], Path(tmp) / name)
        paused = photo_queue.remaining(folder.parents[2], source)
        try:
            for name, url in wanted.items():
                if name in ready or name in staged:
                    continue
                if paused:
                    errors.append(dict(file=name, url=url, reason="Пауза загрузки фотографий"))
                    continue
                try:
                    path = Path(tmp) / name
                    with _download(session, url, record["url"]) as data:
                        _save_photo(data, path)
                    staged[name] = path
                except (MediaError, OSError, requests.RequestException) as error:
                    if isinstance(error, PhotoAccessError):
                        photo_queue.pause(folder.parents[2], source, error.delay)
                        paused = True
                    reason = str(error) or type(error).__name__
                    errors.append(dict(file=name, url=url, reason=reason.splitlines()[0][:400]))
                if page is not None and page.url != original_page:
                    raise MediaError("Страница изменилась во время загрузки фотографий.")
        except (SourcePaused, KeyboardInterrupt):
            try:
                pending = ready | staged.keys() | {item["file"] for item in errors}
                errors.extend(dict(file=name, url=url, reason="interrupted")
                              for name, url in wanted.items() if name not in pending)
                publish()
            except (OSError, MediaError) as error:
                print(f"[{source}/медиа] {identifier}: не удалось сохранить часть галереи: {error}", flush=True)
            raise
        publish()
    return bool(staged), errors


def _photo_urls(html, listing_url, external_id):
    gallery = ru09.make_soup(html).select_one(GALLERY)
    if gallery is None:
        return []
    urls = _gallery_urls(ru09.gallery_sources(gallery), listing_url, external_id)
    if not urls and gallery.select_one(".realty_detail_photo_div"):
        raise MediaError("Не удалось определить ссылки на фотографии галереи.")
    return urls


def _record_photo_urls(record):
    # Отсутствие галереи в ответе HTTP не доказывает удаление старых фото.
    sources = record.get("_ru09_gallery")
    if not sources:
        return []
    identifier = record["external_id"]
    return _gallery_urls(sources, ru09.RU09_DETAIL_URL.format(id=identifier), identifier, require_all=True)


def _gallery_urls(sources, listing_url, external_id, *, require_all=False):
    base = urlsplit(listing_url)
    urls = {}
    for source in sources:
        try:
            if not isinstance(source, str):
                raise ValueError
            src = urlsplit(urljoin(listing_url, source))
            path = PurePosixPath(src.path)
            name = path.name.removeprefix("thumb_")
            if ((src.scheme, src.netloc) != (base.scheme, base.netloc)
                    or path.parts[:4] != ("/", "img", "tomsk", "realty")
                    or path.parent.name != external_id or ".." in path.parts
                    or name in ("", ".", "..") or "\\" in src.path):
                raise ValueError
        except ValueError:
            # Неполная разметка в основном ответе не должна сокращать готовую галерею.
            if require_all:
                return []
            continue
        # ru09 использует тот же путь для оригинала, убирая префикс миниатюры.
        urls[src._replace(path=path.with_name(name).as_posix(), fragment="").geturl()] = None
        if len(urls) == PHOTO_LIMIT:
            break
    return list(urls)


def _download(session, url, listing_url):
    guard = network_guard(session)
    if guard:
        guard.check()
    with session.get(url, headers={"Referer": listing_url}, stream=True,
                     timeout=HTTP_TIMEOUT, allow_redirects=False) as response:
        if response.status_code in (403, 429) or (response.status_code == 503 and response.headers.get("Retry-After")):
            raise PhotoAccessError(response.status_code, retry_after_seconds(response.headers))
        if response.status_code != 200:
            raise MediaError(f"Фотография недоступна (HTTP {response.status_code}): {url}")
        data = io.BytesIO()
        start = time.monotonic()
        for chunk in response.iter_content(16 * 1024 if guard else 64 * 1024):
            if data.tell() + len(chunk) > PHOTO_SIZE_LIMIT:
                raise MediaError(f"Размер исходной фотографии превышает 20 МиБ: {url}")
            data.write(chunk)
            if guard:
                guard.pace_photo(start, data.tell())
        data.seek(0)
        return data


def _save_photo(data, path):
    from PIL import Image, ImageOps

    try:
        with Image.open(data) as source:
            photo = ImageOps.exif_transpose(source).convert("RGBA")
            photo.thumbnail((WIDTH, HEIGHT), Image.Resampling.LANCZOS)
            background = Image.new("RGB", photo.size, "white")
            background.paste(photo, mask=photo.getchannel("A"))
            background.save(path, format="WEBP", quality=72, method=6)
    except (Image.DecompressionBombError, ValueError, SyntaxError) as error:
        raise MediaError(f"Недопустимый размер или формат фотографии ({type(error).__name__}).") from error


def _download_ru09_photo(session, url, listing_url, path):
    """Вернуть метаданные сохранённого фото или None при отсутствии обеих версий."""
    try:
        with _download(session, url, listing_url) as data:
            _save_photo(data, path)
        return {"file": path.name, "url": url}
    except MediaError as error:
        if "HTTP 404" not in str(error) and "HTTP 410" not in str(error):
            raise
    parts = urlsplit(url)
    original = PurePosixPath(parts.path)
    thumbnail = parts._replace(path=original.with_name("thumb_" + original.name).as_posix()).geturl()
    try:
        with _download(session, thumbnail, listing_url) as data:
            _save_photo(data, path)
    except MediaError as error:
        if "HTTP 404" in str(error) or "HTTP 410" in str(error):
            return None
        raise
    return {"file": path.name, "url": thumbnail, "original_url": url, "fallback": "thumbnail_after_original_404"}


def _save_screenshot(page, path):
    from PIL import Image

    title = page.locator(TITLE).first
    title.wait_for(state="visible")
    card = title.locator("xpath=ancestor::td[contains(concat(' ', normalize-space(@class), ' '), ' text ')][1]")
    # The title, gallery, map and contact table are separate children of the content cell.
    card.evaluate("""cell => {
        const children = Array.from(cell.children);
        const first = children.findIndex(el => el.querySelector('td.tableh1 h3'));
        const related = children.findIndex((el, i) => i > first &&
            el.matches('.realty_head, [id^="realty_comments_block_"], .realtytableview'));
        const contentEnd = related < 0 ? children.length : related;
        children.forEach((el, i) => {
            if (i < first || i >= contentEnd) el.style.setProperty('display', 'none', 'important');
        });
        for (const other of cell.parentElement.cells) {
            if (other !== cell) other.style.setProperty('display', 'none', 'important');
        }
        for (const share of cell.querySelectorAll('.ya-share2')) {
            share.parentElement.style.setProperty('display', 'none', 'important');
        }
        for (const link of cell.querySelectorAll('a:has(img[src$="/share.gif"])')) {
            link.style.setProperty('display', 'none', 'important');
        }
        for (const img of cell.querySelectorAll('img[loading="lazy"]')) img.loading = 'eager';
        let header = cell.querySelector('[data-rema-source]');
        if (!header) {
            header = document.createElement('div');
            header.setAttribute('data-rema-source', 'ru09');
            header.textContent = 'RU09 · ' + location.href;
            header.style.cssText = 'display:block!important;background:white;color:black;padding:12px;font:14px Arial;';
            cell.prepend(header);
        }
    }""")
    page.wait_for_load_state("domcontentloaded", timeout=HTTP_TIMEOUT * 1000)
    map_view = card.locator("#map").first
    if map_view.is_visible() and map_view.locator('img.tile').count():
        map_view.scroll_into_view_if_needed()
        from playwright.sync_api import TimeoutError
        try:
            page.wait_for_function("""map => {
            const area = map.getBoundingClientRect();
            const tiles = [...map.querySelectorAll('img.tile')].filter(tile => {
                const box = tile.getBoundingClientRect();
                return box.width && box.height && box.left < area.right &&
                    box.right > area.left && box.top < area.bottom && box.bottom > area.top;
            });
            return tiles.length > 0 && tiles.every(tile => tile.complete && tile.naturalWidth > 0);
            }""", arg=map_view.element_handle(), timeout=5000)
        except TimeoutError:
            print('[ru09/медиа] Карта не загрузилась за 5 секунд; сохраняю видимую карточку.', flush=True)
    card.evaluate("""async cell => {
        await Promise.race([
            Promise.allSettled(Array.from(cell.querySelectorAll('img'), img => img.decode())),
            new Promise(resolve => setTimeout(resolve, 5000))
        ]);
    }""")
    clip = card.evaluate("""cell => {
        const boxes = Array.from(cell.children, el => el.getBoundingClientRect())
            .filter(r => r.width && r.height);
        const x = Math.floor(Math.min(...boxes.map(r => r.left)) + scrollX);
        const y = Math.floor(Math.min(...boxes.map(r => r.top)) + scrollY);
        return {x, y, width: Math.ceil(Math.max(...boxes.map(r => r.right)) + scrollX) - x,
                      height: Math.ceil(Math.max(...boxes.map(r => r.bottom)) + scrollY) - y};
    }""")
    scale = page.evaluate("window.devicePixelRatio")
    data = page.screenshot(full_page=True, animations="disabled",
                           style="#cookie-notify { visibility: hidden !important; }")
    with Image.open(io.BytesIO(data)) as page_image:
        x, y = clip["x"], clip["y"]
        bounds = (x, y, x + clip["width"], y + clip["height"])
        image = page_image.crop(tuple(round(edge * scale) for edge in bounds))
        image.convert('RGB').save(path, format='PNG', dpi=(150, 150), optimize=True)


def _save_print_screenshot(image, toolbar, path):
    from PIL import Image, ImageOps

    # Fit inside portrait A4 at 300 dpi without adding paper margins to the PNG.
    gap = 8
    toolbar_ratio = toolbar.height / toolbar.width
    max_width = min(2480, int((3508 - gap) / (image.height / image.width + toolbar_ratio)))
    content = ImageOps.contain(image.convert("RGB"), (max_width, 3508),
                              Image.Resampling.LANCZOS)
    header_height = max(1, round(content.width * toolbar_ratio))
    header = toolbar.convert("RGB").resize((content.width, header_height), Image.Resampling.LANCZOS)
    content_top = header_height + gap
    screenshot = Image.new("RGB", (content.width, content_top + content.height), "white")
    screenshot.paste(header, (0, 0))
    screenshot.paste(content, (0, content_top))
    screenshot.save(path, format="PNG", dpi=(300, 300), optimize=True)


@contextmanager
def open_archive(root):
    try:
        from PIL import Image
        from playwright.sync_api import Error as BrowserError, sync_playwright
    except ImportError as error:
        raise MediaError(r"Установите зависимости снимков: scripts\install_media.bat") from error

    with ExitStack() as stack, requests.Session() as session:
        playwright = browser = None
        launch_error = None

        def close_browser():
            if browser is not None:
                # После аварии соединение может оборваться и при закрытии.
                with suppress(BrowserError):
                    browser.close()

        def launch_page():
            nonlocal browser, playwright, launch_error
            if launch_error:
                raise MediaError(launch_error)
            close_browser()
            try:
                if playwright is None:
                    playwright = stack.enter_context(sync_playwright())
                    if not Path(playwright.chromium.executable_path).is_file():
                        launch_error = r"Не установлен Chromium. Выполните scripts\install_media.bat."
                        raise MediaError(launch_error)
                browser = playwright.chromium.launch(headless=True)
                return browser.new_page(viewport={'width': 1366, 'height': 900}, locale="ru-RU")
            except BrowserError as error:
                launch_error = f"Не запустился Chromium для снимков ru09.\n{error}"
                raise MediaError(launch_error) from error

        session.headers["User-Agent"] = USER_AGENT
        try:
            yield MediaArchive(root, None, session, (BrowserError, Image.DecompressionBombError),
                               restart_page=launch_page)
        finally:
            close_browser()


def _archive_folder(root, external_id):
    if not ru09.valid_id(external_id):
        raise MediaError("Ожидается числовой ID объявления ru09.")
    return listing_folder(root, 'ru09', external_id)


def _screenshot_to_capture(folder):
    path = folder / "screenshot.png"
    if not _nonempty(path):
        return path
    # Older releases saved only the 1024x768 browser viewport.
    from PIL import Image, UnidentifiedImageError

    try:
        with Image.open(path) as image:
            if image.size == (1024, 768) and "dpi" not in image.info:
                return path
    except (FileNotFoundError, UnidentifiedImageError):
        pass
    return None


def capture_saved_screenshots(config, root, workers, limit=None):
    import psycopg2

    try:
        with closing(psycopg2.connect(**config)) as conn, conn.cursor() as cur:
            conn.set_session(readonly=True)
            cur.execute("""
                SELECT s.external_obj_id
                FROM market_supply s JOIN source_platform sp USING (id_source)
                WHERE sp.name=%s
                ORDER BY s.is_active DESC, s.id_supply
            """, (RU09_SOURCE,))
            ids = [row[0] for row in cur.fetchall()]
    except (psycopg2.Error, UnicodeDecodeError) as error:
        print(f"[ru09/скрины] Ошибка чтения базы: {error}")
        return 2

    existing, pending, invalid = 0, [], 0
    for external_id in ids:
        try:
            path = _screenshot_to_capture(_archive_folder(root, external_id))
        except MediaError as error:
            print(f"[ru09/скрины] {external_id!r}: {error}")
            invalid += 1
            continue
        if path is None:
            existing += 1
        else:
            pending.append(external_id)
    if limit:
        pending = pending[:limit]
    print(f"[ru09/скрины] В БД: {len(ids)}, уже снято: {existing}, к съёмке: {len(pending)}.")
    stop = Event()

    def run(batch):
        saved = unavailable = errors = 0
        try:
            with open_archive(root) as archive:
                for index, external_id in enumerate(batch, 1):
                    if stop.is_set():
                        break
                    try:
                        if archive.capture_screenshot(ru09.new_record(external_id)):
                            saved += 1
                    except CardUnavailable as error:
                        unavailable += 1
                        print(f"[ru09/скрины] {external_id}: {error}")
                    except MediaError as error:
                        errors += 1
                        print(f"[ru09/скрины] {external_id}: {error}")
                    if index % 25 == 0:
                        print(f"[ru09/скрины] Поток проверил {index} карточек, новых скриншотов: {saved}.")
        except MediaError as error:
            print(f"[ru09/скрины] {error}")
            errors += len(batch) - saved - unavailable - errors
        return saved, unavailable, errors

    saved = unavailable = errors = 0
    if pending:
        workers = min(max(workers, 1), len(pending))
        with ThreadPoolExecutor(max_workers=workers) as pool:
            try:
                for count, gone, failed in pool.map(run, (pending[i::workers] for i in range(workers))):
                    saved += count
                    unavailable += gone
                    errors += failed
            except KeyboardInterrupt:
                stop.set()
                raise
    errors += invalid
    print(f"[ru09/скрины] Новых: {saved}, уже снято: {existing}, недоступно: {unavailable}, ошибок: {errors}.")
    return 6 if errors else 0


class MediaArchive:
    def __init__(self, root, page, session, capture_errors, *, restart_page=None):
        self.root = root
        self._page = page
        self.session = session
        self._restart_page = restart_page
        self.capture_errors = (*capture_errors, requests.RequestException, OSError, ValueError)

    @property
    def page(self):
        # При готовых снимках достаточно файлов архива и ссылок из основного сбора.
        if self._page is None and self._restart_page is not None:
            self._page = self._restart_page()
        return self._page

    def capture(self, record, *, price_version=None, refresh=False):
        """Сохраняет комплект или новый снимок для записи в истории цен."""
        external_id = record["external_id"]
        folder = _archive_folder(self.root, external_id)
        if folder.is_dir() and any(path.name != 'screenshot.png' for path in folder.glob('*.png')):
            normalize_media_listing(self.root, 'ru09', external_id)
        screenshot = _screenshot_name(folder, record, price_version)
        priced = screenshot != "screenshot.png"
        old_manifest = read_manifest(folder)
        reuse_screen = (not refresh and old_manifest.get("screenshot_format") == "ru09-card-v2"
                        and _current_screenshot_ready(folder, old_manifest, screenshot))
        if reuse_screen and _ru09_photos_ready(folder, old_manifest, record):
            return False
        try:
            folder.parent.mkdir(parents=True, exist_ok=True)
            with TemporaryDirectory(prefix=f".{external_id}-", dir=folder.parent) as temporary:
                staging = Path(temporary)
                self._capture_files(record, staging, None if reuse_screen else screenshot, verify_price=priced)
                staged_manifest = json.loads((staging / 'manifest.json').read_text(encoding='utf-8'))
                folder.mkdir(exist_ok=True)
                previous_photos = {item.get('file'): item.get('url') for item in old_manifest.get('photos') or [] if isinstance(item, dict)}
                photos = staged_manifest.get('photos') or []
                for item in photos:
                    name = item['file']
                    target = folder / name
                    if target.is_file() and previous_photos.get(name) != item.get('url'):
                        preserve_file(target, folder / 'history', 'previous-' + name)
                    publish_file(staging / name, target)
                active_photos = {item['file'] for item in photos}
                for target in folder.glob('photo-*.webp'):
                    if target.name not in active_photos:
                        preserve_file(target, folder / 'history', 'previous-' + target.name, move=True)
                if not reuse_screen:
                    store_screenshot(folder, staging / screenshot, screenshot, 'ru09', record,
                                     format_name='ru09-card-v2', price_version=price_version)
                failures = staged_manifest.get('photo_errors', [])
                write_manifest(folder, 'ru09', external_id, url=record["url"], photos=photos,
                               photos_complete=staged_manifest.get('photos_complete', True),
                               photo_errors=failures,
                               unavailable_photos=staged_manifest.get('unavailable_photos', []))
                if failures:
                    photo_queue.enqueue(folder, "ru09", external_id)
                    raise MediaError(f"Не удалось загрузить фото: {len(failures)}. Остальные файлы сохранены. "
                                     f"Первая ошибка: {failures[0]['reason']}")
        except self.capture_errors as error:
            raise MediaError(str(error)) from error
        return True

    def capture_screenshot(self, record):
        folder = _archive_folder(self.root, record["external_id"])
        path = _screenshot_to_capture(folder)
        if path is None:
            return False
        self._write_screenshot(record, path)
        return True

    def _write_screenshot(self, record, path, *, verify_price=False):
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            with TemporaryDirectory(prefix=f".{path.stem}-", dir=path.parent) as temporary:
                temporary_path = Path(temporary) / "screenshot.png"
                self._render_card(record, temporary_path, verify_price=verify_price)
                folder = _archive_folder(self.root, record['external_id'])
                store_screenshot(folder, temporary_path, _screenshot_name(folder, record), 'ru09', record,
                                 format_name='ru09-card-v2')
        except self.capture_errors as error:
            raise MediaError(str(error)) from error

    def _render_card(self, record, path, *, verify_price):
        """Повторяем только браузерный этап и только при потере страницы."""
        from playwright.sync_api import Error as BrowserError

        for attempt in range(2):
            try:
                html = self._load_card(record, verify_price=verify_price)
                if path is not None:
                    _save_screenshot(self.page, path)
                return html
            except BrowserError as error:
                if attempt or self._restart_page is None:
                    raise
                reason = str(error).casefold()
                if not (self.page.is_closed() or not self.page.context.browser.is_connected()
                        or "page crashed" in reason or "target page, context or browser has been closed" in reason):
                    raise
                print(f"[ru09/медиа] {record['external_id']}: страница потеряна. "
                      "Перезапускаю Chromium и повторяю проверку карточки.", flush=True)
                self._page = self._restart_page()

    def _load_card(self, record, *, verify_price=False):
        listing_url = record["url"]
        response = self.page.goto(listing_url, wait_until="domcontentloaded", timeout=HTTP_TIMEOUT * 1000)
        if response is not None and response.status in (404, 410):
            raise CardUnavailable(f"Объявление недоступно (HTTP {response.status}).")
        if response is None or not response.ok:
            raise MediaError(f"Не загрузилась карточка в Chromium (HTTP {response.status if response else '—'}).")
        external_id = record["external_id"]
        html = self.page.content()
        if (urlsplit(self.page.url).hostname != urlsplit(listing_url).hostname
                or ru09._detail_id(self.page.url) != external_id):
            raise MediaError("В Chromium не найдена активная карточка с ожидаемым ID.")
        try:
            detail = ru09.parse_detail_html(html, object_view=record.get("object_view"),
                                           operation_kind=record.get("operation_kind"),
                                           expected_id=external_id)
        except SourceError as error:
            raise MediaError(str(error)) from error
        state = detail["page_state"]
        if state == "removed":
            raise CardUnavailable("Объявление снято с публикации.")
        if state != "ok":
            raise MediaError("В Chromium не найдены данные карточки.")
        if verify_price:
            actual, expected = price_terms(ru09.finalize(detail)), price_terms(record)
            if actual != expected:
                fields = ("сумма", "единица", "период", "ставка за м²", "период ставки")
                changed = ", ".join(field for field, a, b in zip(fields, actual or (None,) * 5,
                                                                  expected or (None,) * 5) if a != b)
                raise MediaError(f"Цена в Chromium отличается от собранной ({changed}). "
                                 "Снимок будет повторён при следующем сборе.")
        return html

    def _capture_files(self, record, staging, screenshot, *, verify_price):
        external_id, listing_url = record["external_id"], record["url"]
        # При готовом снимке используем галерею той же проверенной карточки из основного сбора.
        urls = _record_photo_urls(record) if screenshot is None else []
        if not urls:
            html = self._render_card(record, staging / screenshot if screenshot else None, verify_price=verify_price)
            urls = _photo_urls(html, listing_url, external_id)
        photos, unavailable, failures = [], [], []
        existing_folder = _archive_folder(self.root, external_id)
        existing = _cached_photos(existing_folder, read_manifest(existing_folder), "ru09", external_id)
        for number, url in enumerate(urls, 1):
            filename = f"photo-{number:02d}.webp"
            previous = existing.get(url)
            if previous:
                shutil.copy2(existing_folder / previous["file"], staging / filename)
                item = dict(previous, file=filename)
            elif photo_queue.remaining(self.root, "ru09"):
                failures.append(dict(file=filename, url=url, reason="Пауза загрузки фотографий"))
                continue
            else:
                try:
                    item = _download_ru09_photo(self.session, url, listing_url, staging / filename)
                except (MediaError, requests.RequestException, OSError) as error:
                    if isinstance(error, PhotoAccessError):
                        photo_queue.pause(self.root, "ru09", error.delay)
                    failures.append(dict(file=filename, url=url, reason=(str(error) or type(error).__name__)[:400]))
                    continue
                if item is None:
                    unavailable.append({'file': filename, 'url': url, 'reason': 'original_and_thumbnail_unavailable'})
                    print(f'[ru09/медиа] {external_id}: фото {number} отсутствует на сайте; остальные файлы сохраняются.', flush=True)
                    continue
                if item.get('fallback'):
                    print(f'[ru09/медиа] {external_id}: оригинал фото {number} недоступен, сохранена доступная миниатюра.', flush=True)
            photos.append(item)
        manifest = {
            "source": "ru09", "external_id": external_id, "url": listing_url,
            "captured_at": now_dt().isoformat(), "screenshot": screenshot, "photos": photos,
            'photos_complete': not unavailable and not failures, 'unavailable_photos': unavailable,
            'photo_errors': failures,
        }
        (staging / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
                                               encoding="utf-8")


def refresh_many(root, jobs, workers=3):
    """Пересъёмка в независимых headless-браузерах, после фиксации записей БД."""
    workers = min(max(1, workers), 4, len(jobs))
    lock, stop = Lock(), Event()
    finished = 0
    def run(batch):
        nonlocal finished
        saved = existing = errors = attempted = consecutive = 0
        try:
            with open_archive(root) as archive:
                for record, version in batch:
                    if stop.is_set():
                        break
                    attempted += 1
                    try:
                        folder = _archive_folder(root, record['external_id'])
                        manifest = read_manifest(folder)
                        name = _screenshot_name(folder, record, version)
                        complete = (manifest.get('screenshot_format') == 'ru09-card-v2' and
                                    _current_screenshot_ready(folder, manifest, name) and
                                    _ru09_photos_ready(folder, manifest, record))
                        if complete:
                            existing += 1
                        elif archive.capture(record, price_version=version, refresh=True):
                            saved += 1
                        else:
                            existing += 1
                        consecutive = 0
                    except MediaError as error:
                        errors += 1
                        reason = str(error).splitlines()[0]
                        print(f"[ru09/пересъёмка] {record['external_id']}: {reason}", flush=True)
                        transient = any(part in reason.lower() for part in ('timeout', 'timed out', 'http 403', 'http 429'))
                        consecutive = consecutive + 1 if transient else 0
                        if consecutive >= 3:
                            print('[ru09/пересъёмка] Три ограничения/тайм-аута подряд. Останавливаю пересъёмку; архив сохранён.', flush=True)
                            stop.set()
                    with lock:
                        finished += 1
                        print(f"[ru09/пересъёмка] {finished}/{len(jobs)}, ID {record['external_id']}; новых {saved}, уже готовы {existing}, ошибок {errors}.", flush=True)
        except MediaError as error:
            print(f'[ru09/пересъёмка] {error}', flush=True)
        return saved, existing, errors + len(batch) - attempted
    print(f'[ru09/пересъёмка] Карточек: {len(jobs)}. Независимых браузеров: {workers}.', flush=True)
    with ThreadPoolExecutor(max_workers=workers) as pool:
        try:
            results = list(pool.map(run, (jobs[index::workers] for index in range(workers))))
        except KeyboardInterrupt:
            stop.set()
            print('[ru09/пересъёмка] Остановка: новые карточки не открываются; ожидаю текущие запросы.', flush=True)
            raise
    return tuple(sum(result[index] for result in results) for index in range(3))
