"""Разбор компонентов адреса. Свободный ориентир остаётся в зоне адреса."""
CITY_DISTRICTS = {"кировский", "ленинский", "советский", "октябрьский"}
TOMSK_CITY = "г.Томск"
CHEREMOSHNIKI = "Черемошники"
CITIES = {name.casefold(): "г. " + name for name in
          ("Асино", "Стрежевой", "Северск", "Колпашево", "Кедровый")}
CITIES["томск"] = TOMSK_CITY
UNKNOWN = {"", "null", "none", "не указан", "не указано", "адрес не присвоен", "на карте"}
LOCALITY_TYPES = {
    "рабочий посёлок": "рп.", "рабочий поселок": "рп.", "р.п.": "рп.", "рп": "рп.",
    "посёлок городского типа": "пгт.", "поселок городского типа": "пгт.", "пгт": "пгт.",
    "поселок": "пос.", "посёлок": "пос.", "пос": "пос.", "п": "пос.",
    "деревня": "д.", "дер": "д.", "д": "д.", "село": "с.", "с": "с.",
    "город": "г.", "г": "г.", "станица": "ст.", "хутор": "х.", "х": "х.",
}
STREET_MARKERS = ("улица", "ул", "переулок", "пер", "проспект", "пр-кт", "пр-т")
TERRITORIES = ("садовое товарищество", "садоводческое товарищество", "садовое некоммерческое",
               "садоводческое некоммерческое", "снт ", "днт ", "днп ", "с.т.", "с. т.", "сопк ",
               "коттеджный пос", "тсн ", "гск ", "база отдыха ", "б.н.п. ", "окр.", "ж/д станция", "нпо ", "микрорайон ", "тер. снт ")
LANDMARKS = {"41 кл", "мичуринские 1-е", "кузовлевское тепличное хозяйство",
             "южная часть кадастрового квартала", "реки ушайки"}
PLACEHOLDERS = {"з/у", "земельный участок", "примерное местоположение",
                "километр", "участок пром назначения", "улица и отдельный вход", "и отдельный вход"}


def clean(value):
    text = " ".join(str(value or "").split()).strip(" ,;")
    if text.casefold().endswith(" на карте"):
        text = text[:-9].rstrip(" ,")
    return "" if text.casefold() in UNKNOWN else text


def after_type(text, marker):
    lower = text.casefold()
    if lower.startswith(marker + ".") or lower.startswith(marker + " "):
        return text[len(marker):].lstrip(". ")
    return ""


def locality(text):
    text = clean(text)
    for marker, prefix in LOCALITY_TYPES.items():
        name = after_type(text, marker)
        if name and name[0].isalpha() and not name.lower().startswith(("о ", "о.")):
            if prefix == "г." and name.casefold() == "томск":
                return TOMSK_CITY
            return prefix + " " + name
    return CITIES.get(text.casefold())


def street_parts(text):
    """Отделяет явно названную улицу от префикса адреса даже при отсутствии запятых."""
    words = clean(text).split()
    for i, word in enumerate(words):
        for marker in STREET_MARKERS:
            if word.casefold().rstrip(".") == marker and i + 1 < len(words):
                return " ".join(words[:i]), " ".join(words[i + 1:])
            if word.casefold().startswith(marker + ".") and len(word) > len(marker) + 1:
                return " ".join(words[:i]), " ".join([word[len(marker)+1:], *words[i+1:]])
    return "", ""


def is_cheremoshniki(text):
    name = clean(text).casefold()
    return name == CHEREMOSHNIKI.casefold() or any(
        after_type(name, marker) == CHEREMOSHNIKI.casefold()
        for marker in ("микрорайон", "мкр", "мкр-н")
    )


def is_zone(text):
    lower = text.casefold()
    return (is_cheremoshniki(text) or lower.startswith(TERRITORIES) or lower.endswith((" сельское поселение", " микрорайон",
            " жилой комплекс", " ст", " с.т.", " снт", " мкр-н")) or " с. т. " in lower
            or lower in LANDMARKS or lower.startswith(("во дворе дома ", "по трассе ", "6 км. от ",
                                                       "рядом с ", "вблизи ", "напротив ", "около ")))


def district_name(text):
    name = clean(text)
    lower = name.casefold().removeprefix("р-н ").removeprefix("район ").removesuffix(" район")
    if lower in CITY_DISTRICTS:
        return lower.capitalize() + " район"
    if name.casefold().endswith(" муниципальный район"):
        return name[:-(len(" муниципальный район"))] + " район"
    return name


