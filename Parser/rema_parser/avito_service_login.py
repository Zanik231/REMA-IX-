"""Ручная проверка доступа Авито на сервере без сбора и подключения к БД."""
import json
import os
from pathlib import Path
import socket
from tempfile import NamedTemporaryFile
from urllib.parse import urlsplit

from . import avito
from .records import SourceError
from .runner import CollectionBusy, reserve_sources
from .settings import PROJECT_ROOT


SERVER = "WIN-APT0GVM5S60"


def _catalog(page, url):
    final = avito._url(page.url)
    if urlsplit(final).path.split("/")[1:3] != urlsplit(url).path.split("/")[1:3]:
        raise SourceError("Открыт другой регион или раздел Авито. Сессия не обновлена.")
    html = page.content()
    rows = list(avito._live_cards(lambda *_: (html, final), url, 1))
    if not rows:
        raise SourceError("Нет подтверждённых ссылок на объявления. Сессия не обновлена.")
    return len(rows)


def confirm_access(root):
    from playwright.sync_api import TimeoutError

    url = avito._url(os.environ["REMA_AVITO_SALE_URL"])
    folder = root / "config"
    if folder.is_symlink() or (hasattr(folder, "is_junction") and folder.is_junction()):
        raise SourceError("Проверьте папку настроек службы.")
    if os.getenv("REMA_AVITO_STORAGE_STATE"):
        raise SourceError("В службе настроен другой файл сессии Авито. Проверьте REMA_AVITO_STORAGE_STATE.")
    target = folder / avito.SESSION_FILE
    with NamedTemporaryFile(dir=folder, prefix=".avito-login-", suffix=".tmp", delete=False) as file:
        staging = Path(file.name)
    try:
        with avito._open_browser(headless=False) as (_, page):
            print("Откроется Авито. Пройдите проверку на сайте. Для отмены закройте окно.", flush=True)
            response = page.goto(url, wait_until="domcontentloaded", timeout=45000)
            if not response:
                raise SourceError("Не удалось открыть Авито.")
            print(f"Авито вернул HTTP {response.status}. Жду появления объявлений до 10 минут.", flush=True)
            try:
                page.wait_for_selector(avito.CATALOG_LINK, state="attached", timeout=600000)
            except TimeoutError:
                raise SourceError("За 10 минут Авито не показал объявления.") from None
            page.wait_for_timeout(1500)
            count = _catalog(page, url)
            cookies = [c for c in page.context.cookies(url)
                       if c["domain"].lstrip(".").lower() in ("www.avito.ru", "avito.ru")]
            if not cookies:
                raise SourceError("Авито не вернул данные сессии.")
            staging.write_text(json.dumps({"cookies": cookies, "origins": []}, allow_nan=False),
                               encoding="utf-8")
        os.replace(staging, target)
        avito.clear_browser_pause()
        print(f"Авито открыл выдачу. Ссылок на объявления — {count}. Сессия службы обновлена.", flush=True)
    finally:
        staging.unlink(missing_ok=True)


def check_service_access():
    """Проверить выдачу и одну карточку с настройками службы, без БД и архива."""
    url = avito._url(os.environ["REMA_AVITO_SALE_URL"])
    with avito._open_browser(headless=True, service=True) as (load, _):
        rows = list(avito._live_cards(load, url, 1))
        if not rows:
            raise SourceError("Авито показал пустую выдачу.")
        print(f"[avito] Выдача службы проверена. Ссылок на объявления — {len(rows)}.", flush=True)
        identifier, target = rows[0]
        html, final = load(target, avito.DETAIL_TITLE)
        if avito._card_url(final)[0] != identifier:
            raise SourceError("Открылась другая карточка Авито.")
        record = avito._detail(html, "sale", final)
        if record["check_status"] != avito.STATUS_FOUND or str(record["external_id"]) != identifier:
            raise SourceError("Не удалось подтвердить карточку Авито.")
        price = "есть" if record.get("price") is not None else "нет"
        area = "есть" if record.get("area_m2") is not None else "нет"
        print(f"[avito] Карточка проверена. Цена — {price}, площадь — {area}. Записей в БД нет.", flush=True)


def main():
    if (socket.gethostname().split(".")[0].upper() != SERVER
            or PROJECT_ROOT != Path(r"C:\Program Files\REMAParser")):
        print(f"Запустите проверку из установленной копии на {SERVER}.")
        return 2
    try:
        from scripts.windows_service import load_config
        from playwright.sync_api import Error
        load_config()
        logs = PROJECT_ROOT / (os.getenv("REMA_LOG_DIR") or "logs")
        with reserve_sources(logs, ["avito"]):
            try:
                confirm_access(PROJECT_ROOT)
            except avito.AvitoRateLimited:
                raise
            except (Error, SourceError) as error:
                if isinstance(error, SourceError) and not str(error).startswith("Ошибка Chromium"):
                    print(error)
                else:
                    print("Окно закрыто или Авито не загрузился.")
                return 1
        return 0
    except (CollectionBusy, avito.AvitoRateLimited) as error:
        print(error)
    except (OSError, KeyError, ValueError, RuntimeError, ImportError):
        print("Проверьте права на папку службы, настройки и установку Chromium.")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
