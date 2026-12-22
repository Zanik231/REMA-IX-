"""Одна личная подборка за проход. В файлах состояния нет данных получателя и ключа."""
from hashlib import sha256
from http.client import HTTPSConnection
import json
from math import isfinite
import os
from pathlib import Path
from string import ascii_letters, ascii_lowercase, digits
import time
from urllib.parse import urlsplit

from .collection_progress import write_json_atomic
from .local_geo import distance, point
from .records import RU09_SOURCE
from .runner import CollectionBusy, reserve_sources


TEXT = {"site", "category", "op", "type", "town", "district", "purpose"}
METRICS = ("budget", "area", "floor", "power", "yield")
LIMITS = {p+key for p in ("min_", "max_") for key in METRICS}
LOCATION = {"lat", "lon", "radius_km"}
INTERVAL = 1800
MAX_OFFERS = 8


def _number(value):
    return type(value) in (float, int) and isfinite(value)


def _text(field, value):
    text = " ".join(str(value or "").casefold().replace("ё", "е").split())
    if field == "town":
        for prefix in ("г.", "город "):
            if text.startswith(prefix):
                return text[len(prefix):].lstrip()
    return text


def _digits(text):
    return text.isascii() and text.isdecimal()


def _allowed(value, alphabet):
    return bool(value) and all(ch in alphabet for ch in value)


def _rules(path):
    if not path.is_absolute() or path.as_posix().startswith("//") or path.stat().st_size > 65536:
        raise ValueError
    rules = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(rules, list) or not 1 <= len(rules) <= 20:
        raise ValueError
    for rule in rules:
        if not isinstance(rule, dict) or not rule.get("name") or len(rule) < 2:
            raise ValueError
        keys = set(rule)
        if keys - (TEXT | LIMITS | LOCATION | {"name", "signals"}):
            raise ValueError
        for key in keys & (TEXT | {"name"}):
            value = rule[key]
            if not isinstance(value, str) or not _text(key, value) or len(value) > 80:
                raise ValueError
        if "op" in rule and rule["op"] not in ("sale", "rent"):
            raise ValueError
        for key in keys & (LOCATION | LIMITS):
            if not _number(rule[key]):
                raise ValueError
        for key in METRICS:
            low, high = rule.get("min_"+key), rule.get("max_"+key)
            if low is not None and high is not None and low > high:
                raise ValueError
        if keys & LOCATION and (not LOCATION <= keys or not point(rule) or rule["radius_km"] <= 0):
            raise ValueError
        if "signals" in rule:
            signals = rule["signals"]
            if not isinstance(signals, list) or not signals or any(
                    not isinstance(s, str) or len(s) > 40 or not _allowed(s, ascii_lowercase+"_") for s in signals):
                raise ValueError
    return rules


def budget(row):
    """Итоговая сумма. В отчёте unit уже переведена в рубли за м² за месяц."""
    if row.get("op") == "rent" and row.get("period") not in ("month", "year"):
        return None
    if row.get("basis") == "total" and _number(row.get("price")) and row["price"] > 1:
        return row["price"] / (12 if row.get("op") == "rent" and row["period"] == "year" else 1)
    if row.get("basis") == "per_sqm" and _number(row.get("unit")) and _number(row.get("area")):
        if row["area"] > 0 and row["unit"] > 0:
            return row["unit"] * row["area"]


def matches(rule, row):
    if not row.get("active") or row.get("stale") or row.get("price_issue"):
        return False
    if row.get("verification") not in (None, "found") or row.get("price_state") not in (None, "listed", "confirmed"):
        return False
    for key in TEXT & rule.keys():
        if _text(key, row.get(key)) != _text(key, rule[key]):
            return False
    if "radius_km" in rule:
        location = point(row)
        if row.get("geo_issue") or not location or distance(point(rule), location) > rule["radius_km"]:
            return False
    signals = (row.get("insights") or {}).get("signals") or {}
    if not all(signals.get(s) is True for s in rule.get("signals", [])):
        return False
    for key in LIMITS & rule.keys():
        field = key[4:]
        if field == "budget":
            value = budget(row)
        elif field == "yield":
            value = (row.get("income") or {}).get("yield_pct")
        else:
            value = row.get(field)
        if not _number(value) or (value < rule[key] if key.startswith("min_") else value > rule[key]):
            return False
    return True


def _digest(obj):
    return sha256(json.dumps(obj, sort_keys=True).encode()).hexdigest()[:32]


def _keys(row):
    # Не повторяем объявление при изменении группы дублей и при перепубликации.
    site = row["site"]
    keys = {_digest([site, str(row["ext"])])}
    if row.get("grp"):
        keys.add(_digest(["group", row["grp"], row["op"]]))
    if row.get("repost"):
        keys.add(_digest([site, str(row["repost"])]))
    return keys


def _url(row):
    """Только публичная ссылка на площадку без пользовательских параметров и фрагмента."""
    site, ext = row["site"], str(row["ext"])
    if len(ext) > 20 or not _digits(ext):
        return ""
    if site == RU09_SOURCE:
        return "https://www.tomsk.ru09.ru/realty?subaction=detail&id=" + ext
    try:
        page = urlsplit(row.get("url") or "")
        host = page.hostname or ""
        path = page.path
        if (page.scheme != "https" or not path.startswith("/") or len(path) > 201
                or not _allowed(path[1:], ascii_letters+digits+"_./%-")):
            return ""
        cian = (host == "cian.ru" or host.endswith(".cian.ru")) and all(
            _allowed(label, ascii_lowercase+digits+"-") for label in host.split("."))
        if ((site == "Авито" and host in ("avito.ru", "www.avito.ru") and path.rstrip("/").endswith("_"+ext))
                or (site == "Циан" and cian and path.rstrip("/").endswith("/"+ext))):
            return "https://" + host + path
    except ValueError:
        pass
    return ""


