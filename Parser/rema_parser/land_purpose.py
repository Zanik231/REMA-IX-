"""Назначение земли по явно указанным данным. Категория земель хранится отдельно."""
from .property_types import type_key
from .quality import land_use


# В заголовках Авито СНТ и ДНП часто объединены. Уточнять форму товарищества
# при такой подписи нельзя. Более точное значение отдельного поля сохраняется.
_GARDEN = "СНТ / ДНП"
_INDUSTRIAL = "Промышленное"
_AGRICULTURE = "Сельскохозяйственное"
_COMMERCIAL = "Коммерческое"
_ALIASES = {
    "ИЖС": ("ижс", "под ижс", "для ижс", "и.ж.с", "для индивидуального жилищного строительства"),
    "ЛПХ": ("лпх", "под лпх", "для лпх", "для ведения лпх", "личное подсобное хозяйство (лпх)"),
    _GARDEN: ("снт,днп", "днп,снт", "снт/днп", "днп/снт", "снт и днп",
              "снт/днп (дачное строительство)"),
    "СНТ": ("снт", "в снт", "ведение садоводства (снт)", "мичуринский участок", "садовый участок"),
    "ДНП": ("днп", "в днп", "дачный участок"),
    "Садоводство": ("садоводство", "ведение садоводства", "для садоводства"),
    "Дачное строительство": ("дачное строительство", "для дачного строительства"),
    _INDUSTRIAL: ("промназначения", "промназначение", "пром. назначения", "пром назначения",
                  "промышленного назначения", "промышленная земля", "промышленный участок",
                  "земли промышленности", "земли промышленного назначения", "промышленная зона",
                  "под производство", "для размещения производства", "для производственной деятельности"),
    _AGRICULTURE: ("под с/х деятельность", "сельхозпашня", "для сельхозпроизводства",
                   "сельхозпроизводство", "сельскохозяйственное производство",
                   "для сельскохозяйственного производства", "сельхозназначения", "сельхозназначение",
                   "земли сельскохозяйственного назначения", "земли сельхозназначения"),
    _COMMERCIAL: ("коммерческое назначение", "коммерческого назначения", "коммерческий участок",
                  "для коммерческой деятельности"),
}


def _key(value):
    text = type_key(value).strip(" .;")
    return text.replace(" /", "/").replace("/ ", "/").replace(", ", ",")


_NAMES = {_key(alias): name for name, aliases in _ALIASES.items() for alias in (name, *aliases)}
_LABELS = {"вид разрешенного использования", "разрешенное использование", "ври",
           "назначение земли", "назначение участка", "статус участка", "целевое назначение"}


def named_use(value):
    """Точное совпадение целого поля или отдельной подписи."""
    key = _key(value)
    return _NAMES.get(key) or _NAMES.get(_key(land_use(value, from_text=True)))


def _title(value):
    text = type_key(value).strip(" .")
    if text.endswith(")"):
        prefix, opening, label = text[:-1].partition("(")
        if opening and "участ" in prefix:
            return named_use(label)
    for start in ("земельный участок ", "участок ", "земельный участок, ", "участок, "):
        if text.startswith(start):
            body = text[len(start):]
            use = named_use(body)
            if not use and "," in body:
                # Подпись назначения рядом с площадью. Адрес «СНТ Сосна» не подходит.
                before, _, after = body.partition(",")
                if after.lstrip()[:1].isdigit():
                    use = named_use(before)
                elif before[:1].isdigit():
                    use = named_use(body.rpartition(",")[2])
            return use
    return named_use(text)


def _description(value):
    # Не принимаем соседний адрес СНТ, возможный перевод в ИЖС, рекламу других участков.
    for line in str(value or "").replace("•", "\n").replace(";", "\n").splitlines():
        name, sep, body = line.partition(":")
        if sep and type_key(name) in _LABELS:
            yield body


def _resolve(row, params=None):
    if row.get("category", row.get("object_view")) != "Земля":
        return None, None
    explicit = [(row.get("land_vri"), "site")]
    explicit.extend((v, "parameters") for k,v in (params or {}).items() if type_key(k) in _LABELS)
    values = [(named_use(v), source) for v,source in explicit]
    values.extend(((named_use(row.get("type") or row.get("object_type")), "type"),
                   (_title(row.get("title")), "title")))
    values.extend((named_use(v), "description") for v in _description(row.get("description")))
    candidates = {name for name, _ in values if name}
    if len(candidates) > 1:
        # Категория «земли сельхозназначения» может уточняться ВРИ.
        if (candidates <= {_GARDEN, "Садоводство", "СНТ", "Дачное строительство", "ДНП",
                           "ЛПХ", _AGRICULTURE}
                and all(source == "type" for name, source in values if name == _AGRICULTURE)):
            candidates.discard(_AGRICULTURE)
        if candidates <= {_GARDEN, "Садоводство", "СНТ", "Дачное строительство", "ДНП"}:
            candidates.discard(_GARDEN)
    if len(candidates) != 1:
        return None, "conflict" if candidates else None
    return next((name, source) for name, source in values if name in candidates)


def purpose(row):
    """Группа сравнения объявлений. Без назначения или при противоречии возвращаем None."""
    name, _ = _resolve(row)
    if name in ("СНТ", "ДНП", "Садоводство", "Дачное строительство"):
        return _GARDEN
    return name


def enrich(record, params=None):
    """Не заменять исходные категорию и ВРИ значением из описания."""
    if record.get("object_view") != "Земля":
        return
    name, source = _resolve(record, params)
    if source == "conflict":
        record["_land_vri_conflict"] = True
    if record.get("land_vri"):
        return
    explicit = {use for k, value in (params or {}).items() if type_key(k) in _LABELS
                and (use := named_use(value) or land_use(value, from_text=True))}
    if len(explicit) == 1:
        # При конфликте с заголовком сохраняем первичное поле, а сравнение
        # повторно проверит оба источника и откажется от неопределённой группы.
        record["land_vri"] = explicit.pop()
        record["_land_vri_source"] = "parameters"
    elif not explicit and name and source in ("title", "description"):
        record["land_vri"] = name
        record["_land_vri_source"] = source
