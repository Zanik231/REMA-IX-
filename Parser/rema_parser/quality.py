"""Проверка полей карточек и чисел, извлечённых из описаний."""
from datetime import date
from decimal import Decimal
from .standards import deal_name, finish_material


_VRI = {
    "ИЖС": ("ижс", "под ижс", "для ижс", "индивидуальное жилищное строительство",
            "для индивидуального жилищного строительства", "ижс (индивидуальное жилищное строительство)",
            "индивидуальное жилищное строительство (ижс)", "и.ж.с", "ижс гпзу", "ж1 (ижс)"),
    "ЛПХ": ("лпх", "для лпх", "личное подсобное хозяйство", "для ведения личного подсобного хозяйства",
            "для ведения лпх", "(лпх) для ведения личного подсобного хозяйства",
            "лпх — можно строить дом и прописываться"),
    "Земли сельскохозяйственного назначения": ("сельхозназначения", "сельхозназначение", "схн",
            "земли сельхозназначения", "сельхоз назначения", "с/хоз назначения", "земля сельхозназначения",
            "земли сельскохозяйственного назначения"),
    "Дачное строительство": ("под дачное строительство", "для дачного строительства", "дачное строительство"),
    "Земли населённых пунктов": ("земли населенных пунктов", "земли населённых пунктов"),
    "садоводство": ("садоводство", "для садоводства", "ведение садоводства", "для ведения садоводства",
                     "для ведения гражданами садоводства"),
}
_VRI_NAMES = {alias: name for name, aliases in _VRI.items() for alias in aliases}


def land_use(value, *, from_text=False):
    if not isinstance(value, str):
        return None
    cleaned = " ".join(value.split()).strip(" .;")
    key = cleaned.casefold()
    if key.startswith("(") and key.endswith(")"):
        key = key[1:-1].strip()
    if key in _VRI_NAMES:
        return _VRI_NAMES[key]
    if key in {"-", "утро", "участок", "земельный участок", "дом", "цена договорная",
               "любые цели", "любые виды деятельности", "соцконтракт", "доставка суши",
               "газификация", "дачный сезон", "разрешение", "не облагорожен", "не застроен",
               "в собственности", "широкий (в рамках зоны п-1)", "10 га", "уч. 22", "участок не топит",
               "без построек и насаждений", "рядом газ, водопровод", "для вашего бизнеса",
               "неотапливаемое помещение", "закрытая охраняемая территория", "на берегу старой реки обь",
               "воду из которой можно пить", "с центральными коммуникациями", "возможно под бизнес",
               "разрешение до 16 этажей", "любые цели и любой инвест-проект"} or key.startswith((
                   "все коммуникации", "свет,", "есть выход к", "участок ровный", "можно легко",
                   "документы свежие", "гпзу ", "маленький домик", "для чего:", "ст \"")):
        return None
    if not key or len(cleaned) > 150 or key.count(":") >= 3 or "квт" in key or "соток" in key:
        return None
    # Для текста нужна явная формулировка назначения, а не любой фрагмент описания.
    if from_text and not key.startswith(("для ведения ", "для размещения ", "для строительства ",
                                         "земли сельскохозяйственного назначения", "земли населен",
                                         "земли населён", "сельхозназначения", "ижс ", "лпх ")) and key not in ("снт", "днп"):
        return None
    return cleaned[:1].upper() + cleaned[1:]


def cadastral_number(value):
    numbers = set()
    parts = " ".join(str(value or "").split()).replace(": ", ":").replace(" :", ":")
    for word in parts.replace("№", " ").replace(";", " ").replace(",", " ").split():
        token = word.strip(".()[]")
        if token.count(":") != 3:
            continue
        a, b, c, d = token.split(":")
        if len(a) == len(b) == 2 and len(c) in (6, 7) and len(token) <= 50 and all(
                x.isascii() and x.isdigit() for x in (a, b, c, d)):
            numbers.add(token)
    return numbers.pop() if len(numbers) == 1 else None


def measurement_number(text):
    """Число с десятичной запятой и возможной группировкой тысяч пробелами."""
    integer, separator, fraction = text.strip().replace(",", ".").partition(".")
    groups = integer.split()
    if not groups or not all(group.isascii() and group.isdecimal() for group in groups):
        return None
    if len(groups) > 1 and (len(groups[0]) > 3 or any(len(group) != 3 for group in groups[1:])):
        return None
    fraction = fraction.strip()
    if separator and not (fraction.isascii() and fraction.isdecimal()):
        return None
    return Decimal("".join(groups) + separator + fraction)


def amount_before_unit(prefix):
    """Проверяем число целиком, чтобы из «1 500 кг» нельзя было взять только 500."""
    prefix = prefix.rstrip()
    start = len(prefix)
    while start and prefix[start - 1] in "0123456789., ":
        start -= 1
    token = prefix[start:].lstrip()
    if token.startswith((", ", ". ")):
        token = token[2:]
    return measurement_number(token)


def load_evidence(value, text):
    """Требуем число и единицу нагрузки на площадь, исключаем электрическую мощность."""
    if type(value) not in (int, float, Decimal):
        return False
    line = " ".join((text or "").casefold().split()).replace("²", "2")
    line = line.replace("кв. м", "м2").replace("кв.м", "м2")
    line = line.replace(" на м2", "/м2").replace(" /", "/").replace("/ ", "/")
    parts = line.split("/м2")
    for part, tail in zip(parts, parts[1:]):
        if tail and (tail[0].isalnum() or tail.lstrip().startswith("/")):
            continue
        part = part.rstrip()
        if not any(w in part[-85:] for w in ("нагрузк", "пол ", "пола ", "перекрыти")):
            continue
        unit = next((u for u in ("кг","тонн","тонны","тонна","т") if part.endswith(u)), None)
        if not unit:
            continue
        amount = amount_before_unit(part[:-len(unit)])
        if amount is not None and amount / (1000 if unit == "кг" else 1) == Decimal(str(value)):
            return True
    return False


def year_evidence(value, text):
    words = "".join(ch if ch.isalnum() else " " for ch in (text or "").casefold()).split()
    for i, word in enumerate(words):
        if word != str(value):
            continue
        context = " ".join(words[max(0, i-4):i+4])
        if any(s in context for s in ("построен", "постройк", "год строительства", "в эксплуатацию")):
            return True
    return False


def normalize_fields(record):
    for key, lower, upper in (("building_year",1000,date.today().year+10), ("power_kw",1,2147483646),
                              ("ceiling_height_m",0.01,99.99), ("floors_total",1,2147483646)):
        value = record.get(key)
        if value is not None and (isinstance(value,bool) or not isinstance(value,(int,float,Decimal))
                                  or not lower <= value <= upper):
            record[key] = None
    if "land_vri" in record:
        record["land_vri"] = land_use(record["land_vri"])
    if "finish_type" in record:
        record["finish_type"] = finish_material(record["finish_type"])
    if "deal_type" in record:
        record["deal_type"] = deal_name(record["deal_type"], record.get("operation_kind"))
    if "cadastral_number" in record:
        record["cadastral_number"] = cadastral_number(record["cadastral_number"])
    return record