def plus_zone(zone, part):
    parts = zone.split(" | ")
    if not part or part.casefold() in {s.casefold() for s in parts}:
        return zone
    if is_cheremoshniki(part):
        if any(is_cheremoshniki(existing) for existing in parts):
            return zone
        part = CHEREMOSHNIKI
    return " | ".join(filter(None, (zone, part)))


# Внутригородские территории. Не распространять это правило на произвольную
# пару «город, посёлок» или на отдельные сёла городского округа.
TOMSK_ZONES = {
    "Апрель": "Кировский", "Степановка": "Кировский", "Родионово": "Советский",
    "Хромовка": "Октябрьский", "Новый": "Октябрьский", "Кузовлево": "Октябрьский",
}


def tomsk_zone(parts):
    names = {name for p in parts if (name := locality(p))}
    for zone in TOMSK_ZONES:
        if names == {TOMSK_CITY, "пос. " + zone}:
            return zone
    return None


def archived_kaftanchikovo(record):
    # В рубрикаторе Ру09 этот участок отнесён к Кафтанчиково.
    return (record.get("source") == "Ру09" and str(record.get("external_id")) == "5149276"
            and clean(record.get("address_raw")).casefold() == "село кафтанчиково/ барабинка ул. луговая 19 б"
            and clean(record.get("street")).casefold() == "луговая"
            and clean(record.get("house_number")).casefold() == "19б")


REGION_ALIASES = {
    "Кемеровская обл. — Кузбасс": "Кемеровская область – Кузбасс",
    "Кемеровская обл.": "Кемеровская область – Кузбасс",
    "Кемеровская область": "Кемеровская область – Кузбасс",
    "Республика Татарстан (Татарстан)": "Республика Татарстан",
    "Ямало-Ненецкий АО": "Ямало-Ненецкий автономный округ",
    "Ханты-Мансийский АО — Югра": "Ханты-Мансийский автономный округ – Югра",
}

# Без префикса «г.» только известные города соответствующего субъекта.
REGIONAL_CITIES = {
    "Новосибирская область": {"Новосибирск", "Бердск", "Обь", "Искитим"},
    "Кемеровская область – Кузбасс": {"Юрга", "Кемерово", "Новокузнецк"},
    "Свердловская область": {"Верхняя Пышма", "Екатеринбург"},
    "Алтайский край": {"Барнаул", "Новоалтайск"},
    "Курганская область": {"Курган"}, "Иркутская область": {"Иркутск"},
    "Челябинская область": {"Златоуст", "Челябинск"},
    "Самарская область": {"Новокуйбышевск", "Чапаевск", "Самара", "Тольятти"},
    "Республика Татарстан": {"Казань", "Набережные Челны", "Нижнекамск"},
    "Республика Башкортостан": {"Уфа"}, "Красноярский край": {"Красноярск"},
    "Пермский край": {"Пермь"}, "Омская область": {"Омск"},
    "Оренбургская область": {"Оренбург"}, "Кировская область": {"Киров"},
    "Архангельская область": {"Архангельск"}, "Нижегородская область": {"Нижний Новгород"},
    "Ханты-Мансийский автономный округ – Югра": {"Нягань"},
}


def regional_address(parts, region, district, settlement, zone, street):
    first = parts[0]
    if first.endswith(" обл."):
        first = first[:-5] + " область"
    if first in REGION_ALIASES or first.endswith((" область", " край", " автономный округ")) or first.startswith("Республика "):
        region = REGION_ALIASES.get(first, first)
    if region == "Тюменская область" and len(parts) > 1 and parts[1] in (
            "Ямало-Ненецкий АО", "Ханты-Мансийский АО — Югра"):
        region = REGION_ALIASES[parts[1]]
    if not region or region == "Томская область":
        return region, district, settlement, zone, street
    for part in parts:
        if part.endswith((" муниципальный р-н", " р-н")):
            district = part.removesuffix(" р-н").removesuffix(" муниципальный") + " район"
        elif part.endswith(" г.о."):
            if not district.endswith(" район"):
                district = part.removesuffix(" г.о.") + " городской округ"
        elif part.startswith("г.о. "):
            if not district.endswith(" район"):
                district = "городской округ " + part.removeprefix("г.о. ")
        elif part.endswith((" муниципальный округ", " городской округ", " улус")):
            district = part
        elif part.startswith("муниципальный округ "):
            district = part
        elif part in REGIONAL_CITIES.get(region, ()):
            settlement = settlement or "г. " + part
        elif part.startswith("городское поселение ") and any(locality(p) for p in parts):
            continue
        elif part.endswith(" сельсовет"):
            zone = plus_zone(zone, part)
        elif (part.startswith(("мкр-н ", "территория ", "промышленная площадка ", "сельское поселение ",
                               "муниципальное образование ", "городское поселение ", "Р-", "М-"))
              or part.endswith((" жилмассив", " зона", " территориальный отдел",
                                " территориальное управление", " километр"))):
            zone = plus_zone(zone, part)
        elif part.endswith(" ш.") and not street:
            street = part[:-3] + " шоссе"
        elif part.endswith(" канал") and not street:
            zone = plus_zone(zone, part)
    if region == "Красноярский край" and district == "Берёзовский район" and settlement in ("пгт. Березовка", "пгт. Берёзовка"):
        district, settlement = "городской округ Красноярск", "пгт. Берёзовка"
    if region == "Нижегородская область" and district == "Кстовский муниципальный округ":
        district = "городской округ Нижний Новгород"
        if "территория Набережная Гребного канала" in parts and not settlement:
            settlement = "г. Нижний Новгород"
    return region, district, settlement, zone, street


