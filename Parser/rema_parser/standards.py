"""Нормализуем обозначения без угадывания неизвестных характеристик."""


def key(value):
    return " ".join((value or "").split()).strip(" .;!").casefold().replace("ё", "е")


SALE = "Прямая продажа / Свободная продажа"


def deal_name(value, operation):
    if key(value) in ("прямая продажа", "свободная продажа", key(SALE)):
        return None if operation == "rent" else SALE
    if key(value) in ("субаренда", "прямая аренда") and operation == "sale":
        return None
    return value


def room_name(value):
    label = " ".join((value or "").split()).strip(" .;")
    k = key(label)
    if not k or k.isdigit() or k.endswith("кв.м") or k in {
        "1 этаж", "первый этаж", "цокольный этаж", "2 этаж", "общая площадь",
        "свободной планировки", "кабинетная система", "кабинетная планировка",
        "распашенка", "услуги", "одинарные", "мокрые точки", "бойлер",
        "место для мастера маникюра", "производство легкой промышленности, мастерская",
    } or "cалoн кpасoты" in k:
        return None
    if k in ("зал 10","зал 11"):
        return "Зал №" + k[-2:]
    return {"приемная": "Приёмная", "подсобка": "Подсобное помещение",
            "кабинетов": "Кабинеты", "комната приема пищи": "Комната приёма пищи",
            "кофейню": "Кофейня"}.get(k, label[:1].upper() + label[1:])


def finish_material(value):
    """Тип отделки содержит материалы. Оценка состояния хранится в другом поле."""
    text = " ".join((value or "").split()).strip(" .;")
    k = key(text)
    if k in ("без отделки", "без отделки (под ваш формат)"):
        return "Без отделки"
    if k in ("бетонный пол", "бетонные полы", "бетонные полы — выдерживают нагрузку от станков, техники и оборудования"):
        return "Бетонный пол"
    if k in ("покрашены", "окрашены"):
        return "Покраска"
    if not any(marker in k for marker in (
        "плитк","кафел","гранит","обои","обоя","штукатур","линолеум","ламинат","вагонк",
        "бетон","покраск","покраш","краской","сайдинг","натяжной потолок","панели",
        "армстронг","топпинг","топинг","доска","дощат","гвл","паркет","гипсокартон",
        "кирпич","подвесной потолок","ковролин","побелк","пвх","краска","мозаик"
    )):
        return None
    return text[:1].upper() + text[1:]


def compatible_floors(values, known):
    """Не дополняем фактами модели этаж и этажность, если они противоречат друг другу."""
    floor = values.get("floor", known.get("floor"))
    total = values.get("floors_total", known.get("floors_total"))
    if floor is not None and total is not None and floor > total:
        values.pop("floor", None)
        values.pop("floors_total", None)
