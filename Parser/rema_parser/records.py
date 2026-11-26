"""Общие поля объявления и нормализация значений."""
from datetime import datetime, timedelta, timezone
from math import isfinite

RU09_SOURCE = "Ру09"
TOMSK_TIMEZONE = timezone(timedelta(hours=7), name="Asia/Tomsk")
DB_COMMIT_EVERY = 25
HTTP_TIMEOUT = 15
USER_AGENT = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36")

STATUS_FOUND = "найдено"
STATUS_UNAVAILABLE = "страница недоступна"
STATUS_FAILED = "сбор не удался"
STATUS_MAYBE_REMOVED = "возможно снято"
STATUS_REMOVED = "снято (подтверждено)"
STATUS_SKIPPED = "пропущено"

# market_supply.verification_status (VARCHAR(50), по умолчанию 'not_verified')
STATUS_DB_CODE = {
    STATUS_FOUND: "found",
    STATUS_UNAVAILABLE: "page_unavailable",
    STATUS_FAILED: "fetch_failed",
    STATUS_MAYBE_REMOVED: "possibly_removed",
    STATUS_REMOVED: "removed_confirmed",
}

# Справочные значения, которые парсер добавляет в БД при необходимости
VIEW_COMMERCIAL = "Коммерческая"
VIEW_LAND = "Земля"
PROPERTY_VIEWS = {"commercial": VIEW_COMMERCIAL, "land": VIEW_LAND}
DEAL_UNKNOWN = "Не указано"

TYPE_UNKNOWN = "Не указано"
OBJECT_TYPES = {
    "офис": "Офис", "офисное": "Офис", "офисное помещение": "Офис",
    "склад": "Склад", "складское": "Склад",
    "производство": "Производство", "производственное": "Производство",
    "производственные": "Производство",
    "торговое": "Торговое", "торговые": "Торговое", "магазин": "Торговое",
    "свободного назначения": "Нежилое", "свободное назначение": "Нежилое",
    "нежилое помещение": "Нежилое", "нежилое": "Нежилое",
}
AREA_UNITS = {
    "м2": ("sq_m", 1), "м²": ("sq_m", 1), "м^2": ("sq_m", 1),
    "кв.м": ("sq_m", 1), "кв.м.": ("sq_m", 1),
    "га": ("gectare", 10000), "сот": ("sotka", 100),
    "сот.": ("sotka", 100), "сотка": ("sotka", 100),
    "сотки": ("sotka", 100), "соток": ("sotka", 100),
}

# Городские районы Томска: если населённый пункт не указан явно, это г. Томск.
TOMSK_CITY_DISTRICTS = {
    "советский район", "ленинский район", "октябрьский район", "кировский район",
}
SETTLEMENT_PREFIXES = (
    ("рабочий посёлок", "рп."), ("рабочий поселок", "рп."),
    ("р.п.", "рп."), ("рп.", "рп."),
    ("посёлок", "пос."), ("поселок", "пос."), ("пос.", "пос."),
    ("город", "г."), ("г.", "г."),
    ("село", "с."), ("с.", "с."),
    ("деревня", "д."), ("дер.", "д."), ("д.", "д."),
    ("станица", "ст."), ("ст.", "ст."),
    ("хутор", "х."), ("х.", "х."),
)
KNOWN_CITIES = {
    "томск": "г. Томск", "северск": "г. Северск", "асино": "г. Асино",
    "колпашево": "г. Колпашево", "стрежевой": "г. Стрежевой",
    "кедровый": "г. Кедровый",
}
SETTLEMENT_STOP_WORDS = {
    "ул.", "улица", "переулок", "проспект", "пр-т", "пр-кт", "пр.", "тракт",
    "площадь", "шоссе", "бульвар", "набережная", "микрорайон", "мкр.", "мкр",
    "стр.", "строение", "пом.", "помещение", "бокс", "уч.", "усл.",
    "томская", "область", "обл.", "район",
}
# Служебные слова, которые снимаются с начала названия улицы: «ул. Мира» → «Мира».
STREET_TYPE_WORDS = {
    "ул.", "улица", "проспект", "пр-т", "пр-кт", "пр.", "переулок", "пер.",
    "тракт", "площадь", "пл.", "шоссе", "бульвар", "б-р", "набережная", "наб.",
    "проезд", "тупик", "квартал", "кв-л",
}
# Такие фрагменты адреса не являются улицей: микрорайоны, СНТ, строения, помещения.
NON_STREET_PREFIXES = (
    "мкр.", "мкр ", "микрорайон", "мкр-н", "снт", "днт", "днп", "тсж", "гск", "жск",
    "ст ", "ст.", "уч.", "уч ", "стр.", "стр ", "строение", "корп.", "корп ",
    "кв.", "кв ", "пом.", "помещение", "офис", "бокс", "этаж", "эт.",
)
HOUSE_CHARS = "0123456789/\\-абвгдеёжзийклмнопрстуфхцчшщъыьэюяabcdefghijklmnopqrstuvwxyz"