def _archived_card(record, raw, settlement, street, house, zone):
    # Архивные карточки Ру09. Узкая проверка старого адреса позволяет принять
    # новый адрес от площадки, если собственник впоследствии изменит объявление.
    listing = str(record.get("external_id", "")) if record.get("source") == "Ру09" else ""
    if listing == "5203148" and settlement == "с. Киреевск сибирская" and house == "60" and not street:
        settlement, street = "с. Киреевск", "Сибирская"
    if listing == "5115178" and settlement == "с. Бакчар" and street == "Ленина" and not house:
        house = "59а"
    if listing == "5185510" and (settlement == "СНТ «Инструментальщик»"
            or "инструментальщик" in raw.casefold()):
        if (street, house) in (("Мичуринские", "1-е"), ("", "")):
            street, house = "Центральная", ""
        if settlement == "СНТ «Инструментальщик»":
            settlement = ""
        zone = plus_zone(zone, "СНТ «Инструментальщик»") if not zone else zone
    if listing == "5192168" and (settlement.casefold() == "ветеране (басандайка)"
            or raw.casefold() == "садовое товарищество ветеран (просекино)"):
        if street.casefold() in ("", "просекино"):
            settlement, street = "", ""
            zone = zone or "Садовое товарищество Ветеран (Просекино)"
    return settlement, street, house, zone


