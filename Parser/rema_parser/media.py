"""Файловый архив скриншотов и фотографий ru09."""
import io
import hashlib
import json
import sys
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from datetime import timezone
from pathlib import Path, PurePosixPath
from tempfile import TemporaryDirectory
from threading import Event
from urllib.parse import urljoin, urlsplit

import requests

from . import ru09
from .browser_window import capture_toolbar
from .records import HTTP_TIMEOUT, RU09_SOURCE, USER_AGENT, normalize_listing, now_dt, price_terms

WIDTH, HEIGHT = 1024, 768
PHOTO_LIMIT = 10
PHOTO_SIZE_LIMIT = 20 * 1024 * 1024
GALLERY = "#realty_gallery_images"
TITLE = "td.tableh1 h3"


class MediaError(Exception):
    pass


class CardUnavailable(MediaError):
    pass


def _screenshot_name(folder, record, price_version=None):
    if price_version is not None:
        recorded_at, history_id = price_version
        timestamp = recorded_at.astimezone(timezone.utc).strftime("%Y%m%d%H%M%S%f")
        return f"screenshot-price-{timestamp}-{history_id:019d}.png"
    terms = price_terms(record)
    if terms is None:
        return "screenshot.png"
    # В режиме без БД сравниваем с последней успешно снятой ценой.
    digest = hashlib.sha256(json.dumps(terms).encode()).hexdigest()[:16]
    previous = max(folder.glob("screenshot-price-*-local-*.png"), default=None)
    if previous and previous.name.endswith(f"-local-{digest}.png"):
        return previous.name
    timestamp = record["checked_at"].astimezone(timezone.utc).strftime("%Y%m%d%H%M%S%f")
    return f"screenshot-price-{timestamp}-local-{digest}.png"


def capture_browser_listing(page, root, source, record, price_version=None):
    """Сохранить открытую карточку для текущей версии цены."""
    from playwright.sync_api import Error

    identifier = str(record["external_id"])
    if source not in ("avito", "cian") or not (identifier.isascii() and identifier.isdecimal()
                                                and len(identifier) <= 100):
        raise MediaError("Некорректная площадка или ID для скриншота.")
    folder = root / source / identifier[-2:].zfill(2) / identifier
    expected = urlsplit(record["url"])
    def same_card():
        actual = urlsplit(page.url)
        return (actual.hostname, actual.path.rstrip("/")) == (expected.hostname, expected.path.rstrip("/"))

    try:
        name = _screenshot_name(folder, record, price_version)
        if (folder / name).is_file():
            return False
        if not same_card():
            raise MediaError("В браузере открыта другая страница.")
        folder.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(dir=folder) as tmp:
            image = Path(tmp) / "screenshot.png"
            page.screenshot(path=str(image), full_page=True, animations="disabled", timeout=20000)
            if not same_card():
                raise MediaError("Страница изменилась во время съёмки.")
            image.replace(folder / name)
            return True
    except (OSError, Error) as error:
        raise MediaError(f"Не удалось сохранить скриншот: {error}") from error


def _photo_urls(html, listing_url, external_id):
    gallery = ru09.make_soup(html).select_one(GALLERY)
    if gallery is None:
        return []
    base = urlsplit(listing_url)
    urls = {}
    for node in gallery.select(".realty_detail_photo_div img"):
        try:
            src = urlsplit(urljoin(listing_url, node.get("src", "")))
        except ValueError:
            continue
        path = PurePosixPath(src.path)
        if ((src.scheme, src.netloc) != (base.scheme, base.netloc)
                or path.parts[:4] != ("/", "img", "tomsk", "realty")
                or path.parent.name != external_id):
            continue
        # ru09 использует тот же путь для оригинала, убирая префикс миниатюры.
        name = path.name.removeprefix("thumb_")
        if name:
            urls[src._replace(path=path.with_name(name).as_posix(), fragment="").geturl()] = None
        if len(urls) == PHOTO_LIMIT:
            break
    if not urls and gallery.select_one(".realty_detail_photo_div"):
        raise MediaError("Не удалось определить ссылки на фотографии галереи.")
    return list(urls)


def _download(session, url, listing_url):
    with session.get(url, headers={"Referer": listing_url}, stream=True,
                     timeout=HTTP_TIMEOUT, allow_redirects=False) as response:
        if response.status_code != 200:
            raise MediaError(f"Фотография недоступна (HTTP {response.status_code}): {url}")
        data = io.BytesIO()
        for chunk in response.iter_content(64 * 1024):
            if data.tell() + len(chunk) > PHOTO_SIZE_LIMIT:
                raise MediaError(f"Размер исходной фотографии превышает 20 МиБ: {url}")
            data.write(chunk)
        data.seek(0)
        return data


