"""Время из подписанного элемента выдачи служит только для сортировки."""
from datetime import datetime, timedelta

from .records import TOMSK_TIMEZONE, now_dt, sanitize_text


_LABELS = ('time, [itemprop="datePosted"], [itemprop="datePublished"], '
           '[data-marker="item-date"], [data-marker="item-date/text"], '
           '[data-name="TimeLabel"], [data-name="OfferDate"], [data-name="PublishDate"], '
           '[data-testid="offer-date"], .realty_date, .realty_added, .date')


def _local_time(text, now):
    from .ru09 import MONTHS_MAP, parse_ru_date
    value = sanitize_text(text).strip("· ").casefold()
    if not value or len(value) > 80:
        return None
    try:
        stamp = datetime.fromisoformat(value.upper())
        return stamp.astimezone(TOMSK_TIMEZONE) if stamp.tzinfo else stamp.replace(tzinfo=TOMSK_TIMEZONE)
    except (ValueError, OverflowError):
        pass
    if value == "только что":
        return now
    words = value.replace(",", " ").split()
    if len(words) == 3 and words[-1] == "назад" and words[0].isascii() and words[0].isdigit():
        unit = words[1].rstrip(".")
        minutes = (1 if unit in ("мин", "минут", "минуту", "минуты") else
                   60 if unit in ("ч", "час", "часа", "часов") else
                   1440 if unit in ("д", "день", "дня", "дней") else None)
        if minutes and int(words[0]) <= 365:
            return now-timedelta(minutes=int(words[0])*minutes)
    hour = minute = 0
    if words and ":" in words[-1]:
        clock = words.pop().split(":")
        if len(clock) not in (2, 3) or not all(1 <= len(c) <= 2 and c.isascii() and c.isdigit() for c in clock):
            return None
        hour, minute = int(clock[0]), int(clock[1])
        if hour > 23 or minute > 59 or (len(clock) == 3 and int(clock[2]) > 59):
            return None
        if words and words[-1] == "в":
            words.pop()
    if len(words) == 2 and words[0].isascii() and words[0].isdigit() and words[1] in MONTHS_MAP:
        rollover = (MONTHS_MAP[words[1]], int(words[0])) > (now.month, now.day)
        words.append(str(now.year-int(rollover)))
    day = parse_ru_date(" ".join(words), now.date())
    if day:
        return datetime(day.year, day.month, day.day, hour, minute, tzinfo=TOMSK_TIMEZONE)


def catalog_info(card, now=None):
    """Исключаем только распознанную метку времени из сравнения отпечатков."""
    now = (now or now_dt()).astimezone(TOMSK_TIMEZONE)
    stamps, omitted = set(), set()
    for node in card.select(_LABELS):
        raw = node.get("datetime") or node.get("content") or node.get_text(" ", strip=True)
        stamp = _local_time(raw, now)
        if stamp and 2000 <= stamp.year and stamp <= now:
            stamps.add(int(stamp.timestamp()))
            label = node.get_text(" ", strip=True)
            if not label or _local_time(label, now):
                omitted.update(id(item) for item in node.strings)
    text = " ".join(str(item).strip() for item in card.strings if id(item) not in omitted)
    return (stamps.pop() if len(stamps) == 1 else 0), sanitize_text(text)