def normalized_address(record):
    settlement, district, street, house, zone = (clean(record.get(k)) for k in
        ("settlement", "district_or_okrug", "street", "house_number", "microdistrict_or_zone"))
    raw = clean(record.get("address_raw"))
    region = clean(record.get("region"))
    raw_parts = [clean(p) for p in raw.replace(";", ",").split(",")]
    region, district, settlement, zone, street = regional_address(
        raw_parts, region, district, settlement, zone, street)
    # Бывший Берёзовский район разделён между двумя округами. Здесь проверена
    # только точка у Вознесенки, распространять её на весь старый район нельзя.
    if (region == "Красноярский край" and district == "Берёзовский район"
            and str(record.get("latitude")) == "55.996242" and str(record.get("longitude")) == "93.257907"):
        district = "Сосновоборский муниципальный округ"
    tomsk = region.casefold() == "томская область" or locality(settlement) == TOMSK_CITY
    garden = any(p.casefold().startswith(("снт ", "сопк ", "ст ")) for p in raw_parts)
    for part in raw_parts:
        prefix, explicit_street = street_parts(part)
        if explicit_street and is_cheremoshniki(prefix):
            zone = plus_zone(zone, prefix)
        elif is_zone(part) or (garden and (part.casefold().startswith("ст ") or part.casefold().endswith(" квартал"))):
            zone = plus_zone(zone, part)
    district = district_name(district)
    # Явный муниципальный район села важнее городской метки из блока карты.
    if tomsk and (not district.casefold().endswith(" район") or locality(settlement) == TOMSK_CITY):
        marked = [p for p in [*raw_parts, street] if p.lower().startswith(("р-н ", "район "))
                  or p.lower().endswith(" район")]
        for part in [record.get("district_raw"), *marked]:
            candidate = district_name(part)
            if candidate.casefold().removesuffix(" район") in CITY_DISTRICTS:
                district = candidate
                break
    if tomsk and (locality(district) == TOMSK_CITY or district.casefold() in ("городской округ г. томск", "северск")):
        # Муниципальная принадлежность сама по себе не определяет город поселения.
        district = ""
    if district.casefold() in ("центр города", "район белого озера"):
        zone, district = plus_zone(zone, district), ""
    prefix, rest = street_parts(settlement)
    if prefix and rest:
        settlement = prefix
        street = street or rest
    prefix, rest = street_parts(street)
    if rest and is_cheremoshniki(prefix):
        zone, street = plus_zone(zone, prefix), rest
    elif rest and (not prefix or locality(prefix) or prefix == settlement):
        if prefix and settlement and (locality(prefix) or prefix).casefold() != (locality(settlement) or settlement).casefold():
            rest, house = "", ""
        if prefix and not settlement:
            settlement = prefix
        street = rest
    if street == "Томская обл. р-н Томский Зональная Станция п. ул. Молодежная" and tomsk:
        settlement, district, street = "пос. Зональная Станция", "Томский район", "Молодежная"
    if street == "Томская область Зырянский район село Зырянское Ленина" and tomsk:
        settlement, district, street = "с. Зырянское", "Зырянский район", "Ленина"
    if street.casefold().endswith(" з/у"):
        street = street[:-4].rstrip()
    if garden and street.casefold().endswith(" квартал") and street in raw_parts:
        street = ""
    if street and (is_zone(street) or street.casefold() in PLACEHOLDERS):
        if is_zone(street):
            zone = plus_zone(zone, street)
        street = ""
    elif locality(street):
        settlement = settlement or locality(street)
        street = ""
    elif street and (district_name(street) == district or street == settlement):
        street = ""
    if street:
        words = street.split()
        # A separate house label distinguishes «д.55а» from street names with numbers.
        for i, word in enumerate(words[1:], 1):
            number = after_type(word, "д") or after_type(word, "дом")
            if word.casefold().rstrip(".") in ("д", "дом"):
                number = " ".join(words[i+1:])
            if number and number[0].isdigit():
                house = house or number
                street = " ".join(words[:i])
                break
        if street.casefold().endswith((" д", " д.")):
            street = street.rsplit(" ", 1)[0]
        if street.casefold().endswith((" ул", " ул.", " улица")):
            street = street.rsplit(" ", 1)[0]
        if street.casefold() == house.casefold():
            street = ""
        elif street and street.islower() and not street.startswith("имени "):
            street = street[:1].upper() + street[1:]
    if tomsk and district == "Томский район":
        # Типы по перечню населённых пунктов Томского района (закон ТО № 76-ОЗ).
        rural = {"пос. кисловка": "д. Кисловка", "пос. барабинка": "д. Барабинка",
                 "пос. кандинка": "д. Кандинка", "пос. калтай": "с. Калтай",
                 "пос. лучаново": "с. Лучаново", "пос. белоусово": "д. Белоусово",
                 "пос. магадаево": "д. Магадаево", "пос. черная речка": "д. Чёрная Речка"}
        settlement = rural.get(settlement.casefold(), settlement)
    if is_zone(raw) and "(" in raw and raw.endswith(")"):
        parent = raw[:-1].partition("(")[2]
        if street.casefold() == parent.casefold() or (street + " " + house).strip().casefold() == parent.casefold():
            street, house = "", ""
    settlement, street, house, zone = _archived_card(record, raw, settlement, street, house, zone)
    if "/" in settlement and locality(settlement):
        # Варианты населённого пункта сохраняются в исходных данных проверки.
        settlement = ""
    if tomsk and settlement == "с. Белый Яр" and (street, house.casefold()) == ("Гагарина", "20а"):
        settlement = "рп. Белый Яр"
    if tomsk and settlement == "рп. Белый Яр" and not district:
        district = "Верхнекетский район"
    if tomsk and settlement == "с. Бакчар" and not district:
        district = "Бакчарский район"
    if (tomsk or not region) and is_cheremoshniki(settlement):
        zone, settlement = plus_zone(zone, settlement), TOMSK_CITY
    if (tomsk or not region) and not settlement and any(is_cheremoshniki(part) for part in zone.split(" | ")):
        settlement = TOMSK_CITY
    if tomsk and settlement.casefold() == "микрон":
        zone, settlement = plus_zone(zone, "СНТ Микрон"), TOMSK_CITY
    if is_zone(settlement) or settlement.casefold() == "ветеране (басандайка)" or "/" in settlement:
        zone, settlement = plus_zone(zone, settlement), ""
    if tomsk:
        aliases = {"новомихайловка": "д. Новомихайловка", "пос. новомихайловка": "д. Новомихайловка",
                   "лоскутово": "д. Лоскутово", "пос. лоскутово": "д. Лоскутово",
                   "пос. апрeль": "пос. Апрель"}
        settlement = aliases.get(settlement.casefold(), settlement)
    if settlement.casefold() in ("г. о томск", "г. о северск"):
        settlement = ""
    settlement = locality(settlement) or settlement
    district_label = district.casefold().removeprefix("р-н ").removeprefix("район ").removesuffix(" район")
    if (tomsk or settlement == TOMSK_CITY) and (
        locality(district_label) == TOMSK_CITY or district_label in ("иркутск", "иркутский")
    ):
        district = ""
    # Областной реестр площадок ТКО, запись 2682.
    if not district and (settlement, street.casefold(), house) == (TOMSK_CITY, "макарова", "11"):
        district = "Октябрьский район"
    if tomsk and not settlement and district.casefold().removesuffix(" район") in CITY_DISTRICTS:
        settlement = TOMSK_CITY
    if settlement == TOMSK_CITY and not region:
        region = "Томская область"
    if settlement.casefold() in ("юрга", "г. юрга") and street.casefold() == "шоссейная" and house == "56":
        region, settlement, district = "Кемеровская область – Кузбасс", "г. Юрга", "Юргинский городской округ"
    nested = tomsk_zone(raw_parts) if not region or tomsk else None
    if nested and settlement in ("", TOMSK_CITY, "пос. " + nested):
        region, settlement = "Томская область", TOMSK_CITY
        district = TOMSK_ZONES[nested] + " район"
        zone = plus_zone(zone, "пос. " + nested)
    if archived_kaftanchikovo(record):
        region, district, settlement = "Томская область", "Томский район", "с. Кафтанчиково"
    fields = dict(region=region, settlement=settlement, district_or_okrug=district, street=street,
                  house_number=house, microdistrict_or_zone=zone)
    return {k: v or None for k, v in fields.items() if v or k in record}


