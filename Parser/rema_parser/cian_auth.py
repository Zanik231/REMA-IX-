"""Состояние страницы Циана без чтения значений cookies и данных аккаунта."""
from urllib.parse import urlsplit

from bs4 import BeautifulSoup


def access_check(soup, url=""):
    """Проверка сайта и ограничение доступа ничего не говорят о состоянии аккаунта."""
    title = soup.title.get_text(" ", strip=True).casefold() if soup.title else ""
    path = urlsplit(url).path.casefold() if isinstance(url, str) else ""
    if ("captcha" in path or "captcha" in title or "капча" in title
            or soup.select_one('#id_captcha_frame_div, .captcha-root, iframe[src*="captcha"]')):
        return "captcha"
    if soup.select_one("js-challenge-loader") or "проверка браузера" in title:
        return "checking"
    body = soup.get_text(" ", strip=True).casefold()
    if "доступ временно ограничен" in body or "доступ ограничен" in title:
        return "restricted"
    if "пожалуйста, пройдите проверку" in body:
        return "captcha"
    return None


def login_state(html, url=""):
    # Import lazily: cian_public also imports the media capture functions.
    from .cian_public import _json_values, _walk

    soup = html if isinstance(html, BeautifulSoup) else BeautifulSoup(html, 'html.parser')
    check = access_check(soup, url)
    if check:
        return check
    if soup.select_one('[data-name="LoginButton"]') is not None:
        return "guest"
    flags = {obj["isAuthenticated"] for value in _json_values(soup) for obj in _walk(value)
             if isinstance(obj.get("isAuthenticated"), bool)}
    user_header = soup.select_one('[data-name="UserRelated"]') is not None
    if soup.select_one('[data-name="AuthRequiredBlock"]') is not None:
        # На отдельной карточке offerData.user может быть гостевым при
        # подтверждённом аккаунте в шапке. Такой снимок нельзя сохранять.
        return "partial" if user_header and True in flags else "guest"
    if False in flags:
        return "guest"
    if True in flags or user_header:
        return "authenticated"
    return "unknown"


def authenticated_html(html):
    return login_state(html) == "authenticated"
