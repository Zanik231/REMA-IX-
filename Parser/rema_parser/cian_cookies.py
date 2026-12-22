"""Импорт cookies пользователя только для доменов Циана."""
import json
import math
import os
import time

from .records import SourceError
from .settings import PROJECT_ROOT


def expiry_notice(filename=None):
    """Срок HTTP-only cookies служит подсказкой, сайт может отозвать сессию раньше."""
    try:
        times = [c["expires"] for c in read_browser_cookies(filename)
                 if c.get("httpOnly") and c.get("expires")]
    except SourceError:
        return ""
    if times and min(times) - time.time() <= 86400:
        return "в течение суток истекает часть cookies, проверьте вход"
    return ""


def read_browser_cookies(filename=None):
    configured = filename or os.getenv("REMA_CIAN_COOKIES_FILE")
    path = PROJECT_ROOT / (configured or "config/cian-browser-cookies.json")
    if not configured and not path.exists():
        path = PROJECT_ROOT / "config/cian-browser-cookies.txt"
    if not configured and not path.exists():
        return []
    try:
        if path.stat().st_size > 5 * 1024 * 1024:
            raise ValueError()
        text = path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeError, ValueError):
        raise SourceError("Не удалось прочитать файл сессии Циана. Проверьте путь, размер и кодировку.") from None
    return parse_browser_cookies(text)


def parse_browser_cookies(text):
    """Одинаковая проверка для входа в браузере и чтения сохранённой сессии."""
    try:
        text = text.strip()
        if text.startswith(("[", "{")):
            entries = json.loads(text)
            if isinstance(entries, dict):
                entries = entries.get("cookies")
            if not isinstance(entries, list):
                raise ValueError()
        else:
            if text.lower().startswith("cookie:"):
                text = text[7:].strip()
            if not text or "\n" in text or "\r" in text:
                raise ValueError()
            entries = []
            for part in text.split(";"):
                name, separator, value = part.strip().partition("=")
                if not separator:
                    raise ValueError()
                entries.append(dict(name=name, value=value, domain=".cian.ru", path="/", secure=True))
        cookies = []
        for entry in entries:
            if not isinstance(entry, dict):
                raise ValueError()
            domain = entry.get("domain", "")
            if not isinstance(domain, str):
                raise ValueError()
            domain = domain.lower()
            host = domain.removeprefix(".")
            if not (host == "cian.ru" or host.endswith(".cian.ru")):
                continue
            name, value = entry.get("name"), entry.get("value")
            if (not isinstance(name, str) or not name or any(c in name for c in "=;\r\n\t ") or
                    not isinstance(value, str) or any(c in value for c in "\r\n")):
                raise ValueError()
            cookie = dict(name=name, value=value, domain=domain, path=entry.get("path") or "/")
            if not isinstance(cookie["path"], str) or not cookie["path"].startswith("/"):
                raise ValueError()
            for key in ("secure", "httpOnly"):
                if key in entry:
                    if not isinstance(entry[key], bool):
                        raise ValueError()
                    cookie[key] = entry[key]
            expires = entry.get("expires", entry.get("expirationDate"))
            if expires is not None and entry.get("session") is not True:
                if isinstance(expires, bool) or not isinstance(expires, (int, float)) or not math.isfinite(expires):
                    raise ValueError()
                if expires > 0:
                    if expires <= time.time():
                        continue
                    cookie["expires"] = expires
            same_site = entry.get("sameSite")
            if same_site is not None:
                same_site = {"strict": "Strict", "lax": "Lax", "none": "None",
                             "no_restriction": "None", "unspecified": "Lax"}.get(str(same_site).lower())
                if same_site is None:
                    raise ValueError()
                cookie["sameSite"] = same_site
                if same_site == "None":
                    cookie["secure"] = True
            cookies.append(cookie)
        if not cookies:
            raise ValueError()
        return cookies
    except (OSError, UnicodeError, ValueError, TypeError):
        # Ошибка не должна включать текст файла или значения cookies.
        raise SourceError("Не удалось импортировать cookies Циана. Ожидается JSON-массив cookies, "
                          "Playwright storage_state или строка Cookie; проверьте файл, домены и срок действия.") from None