def sanitize_text(text, limit=None):
    value = " ".join(str(text or "").split())
    return value[:limit] if limit else value


def clip(value, limit):
    return str(value)[:limit] if value is not None else None


def to_float(value):
    """Числовое поле целиком: текст и неизвестные единицы не отбрасываются."""
    text = "".join(str(value).split()).replace(",", ".")
    if not text or any(c not in "0123456789.-+" for c in text):
        return None
    try:
        number = float(text)
        return number if isfinite(number) else None
    except ValueError:
        return None


def to_int(value):
    number = to_float(value)
    return int(number) if number is not None and number.is_integer() else None


def _number_and_unit(value):
    text = sanitize_text(value)
    index = 0
    while index < len(text) and (text[index] in "0123456789.," or text[index].isspace()):
        index += 1
    return to_float(text[:index]), text[index:].strip().lower()


def area_unit_code(unit_raw):
    unit = AREA_UNITS.get("".join((unit_raw or "").lower().split()))
    return unit[0] if unit else None


def area_to_m2(value, unit):
    conversion = AREA_UNITS.get("".join((unit or "").lower().split()))
    return round(value * conversion[1], 2) if value is not None and value > 0 and conversion else None


def now_dt():
    return datetime.now().astimezone()


def price_terms(record):
    price = record.get("price")
    if price is None:
        return None
    rate = record.get("source_price_per_m2")
    is_rent = record.get("operation_kind") == "rent"
    return (
        round(float(price), 2),
        record.get("price_basis") or "total",
        record.get("rent_period") if is_rent else None,
        round(float(rate), 2) if rate is not None else None,
        (record.get("source_price_per_m2_rent_period") or record.get("rent_period"))
        if rate is not None and is_rent else None,
    )


def parse_price(text):
    """Только значение отдельного ценового блока и его собственные единицы."""
    value, units = _number_and_unit(text)
    if value is None or value < 0:
        return {}
    units = "".join(units.split())
    multiplier = 1
    for currency, factor in (("тыс.руб.", 1000), ("т.р.", 1000), ("руб.", 1), ("руб", 1), ("₽", 1)):
        if units.startswith(currency):
            units = units[len(currency):]
            multiplier = factor
            break
    else:
        return {}
    basis = "total"
    for token in ("закв.м.", "/кв.м.", "закв.м", "/кв.м",
                  "зам^2", "/м^2", "зам²", "/м²", "зам2", "/м2"):
        if units.startswith(token):
            basis = "per_sqm"
            units = units[len(token):]
            break
    if basis == "total":
        for token in ("засотку", "/сотку", "/сотка", "засот.", "/сот.", "засот", "/сот"):
            if units.startswith(token):
                basis = "per_sqm"
                units = units[len(token):]
                multiplier /= 100
                break
    periods = {"": None, "/мес.": "month", "/мес": "month",
               "вмесяц": "month", "замесяц": "month", "/месяц": "month",
               "вмес.": "month", "вмес": "month", "замес.": "month", "замес": "month",
               "вгод": "year", "загод": "year", "/год": "year", "/г.": "year"}
    if basis == "total" and units in ("завсё", "завсе"):
        units = ""
    if units not in periods:
        return {}
    return {"price": round(value * multiplier, 2), "price_basis": basis,
            "rent_period": periods[units]}


def parse_price_block(text):
    main, _, remainder = text.partition("(")
    price = parse_price(main)
    rate = parse_price(remainder.partition(")")[0])
    if rate.get("price_basis") == "per_sqm":
        if not price:
            return rate
        if price["price_basis"] == "total":
            price.update(source_price_per_m2=rate["price"],
                         source_price_per_m2_rent_period=rate["rent_period"])
    return price


def _is_house_token(token):
    token = token.strip(",.;")
    return bool(token) and token[0].isdigit() and all(
        char.lower() in HOUSE_CHARS for char in token)


def _split_street_house(value):
    """Отделяем номер дома вместе с корпусом/строением от названия улицы."""
    tokens = sanitize_text(value).split()
    while tokens and tokens[0].lower() in STREET_TYPE_WORDS:
        tokens.pop(0)
    if not tokens:
        return None, None
    # Суффикс строения относится к дому, а не к улице или отдельному дому.
    suffix_index = len(tokens)
    for index in range(1, len(tokens)):
        token = tokens[index].lower()
        for marker in ("стр.", "стр", "строение", "корп.", "корп", "корпус"):
            if token == marker or (token.startswith(marker) and
                                   _is_house_token(token[len(marker):])):
                if _is_house_token(tokens[index - 1]):
                    suffix_index = index
                break
        if suffix_index != len(tokens):
            break
    suffix = tokens[suffix_index:]
    tokens = tokens[:suffix_index]
    house = None
    if _is_house_token(tokens[-1]):
        house = tokens.pop().strip(",.;")
    if house and suffix:
        house = " ".join([house, *suffix])
    if house and tokens and tokens[-1].lower() in ("д.", "дом"):
        tokens.pop()
    street = sanitize_text(" ".join(tokens)).strip(" ,.;")
    if not street or street.lower() in STREET_TYPE_WORDS:
        return None, house
    if street.lower().startswith(("д.", "с.", "г.", "пос.", "рп.", "ст.", "х.")):
        return None, house
    return street, house