def _save_photo(data, path):
    from PIL import Image, ImageOps

    with Image.open(data) as source:
        photo = ImageOps.exif_transpose(source).convert("RGBA")
        photo.thumbnail((WIDTH, HEIGHT), Image.Resampling.LANCZOS)
        background = Image.new("RGB", photo.size, "white")
        background.paste(photo, mask=photo.getchannel("A"))
        background.save(path, format="WEBP", quality=72, method=6)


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
    }""")
    page.wait_for_load_state("load", timeout=HTTP_TIMEOUT * 1000)
    map_view = card.locator("#map").first
    if map_view.is_visible():
        map_view.scroll_into_view_if_needed()
        page.wait_for_function("""map => {
            const area = map.getBoundingClientRect();
            const tiles = [...map.querySelectorAll('img.tile')].filter(tile => {
                const box = tile.getBoundingClientRect();
                return box.width && box.height && box.left < area.right &&
                    box.right > area.left && box.top < area.bottom && box.bottom > area.top;
            });
            return tiles.length > 0 && tiles.every(tile => tile.complete && tile.naturalWidth > 0);
        }""", arg=map_view.element_handle(), timeout=HTTP_TIMEOUT * 1000)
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
    toolbar = capture_toolbar(page)
    data = page.screenshot(full_page=True, animations="disabled",
                           style="#cookie-notify { visibility: hidden !important; }")
    with Image.open(io.BytesIO(data)) as page_image:
        x, y = clip["x"], clip["y"]
        bounds = (x, y, x + clip["width"], y + clip["height"])
        image = page_image.crop(tuple(round(edge * scale) for edge in bounds))
        _save_print_screenshot(image, toolbar, path)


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
    if sys.platform != "win32":
        raise MediaError("Для снимка окна Chromium нужна графическая сессия Windows.")
    try:
        from PIL import Image
        from playwright.sync_api import Error as BrowserError, sync_playwright
    except ImportError as error:
        raise MediaError(r"Установите зависимости снимков: scripts\install_media.bat") from error

    with sync_playwright() as playwright, requests.Session() as session:
        if not Path(playwright.chromium.executable_path).is_file():
            raise MediaError(r"Не установлен Chromium с окном. Выполните scripts\install_media.bat.")
        try:
            browser = playwright.chromium.launch(headless=False,
                                                 args=["--window-size=1500,900"],
                                                 ignore_default_args=["--enable-automation"])
            page = browser.new_page(no_viewport=True, locale="ru-RU")
        except BrowserError as error:
            raise MediaError(f"Не запустился Chromium в графической сессии Windows.\n{error}") from error
        session.headers["User-Agent"] = USER_AGENT
        try:
            yield MediaArchive(root, page, session, (BrowserError, Image.DecompressionBombError))
        finally:
            browser.close()


def _archive_folder(root, external_id):
    if not external_id.isascii() or not external_id.isdecimal() or len(external_id) > 100:
        raise MediaError("Ожидается числовой ID объявления ru09.")
    return root / "ru09" / external_id[-2:].zfill(2) / external_id


def _screenshot_to_capture(folder):
    if any(path.is_file() for path in folder.glob("screenshot-price-*.png")):
        return None
    bundled = folder / "screenshot.png"
    path = bundled if bundled.is_file() else folder.with_suffix(".png")
    if not path.is_file():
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
    def __init__(self, root, page, session, capture_errors):
        self.root = root
        self.page = page
        self.session = session
        self.capture_errors = (*capture_errors, requests.RequestException, OSError, ValueError)

    def capture(self, record, *, price_version=None):
        """Сохраняет комплект или новый снимок для записи в истории цен."""
        external_id = record["external_id"]
        folder = _archive_folder(self.root, external_id)
        screenshot = _screenshot_name(folder, record, price_version)
        priced = screenshot != "screenshot.png"
        if (folder / "manifest.json").is_file():
            path = folder / screenshot
            if not priced or path.is_file():
                return False
            self._write_screenshot(record, path, verify_price=True)
            return True
        try:
            folder.parent.mkdir(parents=True, exist_ok=True)
            with TemporaryDirectory(prefix=f".{external_id}-", dir=folder.parent) as temporary:
                staging = Path(temporary)
                self._capture_files(record, staging, screenshot, verify_price=priced)
                try:
                    staging.rename(folder)
                except OSError:
                    if (folder / "manifest.json").is_file():
                        path = folder / screenshot
                        if not priced or path.is_file():
                            return False
                        (staging / screenshot).replace(path)
                        return True
                    raise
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
            self._load_card(record, verify_price=verify_price)
            path.parent.mkdir(parents=True, exist_ok=True)
            with TemporaryDirectory(prefix=f".{path.stem}-", dir=path.parent) as temporary:
                temporary_path = Path(temporary) / "screenshot.png"
                _save_screenshot(self.page, temporary_path)
                temporary_path.replace(path)
        except self.capture_errors as error:
            raise MediaError(str(error)) from error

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
        detail = ru09.parse_detail_html(html, object_view=record.get("object_view"))
        state = detail["page_state"]
        if state == "removed":
            raise CardUnavailable("Объявление снято с публикации.")
        if state != "ok":
            raise MediaError("В Chromium не найдены данные карточки.")
        if verify_price:
            detail.setdefault("operation_kind", record.get("operation_kind"))
            if price_terms(normalize_listing(detail)) != price_terms(record):
                raise MediaError("Цена в Chromium отличается от собранной. Снимок будет повторён при следующем сборе.")
        return html

    def _capture_files(self, record, staging, screenshot, *, verify_price):
        html = self._load_card(record, verify_price=verify_price)
        external_id, listing_url = record["external_id"], record["url"]
        _save_screenshot(self.page, staging / screenshot)
        photos = []
        for number, url in enumerate(_photo_urls(html, listing_url, external_id), 1):
            filename = f"photo-{number:02d}.webp"
            _save_photo(_download(self.session, url, listing_url), staging / filename)
            photos.append({"file": filename, "url": url})
        manifest = {
            "source": "ru09", "external_id": external_id, "url": listing_url,
            "captured_at": now_dt().isoformat(), "screenshot": screenshot, "photos": photos,
        }
        (staging / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
                                               encoding="utf-8")
