"""Общие поля объявления и нормализация значений."""
from datetime import date, datetime, timedelta, timezone
from itertools import count
from math import isfinite
from .geography import address_review, CITIES as KNOWN_CITIES, clean, is_cheremoshniki, is_zone, locality, street_parts, validated_address, PLACEHOLDERS, TOMSK_CITY
from .materials import wall_material
from .quality import measurement_number, normalize_fields
from .land_purpose import enrich as enrich_land
from .property_types import OBJECT_TYPES, normalize_object_type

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
AREA_UNITS = {
    "м2": ("sq_m", 1), "м²": ("sq_m", 1), "м^2": ("sq_m", 1),
    "кв.м": ("sq_m", 1), "кв.м.": ("sq_m", 1),
    "га": ("hectare", 10000), "га.": ("hectare", 10000),
    "гектар": ("hectare", 10000), "гектара": ("hectare", 10000), "гектаров": ("hectare", 10000),
    "сот": ("sotka", 100),
    "сот.": ("sotka", 100), "сотка": ("sotka", 100),
    "сотки": ("sotka", 100), "соток": ("sotka", 100),
}

# Городские районы Томска: если населённый пункт не указан явно, это г. Томск.
TOMSK_CITY_DISTRICTS = {
    "советский район", "ленинский район", "октябрьский район", "кировский район",
}
SETTLEMENT_STOP_WORDS = {
    "ул", "ул.", "улица", "переулок", "проспект", "пр-т", "пр-кт", "пр.", "тракт",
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


def coordinate_pair(latitude, longitude):
    """Координаты одного наблюдения можно использовать только вместе."""
    lat = latitude if isinstance(latitude, float) else to_float(latitude)
    lon = longitude if isinstance(longitude, float) else to_float(longitude)
    if lat is not None and lon is not None and -90 <= lat <= 90 and -180 <= lon <= 180:
        return lat, lon
    return None, None


def _split_number_and_unit(value):
    text = sanitize_text(value)
    index = 0
    while index < len(text) and (text[index] in "0123456789.," or text[index].isspace()):
        index += 1
    return text[:index], text[index:].strip().lower()


def _number_and_unit(value):
    number, unit = _split_number_and_unit(value)
    # Удаление всех пробелов превратило бы два разных значения «75 60» в 7560.
    amount = measurement_number(number)
    if amount is None:
        return None, unit
    value = float(amount)
    return (value if isfinite(value) else None), unit


_MEASUREMENT_FIELDS = {
    "высота потолков": "ceiling_height_m",
    "высота потолка": "ceiling_height_m",
    "мощность электросети": "power_kw",
    "электрическая мощность": "power_kw",
    "выделенная мощность": "power_kw",
    "мощность": "power_kw",
    "нагрузка на пол": "floor_load_t_m2",
    "допустимая нагрузка на пол": "floor_load_t_m2",
}


def _measurement_unit(text):
    unit = "".join(text.casefold().split()).replace("²", "2").replace("кв.м.", "м2").replace("кв.м", "м2")
    return unit.replace("нам2", "/м2").replace("kw", "квт")


def building_measurements(fields):
    """Числа из подписанных полей. Единица нужна в подписи или значении."""
    candidates = {}
    for label, raw in fields.items():
        name, _, suffix = label.casefold().partition(",")
        key = _MEASUREMENT_FIELDS.get(name.strip())
        if not key:
            continue
        number, unit = _split_number_and_unit(raw)
        value = measurement_number(number)
        if value is None:
            continue
        declared, unit = _measurement_unit(suffix), _measurement_unit(unit)
        if declared and unit and declared != unit:
            continue
        unit = unit or declared
        if key == "power_kw":
            if unit != "квт" or value != value.to_integral_value() or not 1 <= value <= 2_147_483_646:
                continue
            value = int(value)
        elif key == "ceiling_height_m":
            value = float(value)
            if unit != "м" or not 0.01 <= value <= 99.99:
                continue
        else:
            if unit not in ("т/м2", "кг/м2"):
                continue
            value = float(value)
            if unit == "кг/м2":
                value /= 1000
            if not 0.01 <= value <= 999.99:
                continue
        candidates.setdefault(key, set()).add(value)
    # Разные подписи могут дублировать один параметр. При расхождении
    # оставляем исходное значение из структурированных данных площадки.
    return {key: values.pop() for key, values in candidates.items() if len(values) == 1}


def area_unit_code(unit_raw):
    if not isinstance(unit_raw, str):
        return None
    unit = AREA_UNITS.get("".join(unit_raw.lower().split()))
    return unit[0] if unit else None


def area_to_m2(value, unit):
    if not isinstance(unit, str) or value is None or isinstance(value, bool):
        return None
    conversion = AREA_UNITS.get("".join(unit.lower().split()))
    if not conversion or not 0 < value < 10**10:
        return None
    # total_area NUMERIC(12,2). Маленькая площадь может округлиться в ноль.
    area = round(value * conversion[1], 2)
    return area if 0 < area < 10**10 else None


def now_dt():
    return datetime.now().astimezone()


def publication_timestamp(value):
    """Дата на площадке относится к томскому календарю независимо от настроек сервера."""
    if isinstance(value, str):
        try:
            value = date.fromisoformat(value.strip())
        except ValueError:
            return None
    if isinstance(value, date):
        return datetime.combine(value, datetime.min.time(), tzinfo=TOMSK_TIMEZONE)
    return None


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
        record.get("source_price_per_m2_rent_period", record.get("rent_period"))
        if rate is not None and is_rent else None,
    )


