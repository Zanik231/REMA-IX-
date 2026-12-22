"""Отдельная досъёмка только недостающих файлов по последнему manifest.json."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Lock
import time
from urllib.parse import urlsplit

import requests

from .cian_network import CianNetwork, check_retry_after
from .collection_progress import write_json_atomic
from .media_store import listing_folder, preserve_file, publish_file, read_manifest, write_manifest
from .records import SourcePaused, USER_AGENT

_pause_lock = Lock()


def _directory(root, source):
    directory = Path(root).resolve() / ".photo-queue" / source
    if directory.resolve() != directory:
        raise OSError("Недопустимый путь к очереди фото.")
    return directory


def remaining(root, source):
    path = _directory(root, source) / "pause.json"
    try:
        until = json.loads(path.read_text(encoding="utf-8"))["until"]
        if type(until) is not int or not 0 <= until <= 253402300800:
            raise ValueError
        return max(0, until - int(time.time()))
    except FileNotFoundError:
        return 0
    except (ValueError, KeyError, TypeError, RecursionError):
        raise OSError("Ошибка чтения срока паузы фотографий. Запросы не отправлены.") from None


def pause(root, source, delay):
    # При параллельной пересъёмке меньший срок не отменяет более долгую паузу.
    with _pause_lock:
        until = int(time.time()) + max(900, delay, remaining(root, source))
        write_json_atomic(_directory(root, source) / "pause.json", dict(until=until))


def enqueue(folder, source, identifier):
    """Индекс содержит только ID и сроки. Старые адреса фото не дублируем."""
    try:
        root = folder.parents[2]
        if folder != listing_folder(root, source, identifier):
            raise ValueError("Некорректная папка карточки.")
        path = _directory(root, source) / f"{identifier}.json"
        if not path.exists():
            write_json_atomic(path, dict(attempts=0, due=int(time.time())))
    except (OSError, ValueError) as error:
        print(f"[{source}/фото] Не удалось поставить {identifier} в очередь: {error}")


def _validate(source, identifier, listing, url):
    from . import media, ru09

    if source == "ru09":
        canonical = ru09.RU09_DETAIL_URL.format(id=identifier)
        if listing == canonical and media._gallery_urls([url], canonical, identifier) == [url]:
            return
    elif isinstance(listing, str):
        page = urlsplit(listing)
        host = page.hostname or ""
        if page.scheme == "https" and page.port in (None, 443) and not page.username and not page.password:
            if (source == "cian" and (host == "cian.ru" or host.endswith(".cian.ru"))
                    and page.path.rstrip("/").endswith("/" + identifier) and media._cian_photo_url(url) == url):
                return
            if (source == "avito" and host in ("avito.ru", "www.avito.ru")
                    and page.path.rstrip("/").endswith("_" + identifier) and media._avito_photo_url(url) == url):
                return
    raise ValueError("Ссылка не соответствует карточке.")


def _missing(folder, photos):
    from . import media

    return [p for p in photos if isinstance(p, dict) and p.get("file") in media.PHOTO_NAMES
            and not media._nonempty(folder / p["file"], follow_symlinks=False)]


def _download_photo(session, source, url, listing, path):
    from . import media

    if source == "ru09":
        item = media._download_ru09_photo(session, url, listing, path)
        if item is None:
            raise media.MediaError("Оригинал и миниатюра недоступны.")
        return item
    with media._download(session, url, listing) as data:
        media._save_photo(data, path)
    return dict(file=path.name, url=url)


def _repair(session, folder, source, identifier):
    from . import media

    manifest = read_manifest(folder)
    if manifest.get("source") != source or str(manifest.get("external_id")) != identifier:
        raise ValueError("Не удалось подтвердить ID архива.")
    failures = manifest.get("photo_errors", [])
    photos = manifest.get("photos", [])
    if not isinstance(failures, list) or not isinstance(photos, list):
        raise ValueError("Ошибка формата галереи.")
    listing = manifest.get("url")
    if not listing and source == "ru09":
        from .ru09 import RU09_DETAIL_URL
        listing = RU09_DETAIL_URL.format(id=identifier)
    names = set()
    for item in photos + failures:
        if not isinstance(item, dict) or item.get("file") not in media.PHOTO_NAMES or item["file"] in names:
            raise ValueError("Ошибочная или повторная позиция в галерее.")
        names.add(item["file"])
    expected = manifest.get("expected_photos", len(names))
    # Не изменяем прочитанный манифест до сверки с текущей версией на диске.
    missing = _missing(folder, photos)
    photos = [p for p in photos if p not in missing]
    failures = failures + [dict(file=p["file"], url=p.get("original_url") or p.get("url")) for p in missing]
    last_error = None
    for job in list(failures):
        name, url = job["file"], job["url"]
        if not isinstance(url, str):
            raise ValueError("Отсутствует ссылка на фотографию.")
        _validate(source, identifier, listing, url)
        target = folder / name
        with TemporaryDirectory(dir=folder) as temp:
            path = Path(temp) / name
            try:
                item = _download_photo(session, source, url, listing, path)
            except media.PhotoAccessError:
                raise
            except (media.MediaError, requests.RequestException, OSError) as error:
                # Устаревший URL не должен блокировать остальные файлы карточки.
                last_error = error
                continue
            # Не заменяем файл, если за время загрузки галерея изменилась.
            if read_manifest(folder) != manifest or target.is_symlink():
                raise ValueError("Галерея изменилась во время загрузки.")
            if target.is_file():
                preserve_file(target, folder / "history", "previous-" + name)
            publish_file(path, target)
        failures.remove(job)
        photos.append(item)
        photos.sort(key=lambda photo: photo["file"])
        complete = (not failures and not manifest.get("unavailable_photos") and len(photos) == expected
                    and all(media._nonempty(folder / p["file"], follow_symlinks=False) for p in photos))
        manifest = write_manifest(folder, source, identifier, photos=photos, photo_errors=failures,
                                  photos_complete=complete)
    if last_error:
        raise last_error


def retry_photos(root, project, source, limit, *, scan=False, exclude=()):
    from . import avito, media, ru09

    root = Path(root).resolve()
    directory = _directory(root, source)
    if scan:
        # Подхватываем также ошибки архивов, созданных до появления очереди.
        for path in (root / source).glob("*/*/manifest.json"):
            identifier = path.parent.name
            if (not ru09.valid_id(identifier) or path.parent != listing_folder(root, source, identifier)
                    or path.resolve() != path):
                continue
            manifest = read_manifest(path.parent)
            photos = manifest.get("photos")
            if manifest.get("photo_errors") or (isinstance(photos, list) and _missing(path.parent, photos)):
                enqueue(path.parent, source, identifier)
    now = int(time.time())
    wait = remaining(root, source)
    if wait:
        print(f"[{source}/пауза] Повтор фото отложен ещё на {wait} сек.")
        return 0
    tasks = []
    for path in directory.glob("*.json"):
        if not ru09.valid_id(path.stem) or path.stem in exclude or path.resolve() != path:
            continue
        try:
            job = json.loads(path.read_text(encoding="utf-8"))
            due, attempts = int(job["due"]), int(job["attempts"])
        except (ValueError, KeyError, TypeError, RecursionError, OverflowError):
            due, attempts = 0, 0
        if due <= now:
            tasks.append((due, path, attempts))
    if not tasks:
        return 0
    saved = failed = 0
    with requests.Session() as session:
        session.headers.update({"User-Agent": USER_AGENT})
        try:
            if source == "avito":
                avito._check_browser_pause(service=True)
            elif source == "cian":
                check_retry_after(project)
                session._rema_network = CianNetwork.configured(project)
            for _, path, attempts in sorted(tasks)[:limit]:
                folder = listing_folder(root, source, path.stem)
                try:
                    if folder.resolve() != folder or (folder / "manifest.json").is_symlink():
                        raise ValueError("Недопустимый путь к архиву.")
                    _repair(session, folder, source, path.stem)
                    path.unlink(missing_ok=True)
                    saved += 1
                except (OSError, ValueError, KeyError, media.MediaError, requests.RequestException) as error:
                    failed += 1
                    attempts = min(8, max(0, attempts) + 1)
                    delay = max(min(86400, 900 * 2 ** (attempts - 1)), getattr(error, "delay", 0))
                    due = int(time.time()) + delay
                    write_json_atomic(path, dict(attempts=attempts, due=due))
                    print(f"[{source}/фото] {path.stem}: {type(error).__name__}. Повтор через {delay} сек.")
                    if isinstance(error, media.PhotoAccessError):
                        pause(root, source, delay)
                        break
        except SourcePaused as error:
            print(f"[{source}/{'пауза' if error.planned else 'фото'}] {error}")
            if not error.planned:
                return 3
    print(f"[{source}/фото] Закрыто заданий: {saved}, ошибок: {failed}.")
    return 6 if failed else 0