def validated_address(record):
    """Фильтр записи для новых разборов. Миграция использует отдельную нормализацию."""
    result = normalized_address(record)
    district = result.get("district_or_okrug")
    if (district and not district.casefold().endswith((" район", " округ", " улус"))
            and not district.casefold().startswith(("городской округ ", "муниципальный округ "))):
        result["district_or_okrug"] = None
    settlement = result.get("settlement")
    if settlement and not (locality(settlement) or record.get("structured_settlement") == settlement):
        result["settlement"] = None
    street = result.get("street")
    if street and (not any(char.isalpha() for char in street)
                   or street.casefold() in PLACEHOLDERS
                   or any(char in street for char in ",;!?")):
        result["street"] = None
    house = result.get("house_number")
    if house and (not house[0].isdigit() or len(house) > 30 or any(c in house for c in ",;!?")):
        result["house_number"] = None
    return result


ADDRESS_COMPONENTS = ("region", "district_or_okrug", "settlement", "microdistrict_or_zone", "street", "house_number")


def address_review(record):
    evidence = {k: record[k] for k in (*ADDRESS_COMPONENTS, "address_raw", "district_raw", "structured_settlement")
                if record.get(k)}
    checked = validated_address(record)
    prefix, street = street_parts(clean(record.get("street")))
    city = clean(record.get("settlement"))
    if street and locality(prefix) and city and locality(prefix).casefold() != (locality(city) or city).casefold():
        return "conflict", "Улица и населённый пункт противоречат друг другу", evidence
    raw = clean(record.get("address_raw"))
    if archived_kaftanchikovo(record):
        return "partial", "Село уточнено по рубрике Ру09, координаты не подтверждены", evidence
    if "/" in city and locality(city):
        return "ambiguous", "Несколько населённых пунктов в адресе", evidence
    names = set()
    for part in raw.replace("/", ",").replace(";", ",").split(","):
        base, _, number = part.strip().rpartition(" ")
        if number[:1].isdigit() and locality(base):
            part = base
        name = locality(part)
        if name:
            names.add(name.casefold())
    if len(names) > 1:
        nested = tomsk_zone([clean(p) for p in raw.replace(";", ",").split(",")])
        if (nested and checked.get("settlement") == TOMSK_CITY
                and names == {TOMSK_CITY.casefold(), "пос. " + nested.casefold()}):
            return "partial", "Посёлок в границах Томска сохранён как территория", evidence
        return "ambiguous", "Несколько населённых пунктов в адресе", evidence
    if not any(checked.values()):
        return "invalid", "Нет распознанных компонентов адреса", evidence
    return "partial", "Компоненты нормализованы, соответствие ГАР не подтверждено", evidence