_PRICE_PERIODS = {
    "": None, "/мес.": "month", "/мес": "month", "вмесяц": "month",
    "замесяц": "month", "/месяц": "month", "вмес.": "month", "вмес": "month",
    "замес.": "month", "замес": "month", "вгод": "year", "загод": "year",
    "/год": "year", "/г.": "year",
}
_PRICE_AREAS = {
    prefix + unit: factor
    for factor, units in ((1, ("кв.м.", "кв.м", "квм", "м^2", "м²", "м2")),
                          (100, ("сотку", "сотка", "сот.", "сот", "сотки", "соток")),
                          (10000, ("гектар", "гектара", "гектаров", "га", "га.")))
    for unit in units for prefix in ("за", "/", "за1", "/1")
}
# Длинные пометки идут первыми. «Плюс НДС» тоже заканчивается на «с НДС».
_VAT_SUFFIXES = sorted((
    "сндс", "безндс", "+ндс", "плюсндс", "включаяндс", "невключаяндс", "вт.ч.ндс",
    "сучетомндс", "безучетандс", "ндсвключен", "ндсневключен", "ндснеоблагается",
), key=len, reverse=True)
_PRICE_NOTES = {
    "", "ндс", "торг", "торгвозможен", "возможенторг", "безкомиссии",
    "коммунальныеплатеживключены", "коммунальныеуслугивключены",
}


def without_vat_rate(text):
    """В тексте нижнего регистра «ндс 5% включён» и «ндс включён» равнозначны."""
    if "ндс" not in text or "%" not in text:
        return text
    parts = text.split("ндс")
    for index in range(1, len(parts)):
        rate, percent, rest = parts[index].lstrip().partition("%")
        rate = rate.rstrip()
        if percent and len(rate) <= 2 and rate.isascii() and rate.isdigit():
            parts[index] = " " + rest
    return "ндс".join(parts)


def _price_units(units):
    """Отделяем только явную пометку НДС в конце ценового блока."""
    units = "".join(without_vat_rate(units).split()).replace("ё", "е")
    if "ндс" in units:
        for suffix in _VAT_SUFFIXES:
            if units.endswith(suffix):
                return units[:-len(suffix)].removesuffix(",")
    return units


def parse_price(text):
    """Только значение отдельного ценового блока и его собственные единицы."""
    value, units = _number_and_unit(text)
    return _price_from_units(value, _price_units(units))


