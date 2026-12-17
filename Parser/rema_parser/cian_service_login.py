"""Интерактивный вход в Циан для установленной службы REMAParser."""
import argparse
from contextlib import closing, contextmanager
import json
import os
from pathlib import Path, PureWindowsPath
import socket
from tempfile import NamedTemporaryFile

from .cian_cookies import parse_browser_cookies, read_browser_cookies
from .cian_public import BASE, CianAccessError, CianLoginError, _url, _wait_for_login
from .records import SourceError
from .settings import PROJECT_ROOT


SERVER = "WIN-APT0GVM5S60"
SHARED_PROJECT = PureWindowsPath(rf"\\{SERVER}\SharedFiles\REMA\Parser")
SESSION_FILE = "cian-browser-cookies.json"


def service_root(computer, project):
    """Запись разрешена только в установленную копию на сервере REMA."""
    if computer.split(".")[0].upper() == SERVER:
        return PureWindowsPath(r"C:\Program Files\REMAParser")
    if PureWindowsPath(project) == SHARED_PROJECT:
        return PureWindowsPath(rf"\\{SERVER}\C$\Program Files\REMAParser")
    raise SourceError(f"Откройте вход из папки {SHARED_PROJECT} или на сервере {SERVER}.")


def _version(path):
    try:
        info = path.stat()
    except FileNotFoundError:
        return None
    return info.st_ino, info.st_size, info.st_mtime_ns


@contextmanager
def _destination(root):
    folder = root / "config"
    if not (root / "REMAParser.xml").is_file() or not (
            (root / "service_host.py").is_file() or (root / "scripts/windows_service.py").is_file()):
        raise SourceError(f"Нет доступа к установке REMAParser. Откройте вход на сервере {SERVER}.")
    if folder.is_symlink() or (hasattr(folder, "is_junction") and folder.is_junction()):
        raise SourceError("Папка настроек службы перенаправлена. Проверьте установку REMAParser.")
    target = folder / SESSION_FILE
    version = _version(target)
    # Проверим права до входа. Файл наследует защиту папки config самой службы.
    with NamedTemporaryFile(dir=folder, prefix=".cian-login-", suffix=".tmp", delete=False) as file:
        staging = Path(file.name)
    try:
        def publish(cookies):
            staging.write_text(json.dumps(cookies, ensure_ascii=False, allow_nan=False), encoding="utf-8")
            if _version(target) != version:
                raise SourceError("Сессию уже обновили в другом окне. Повторите вход при необходимости.")
            os.replace(staging, target)

        yield publish
    finally:
        staging.unlink(missing_ok=True)


def _sign_in(chromium, cookies=None, *, check_only=False, resume=False):
    """Новый изолированный браузер для каждого этапа. Профили пользователя и службы не открываем."""
    verify = cookies is not None and not resume
    # Та же версия и тот же режим Chromium, что в фоновом сеансе службы.
    # В --check-server проверяем только готовую сессию, без ожидания человека.
    with closing(chromium.launch(channel="chromium", headless=False)) as browser:
        context = browser.new_context(locale="ru-RU", viewport={"width": 1366, "height": 900})
        if cookies:
            context.add_cookies(cookies)
        page = context.new_page()
        response = page.goto(BASE, wait_until="domcontentloaded", timeout=45000)
        if response is None:
            raise SourceError("Циан не открыл главную страницу. Повторите вход позже.")
        if response.status >= 400:
            raise SourceError(f"Циан вернул HTTP {response.status}. Повторите вход позже.")
        page = _wait_for_login(context, page, 600, local_captcha=False, headless=check_only,
                               verify_only=verify, stable=True)
        _url(page.url)
        if check_only:
            return
        # Только сессия сайта из этого окна. Исключаем данные сторонних страниц входа.
        site_cookies = context.cookies(BASE)
        return parse_browser_cookies(json.dumps(site_cookies))