def _line(rule, row):
    money = budget(row)
    cost = f"{money:,.0f} ₽".replace(",", " ") if money else "сумма не определена"
    if money and row["op"] == "rent":
        cost += "/мес."
    area = f" · {row['area']:g} м²" if _number(row.get("area")) else ""
    kind = row.get("purpose") or row.get("type") or row.get("category") or ""
    place = row.get("district") or row.get("town") or ""
    op = "Аренда" if row["op"] == "rent" else "Продажа"
    # Не включаем сырые заголовки, описание, адрес дома или контакты.
    title = " ".join(f"{rule['name'][:36]} · {op} · {kind} · {place}".split())[:110]
    return f"{title}\n{cost}{area} · {row['site']} №{row['ext']}\n{_url(row)}".strip()


def _send(token, chat, message):
    # Прямой HTTPS без перенаправлений и журналирования пути с токеном.
    client = HTTPSConnection("api.telegram.org", timeout=8)
    try:
        body = json.dumps(dict(chat_id=chat, text=message, link_preview_options={"is_disabled":True}))
        client.request("POST", f"/bot{token}/sendMessage", body, {"Content-Type":"application/json"})
        response = client.getresponse()
        result = json.loads(response.read(65536))
        if response.status == 200 and result.get("ok") is True:
            return True, 0
        if result.get("ok") is False:
            delay = (result.get("parameters") or {}).get("retry_after")
            return False, delay if type(delay) is int and delay > 0 else INTERVAL
        raise ValueError
    finally:
        client.close()


def _run(rows, directory, now):
    token = os.getenv("REMA_TELEGRAM_TOKEN", "").strip()
    chat = os.getenv("REMA_TELEGRAM_CHAT_ID", "").strip()
    bot, _, secret = token.partition(":")
    if (not _digits(bot) or not 20 <= len(secret) <= 128 or not _allowed(secret, ascii_letters+digits+"_-")
            or not _digits(chat) or len(chat) > 19 or chat.startswith("0")):
        return "invalid"
    rules = _rules(Path(os.getenv("REMA_TELEGRAM_RULES", "")))
    if not any(r.get("active") for r in rows):
        return "empty"
    path = directory / "telegram-state.json"
    try:
        state = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        state = {}
    scope = _digest([chat, rules])
    baseline = state.get("scope") != scope
    seen = {} if baseline else state["seen"]
    after = 0 if baseline else state["after"]
    if now < after:
        return "cooldown"
    known = {key:stamp for key, stamp in seen.items() if stamp >= now-90*86400}
    lines = []
    for row in rows:
        # Уже известное предложение не становится новым при снятии отметки о давности.
        if baseline and (row.get("stale") or row.get("verification") in ("fetch_failed", "page_unavailable")):
            row = dict(row, stale=False, verification="found")
        rule = next((r for r in rules if matches(r, row)), None)
        if not rule or row.get("site") not in (RU09_SOURCE, "Циан", "Авито"):
            continue
        ext = str(row.get("ext", ""))
        if len(ext) > 20 or not _digits(ext):
            continue
        keys = _keys(row)
        if not baseline and keys.isdisjoint(known):
            lines.append(_line(rule, row))
        known.update(dict.fromkeys(keys, now))
    if not lines:
        write_json_atomic(path, dict(scope=scope, seen=known, after=after))
        return "baseline" if baseline else "quiet"
    message = f"REMA · Новых совпадений {len(lines)}"
    shown = 0
    for line in lines[:MAX_OFFERS]:
        if len((message + line).encode("utf-16-le")) > 7600:
            break
        message += "\n\n" + line
        shown += 1
    if shown < len(lines):
        message += f"\n\nЕщё {len(lines)-shown} в отчёте «Карта и рынок»."
    # Сначала фиксируем попытку. При обрыве связи не дублируем возможную доставку.
    write_json_atomic(path, dict(scope=scope, seen=known, after=now+INTERVAL))
    try:
        sent, retry = _send(token, chat, message)
    except Exception:
        return "unknown"
    if not sent:
        # При явном отказе Telegram можно повторить подборку в следующем обходе.
        write_json_atomic(path, dict(scope=scope, seen=seen, after=now+max(INTERVAL, retry)))
        return "rejected"
    return "sent"


def notify(rows, directory):
    """Вызывать только после штатной публикации. Ошибки уведомлений не срывают сбор."""
    if os.getenv("REMA_TELEGRAM_ENABLED") != "1":
        return "off"
    now = int(time.time())
    try:
        with reserve_sources(directory, ["telegram"]):
            try:
                status = _run(rows, directory, now)
            except Exception:
                status = "invalid"
            write_json_atomic(directory/"telegram-status.json", dict(status=status, updated=now))
    except CollectionBusy:
        return "busy"
    except OSError:
        status = "invalid"
    if status in ("invalid", "unknown", "rejected"):
        print("[Telegram] Проверьте конфигурацию и состояние доставки в разделе «Здоровье парсера».")
    return status