def _price_from_units(value, units):
    if value is None or value < 0:
        return {}
    multiplier = 1
    for factor, scales in ((1_000_000, ("миллионов", "миллиона", "миллион", "млн")),
                           (1_000, ("тысячи", "тысяча", "тысяч", "тыс", "т."))):
        scale = next((token for token in scales if units.startswith(token)), None)
        if scale:
            units = units[len(scale):].removeprefix(".")
            multiplier = factor
            break
    # Обязательна явная валюта. Без неё «1,5 млн» может быть указано в другой валюте.
    for currency in ("руб.", "рублей", "рубля", "рубль", "руб", "₽", "р.", "р"):
        if units.startswith(currency):
            units = units[len(currency):]
            break
    else:
        return {}

    # Площадка может поставить период до или после единицы площади.
    basis = "total"
    if units == "завсе":
        units = ""
    if units not in _PRICE_PERIODS:
        for token, area in _PRICE_AREAS.items():
            if units.startswith(token) and units[len(token):] in _PRICE_PERIODS:
                units = units[len(token):]
            elif units.endswith(token) and units[:-len(token)] in _PRICE_PERIODS:
                units = units[:-len(token)]
            else:
                continue
            basis = "per_sqm"
            multiplier /= area
            break
        else:
            return {}
    amount = round(value * multiplier, 2)
    # price_amount и source_price_per_m2 имеют тип NUMERIC(15,2).
    if not 0 <= amount < 10**13:
        return {}
    return {"price": amount, "price_basis": basis, "rent_period": _PRICE_PERIODS[units]}


def parse_price_block(text):
    """«(за м²)» уточняет сумму, «(500 ₽/м²)» задаёт отдельную ставку."""
    if "(" not in text:
        return parse_price(text)
    text = text.strip()
    if text.endswith(")."):
        text = text[:-1]
    main, *annotations = text.split("(")
    value, units = _number_and_unit(main)
    if value is None or not units:
        return {}
    parts = [_price_units(units)]
    rate = None
    for annotation in annotations:
        label, close, tail = annotation.partition(")")
        if not close or not label.strip():
            return {}
        candidate = parse_price(label)
        if candidate:
            if rate or candidate["price_basis"] != "per_sqm":
                return {}
            rate = candidate
        elif (unit := _price_units(label.casefold())) not in _PRICE_NOTES:
            # Единица и период проходят те же проверки, что и без скобок.
            parts.append(unit)
        parts.append(_price_units(tail.casefold()))
    price = _price_from_units(value, "".join(parts))
    if rate:
        if price.get("price_basis") != "total":
            return {}
        price.update(source_price_per_m2=rate["price"],
                     source_price_per_m2_rent_period=rate["rent_period"])
    return price


def remove_old_prices(nodes):
    """Убираем зачёркнутую сумму и её НДС только из ценовых блоков карточки."""
    crossed = ("s", "del", "strike")
    for node in reversed(nodes):
        if node.name in crossed or node.find_parent(crossed):
            node.decompose()
        else:
            for old in reversed(node.find_all(crossed)):
                old.decompose()


def unsupported_rent_period(label):
    """Короткий тариф в соседнем элементе не даёт сохранить сумму без периода."""
    text = sanitize_text(label).casefold().lstrip("( ")
    if text.startswith(("посуточно", "почасово", "понедельно")):
        return True
    for prefix in ("/", "за ", "в "):
        if text.startswith(prefix):
            unit = text[len(prefix):].lstrip().split(" ", 1)[0].rstrip(".,)")
            return unit in ("сут", "сутки", "день", "час", "ч", "нед", "неделю")
    return False


def _is_house_token(token):
    token = token.strip(",.;")
    return bool(token) and token[0].isdigit() and all(
        char.lower() in HOUSE_CHARS for char in token)