def _skip_address_chunk(value):
    text = sanitize_text(value)
    if not text:
        return True
    lower = text.lower()
    if lower in ("область", "край", "республика"):
        return True
    if lower.endswith((" область", " район", " край")):
        return True
    if lower.strip(" .") in KNOWN_CITIES:
        return True
    if lower.startswith(NON_STREET_PREFIXES):
        return True
    return _settlement_from_chunk(text) is not None


def split_address(value):
    """Улица и дом из адреса, в том числе с посёлком, скобками и «стр»."""
    address = sanitize_text(value)
    if not address:
        return None, None
    chunks = (address.replace("(", "\n").replace(")", "\n")
              .replace(";", "\n").replace(",", "\n").split("\n"))
    street, house = None, None
    for chunk in chunks:
        if _settlement_from_chunk(chunk):
            tokens = sanitize_text(chunk).split()
            if len(tokens) > 1 and _is_house_token(tokens[-1]):
                house = tokens[-1].strip(",.;")
            continue
        if _skip_address_chunk(chunk):
            continue
        candidate_street, candidate_house = _split_street_house(chunk)
        if candidate_street:
            street = candidate_street
            if candidate_house:
                house = candidate_house
                break
        elif candidate_house:
            house = candidate_house
            break
    return street, house


def _settlement_name(rest):
    words = []
    for word in rest.split():
        token = word.strip(",.;")
        if not token or any(char.isdigit() for char in token):
            break
        if token.lower() in SETTLEMENT_STOP_WORDS or token.lower().endswith("район"):
            break
        words.append(token)
        if len(words) >= 4:
            break
    return " ".join(words) if words else None


def _settlement_from_chunk(value):
    text = sanitize_text(value)
    if not text:
        return None
    lower = text.lower()
    for prefix, canonical in SETTLEMENT_PREFIXES:
        if lower.startswith(prefix):
            name = _settlement_name(text[len(prefix):])
            if name:
                return f"{canonical} {name}"
    return KNOWN_CITIES.get(lower.strip(" ."))


def settlement_from_address(value):
    """Населённый пункт из адресной строки: «пос. Кисловка», «село X», «(Северск)»."""
    address = sanitize_text(value)
    if not address:
        return None
    chunks = address.replace("(", ",").replace(")", ",").replace(";", ",").split(",")
    for chunk in chunks:
        settlement = _settlement_from_chunk(chunk)
        if settlement:
            return settlement
    return None



class SourceError(Exception):
    """Ожидаемая ошибка настройки, сети или формата ответа."""


def operations(operation):
    return ("sale", "rent") if operation == "both" else (operation,)


def property_kinds(args):
    kind = getattr(args, "property_type", "commercial")
    return PROPERTY_VIEWS if kind == "both" else (kind,)


def new_listing(source, ext_id, url, operation, *, checked_at=None):
    return {
        "source": source, "external_id": str(ext_id), "url": url,
        "checked_at": checked_at or now_dt(), "check_status": None,
        "notes": [], "operation_kind": operation, "object_view": VIEW_COMMERCIAL,
    }


def normalize_listing(record):
    raw_type = sanitize_text(record.get("object_type_raw"))
    record["object_type"] = OBJECT_TYPES.get(raw_type.lower(), raw_type or None)
    area = area_to_m2(to_float(record.get("area_raw")), record.get("area_unit_raw"))
    record["area_m2"] = area
    record["price_per_m2"] = None
    record.setdefault("source_price_per_m2", None)
    record.setdefault("source_price_per_m2_rent_period", None)
    total = record.get("price")
    if record.get("price_basis") == "per_sqm" and total is not None:
        record["source_price_per_m2"] = total
        record["source_price_per_m2_rent_period"] = record.get("rent_period")
    if area and isfinite(area) and record.get("price_basis") == "total" and total is not None and total >= 0:
        rate = total / area
        if isfinite(rate):
            record["price_per_m2"] = round(rate, 2)
    if record.get("operation_kind") != "rent":
        record["rent_period"] = None
        record["source_price_per_m2_rent_period"] = None
    elif record["source_price_per_m2"] is not None and record["source_price_per_m2_rent_period"] is None:
        record["source_price_per_m2_rent_period"] = record.get("rent_period")
    return record


def address_fields(address):
    address = sanitize_text(address)
    street, house = split_address(address)
    settlement = settlement_from_address(address)
    parts = [part.strip() for part in address.split(",")]
    region = next((part for part in parts if part.lower().endswith(" область")), None)
    if not region and settlement in KNOWN_CITIES.values():
        region = "Томская область"
    district = next((part for part in parts if part.lower().endswith(" район")), None)
    return {
        "address_raw": address or None, "street": street, "house_number": house,
        "settlement": settlement, "region": region, "district_or_okrug": district,
    }