def _saved_session(root):
    if socket.gethostname().split(".")[0].upper() != SERVER:
        raise SourceError(f"Эту проверку нужно выполнить на {SERVER}.")
    path = root / "config" / SESSION_FILE
    if not path.is_file():
        path = path.with_suffix(".txt")
    return read_browser_cookies(path)


def update_login(chromium, root, *, check_only=False, resume=False):
    with _destination(root) as publish:
        if check_only:
            with closing(chromium.launch(channel="chromium", headless=True)) as browser:
                browser.new_page().set_content("<title>REMA</title>")
            print("Chromium и доступ к папке службы проверены. Сессия не менялась.")
            return

        print("Войдите на tomsk.cian.ru в открывшемся окне. Пароль и код вводите только на сайте.")
        print("После входа откроется второе окно для проверки. Оба окна закроются сами.")
        print("Оставьте эту консоль открытой до сообщения «Вход в Циан обновлён».")
        try:
            if resume:
                # CAPTCHA не означает, что авторизация истекла. Дайте пользователю
                # подтвердить существующий вход прямо на сервере.
                session = _sign_in(chromium, _saved_session(root), resume=True)
            else:
                session = _sign_in(chromium)
        except CianLoginError:
            raise
        except CianAccessError:
            raise SourceError("Окно закрыто или время входа истекло.") from None
        print("Проверяю повторный вход в отдельном Chromium в режиме службы…")
        try:
            verified = _sign_in(chromium, session)
        except CianLoginError as error:
            if error.state == "guest":
                raise SourceError("Циан открыл гостевую страницу при повторной проверке. "
                                  "Повторите вход на сервере.") from None
            raise
        except CianAccessError:
            raise SourceError("Циан не подтвердил повторный вход. Проверка прервана.") from None
        publish(verified)
    print("Вход в Циан обновлён. Сессия сохранена для службы.")
    print(f"Для проверки без сбора откройте «Проверить Циан на сервере.bat» на {SERVER}.")
    print("Результат сбора на сервере появится в журнале collect_*.log (пункт L).")


def check_server_login(chromium, root):
    """Проверить сохранённую сессию на сервере без записи и без открытия рабочего профиля."""
    cookies = _saved_session(root)
    print(f"Проверяю фоновый вход через Chromium на {SERVER}.")
    _sign_in(chromium, cookies, check_only=True)
    print("Сайт подтвердил вход в режиме браузера службы. Сбор и запись в БД не запускались.")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    checks = parser.add_mutually_exclusive_group()
    checks.add_argument("--check", action="store_true", help="Проверить доступ без входа на сайт")
    checks.add_argument("--check-server", action="store_true", help="Проверить фоновый вход с сервера без сбора")
    checks.add_argument("--resume", action="store_true", help="Открыть сохранённую сессию для ручной проверки на сервере")
    args = parser.parse_args(argv)
    print(f"Циан для службы REMAParser на {SERVER}. Сбор объявлений не запускается.", flush=True)
    try:
        from playwright.sync_api import Error, sync_playwright
    except ImportError:
        print("Нет Playwright. Установите зависимости и Chromium через scripts\\install_media.bat.")
        return 2
    try:
        root = Path(service_root(socket.gethostname(), PROJECT_ROOT))
        with sync_playwright() as playwright:
            if args.check_server:
                check_server_login(playwright.chromium, root)
            else:
                update_login(playwright.chromium, root, check_only=args.check, resume=args.resume)
        return 0
    except SourceError as error:
        print(error)
    except OSError:
        print(f"Нет доступа к папке службы. Откройте вход на {SERVER} с правами администратора.")
    except Error:
        # В ошибках браузера могут быть служебные адреса и данные сессии.
        print("Окно Chromium закрыто или страница не загрузилась. Проверьте сеть и установку Chromium.")
    except KeyboardInterrupt:
        print("Вход отменён.")
    if args.check or args.check_server:
        print("Проверка не пройдена. Файлы службы не менялись.")
    else:
        print("Вход в Циан НЕ обновлён. Прежняя сессия осталась без изменений.")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