def _split_street_house(value):
    """Отделяем номер дома вместе с корпусом/строением от названия улицы."""
    tokens = sanitize_text(value).split()
    for index, word in enumerate(tokens):
        marker, dot, number = word.partition(".")
        if dot and marker.casefold() in ("д", "дом") and _is_house_token(number):
            tokens[index] = number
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
    if (len(tokens) >= 2 and len(tokens[-1]) == 1 and tokens[-1].isalpha()
            and tokens[-2].isdigit()):
        tokens[-2:] = [tokens[-2] + tokens[-1]]
    if _is_house_token(tokens[-1]) and not tokens[-1].lower().endswith(("-я", "-й", "-е")):
        house = tokens.pop().strip(",.;")
    if house and suffix:
        house = " ".join([house, *suffix])
    if house and tokens and tokens[-1].lower() in ("д.", "дом", "дом."):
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
    if lower.startswith(("р-н ", "район ")) or lower.endswith(" обл."):
        return True
    if lower.strip(" .") in KNOWN_CITIES:
        return True
    if lower.startswith(NON_STREET_PREFIXES):
        return True
    return _settlement_from_chunk(text) is not None


def split_address(value):
    """Улица и дом из адреса, в том числе с посёлком, скобками и «стр»."""
    address = clean(value)
    if not address:
        return None, None
    chunks = []
    for part in address.split(","):
        chunk = clean(part)
        # Корпус или строение могут быть отдельным компонентом после номера дома.
        if chunks and chunk.casefold().startswith(("стр.", "стр ", "строение ", "корп.", "корп ", "корпус ")):
            if _split_street_house(chunks[-1])[1]:
                chunks[-1] += " " + chunk
                continue
        chunks.append(chunk)
    chunks = "\n".join(chunks).replace("(", "\n").replace(")", "\n").replace(";", "\n").split("\n")
    street, house = None, None
    for chunk in chunks:
        chunk = clean(chunk)
        prefix, explicit = street_parts(chunk)
        marked = bool(explicit and (not prefix or locality(prefix) or is_cheremoshniki(prefix)))
        if marked:
            chunk = explicit
        if not chunk or is_zone(chunk) or chunk.casefold() in PLACEHOLDERS:
            continue
        if _settlement_from_chunk(chunk):
            tokens = sanitize_text(chunk).split()
            if len(tokens) > 1 and _is_house_token(tokens[-1]):
                house = tokens[-1].strip(",.;")
            continue
        if _skip_address_chunk(chunk):
            continue
        candidate_street, candidate_house = _split_street_house(chunk)
        words = chunk.casefold().split()
        has_street_type = words[0] in STREET_TYPE_WORDS or words[-1] in STREET_TYPE_WORDS
        if candidate_street and (marked or has_street_type or candidate_house):
            street = candidate_street
            if candidate_house:
                house = candidate_house
                break
        elif candidate_house and not candidate_street:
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
    prefix, street = street_parts(text)
    if street:
        text = prefix
    parsed = locality(text)
    if parsed == TOMSK_CITY:
        return parsed
    if parsed:
        kind, _, remainder = parsed.partition(" ")
        name = _settlement_name(remainder)
        if name:
            return TOMSK_CITY if kind == "г." and name.casefold() == "томск" else f"{kind} {name}"
    return None


def settlement_from_address(value):
    """Населённый пункт из адресной строки: «пос. Кисловка», «село X», «(Северск)»."""
    address = sanitize_text(value)
    if not address:
        return None
    chunks = address.replace("(", ",").replace(")", ",").replace(";", ",").split(",")
    settlements = {name.casefold(): name for chunk in chunks if (name := _settlement_from_chunk(chunk))}
    return next(iter(settlements.values())) if len(settlements) == 1 else None



class SourceError(Exception):
    """Ожидаемая ошибка настройки, сети или формата ответа."""


class SourcePaused(SourceError):
    """Обход площадки остановлен до следующего запуска."""

    def __init__(self, message, *, planned=False):
        super().__init__(message)
        self.planned = planned


def listing_pages(max_pages, start=1):
    """В полном сборе конец выдачи определяет сама площадка."""
    return count(start) if max_pages is None else range(start, start + max_pages)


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


def price_consistency(record):
    """Сверяем сумму с независимой ставкой за м². Нельзя сравнивать разные периоды напрямую."""
    if record.get("price_basis") != "total" or any(record.get(k) in
            ("auction_start", "negotiable", "on_request", "unverified", "absent", "parse_error")
            for k in ("price_status", "_price_state")):
        return None
    total, rate, area = (to_float(record.get(k)) for k in ("price", "source_price_per_m2", "area_m2"))
    if not (total and total > 1 and area and area > 0 and rate and rate > 0):
        return None
    period = None
    ratio = 1
    if record.get("operation_kind") == "rent":
        period = record.get("rent_period")
        rate_period = record.get("source_price_per_m2_rent_period")
        if period not in ("month", "year") or rate_period not in ("month", "year"):
            return None
        if period != rate_period:
            ratio = 12 if period == "year" else 1/12
    expected = rate * area * ratio
    if not isfinite(expected):
        return None
    # Учитываем округление ставки площадкой до рубля или копейки.
    rounding = (.5 if rate.is_integer() else .005) * area * ratio
    matched = abs(total - expected) <= max(.01, .05 * total, rounding)
    return dict(status="matched" if matched else "conflict", total=total,
                expected=round(expected, 2), rate=rate, period=period)


def normalize_listing(record, *, independent_rate=False, land_params=None):
    normalize_fields(record)
    if '_address_review' not in record:
        record['_address_review'] = address_review(record)
    record.update(validated_address(record))
    if "latitude" in record or "longitude" in record:
        record["latitude"], record["longitude"] = coordinate_pair(record.get("latitude"), record.get("longitude"))
        if record.get("source") == RU09_SOURCE and (record["latitude"], record["longitude"]) == (0, 0):
            record["latitude"] = record["longitude"] = None
    if "wall_material" in record:
        record["wall_material"] = wall_material(record["wall_material"], strict=True)
    raw_type = sanitize_text(record.get("object_type_raw"))
    record["object_type"] = normalize_object_type(raw_type, record.get("object_view"))
    enrich_land(record, land_params)
    area = area_to_m2(to_float(record.get("area_raw")), record.get("area_unit_raw"))
    record["area_m2"] = area
    record["price_per_m2"] = None
    record.setdefault("source_price_per_m2", None)
    record.setdefault("source_price_per_m2_rent_period", None)
    total = record.get("price")
    if not independent_rate and record.get("price_basis") == "per_sqm" and total is not None:
        record["source_price_per_m2"] = total
        record["source_price_per_m2_rent_period"] = record.get("rent_period")
    if area and isfinite(area) and record.get("price_basis") == "total" and total is not None and total >= 0:
        rate = total / area
        if isfinite(rate):
            record["price_per_m2"] = round(rate, 2)
    if record.get("operation_kind") != "rent":
        record["rent_period"] = None
        record["source_price_per_m2_rent_period"] = None
    elif not independent_rate and record["source_price_per_m2"] is not None and record["source_price_per_m2_rent_period"] is None:
        record["source_price_per_m2_rent_period"] = record.get("rent_period")
    record["_price_check"] = price_consistency(record)
    return record


def address_fields(address):
    address = sanitize_text(address)
    street, house = split_address(address)
    settlement = settlement_from_address(address)
    parts = [part.strip() for part in address.split(",")]
    region = next((part for part in parts if part.lower().endswith(" область")), None)
    if not region and any(part.casefold().rstrip(".") == "томская обл" for part in parts):
        region = "Томская область"
    if not region and settlement in KNOWN_CITIES.values():
        region = "Томская область"
    district = next((part for part in parts if part.lower().endswith(" район")), None)
    return {
        "address_raw": address or None, "street": street, "house_number": house,
        "settlement": settlement, "region": region, "district_or_okrug": district,
    }
