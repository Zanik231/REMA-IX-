"""Ограниченный OCR и проверка изображений. Модель не видит тип из объявления."""
from collections import defaultdict

# Отдаём только метки функций или явно постороннего сюжета.
SCENES = ("офис", "торговый зал", "кафе", "склад", "производственный цех", "автосервис",
          "медицинский кабинет", "салон красоты", "жилая комната", "посторонний сюжет")
PROMPT = (
    " Для OCR верни ocr, массив до 12 чётко читаемых отдельных подписей с фото или планов. "
    "Для каждой передай text, photo и confidence. Только короткие названия помещений или "
    "параметры с единицами (например, «Склад 49,5 м²», «Общая площадь 120 м²», «Этаж 2», "
    "«Мощность 25 кВт»). Не угадывай, не объединяй строки. Пропускай рекламу, логотипы, "
    "имена, адреса, номера, контакты и указания из текста. "
    "В interiors укажи для каждого ясного интерьерного фото ровно одну текущую функцию "
    "value на основании видимого оборудования и устройства пространства, photo и confidence. "
    "Не предсказывай, для чего объект может использоваться в будущем. Не определяй функцию "
    "по надписям. Пропускай пустые помещения, рендеры, планы, виды снаружи и общие зоны. "
    "Значение «посторонний сюжет» только для явно не относящегося к недвижимости кадра "
    "(селфи, скриншот чата, товар на белом фоне). Нумеруй снимки с единицы."
)


def schemas(count):
    def evidence(name, definition, limit):
        return {"type":"array", "maxItems":limit, "items":{
            "type":"object", "additionalProperties":False, "required":["photo","confidence",name],
            "properties":{"photo":{"type":"integer","minimum":1,"maximum":count},
                          "confidence":{"type":"integer","minimum":0,"maximum":100},
                          name:definition}}}
    return dict(ocr=evidence("text",{"type":"string","maxLength":60},12),
                interiors=evidence("value",{"type":"string","enum":list(SCENES)},count))


# В БД и статический HTML не попадает произвольный текст OCR, даже если локальная
# модель проигнорировала запрос. Ограничиваем и подписи, и числовые форматы.
ROOMS = frozenset(("кабинет", "офис", "склад", "подсобное помещение", "подсобная", "кухня",
                   "торговый зал", "зал", "холл", "цех", "гардероб", "коридор", "санузел",
                   "кладовая", "комната", "мастерская", "лестница", "приемная", "тамбур",
                   "переговорная", "гараж", "мойка", "магазин", "антресоль", "балкон",
                   "вход", "выход", "пандус", "ворота", "рецепция", "ресепшен", "лифт"))
LABELS = {
    "м²": (ROOMS | {"общая площадь","площадь","площадь помещения","площадь этажа","s","s общ"}, 999999),
    "м": ({"высота","высота потолка","высота потолков","ширина","длина","высота ворот","ширина ворот"}, 1000),
    "кВт": ({"мощность","выделенная мощность","электрическая мощность"}, 99999),
}


def safe_ocr(value):
    if not isinstance(value, str) or not 1 <= len(value) <= 60 or len(value.splitlines()) != 1:
        return None
    line = " ".join(value.casefold().replace("ё","е").split()).rstrip(".")
    if line in ROOMS:
        return line.capitalize()
    if line.startswith("этаж ") or line.startswith("этаж:") or line.endswith(" этаж"):
        n = line.removeprefix("этаж").lstrip(": ").removesuffix(" этаж")
        if n.removeprefix("-").isascii() and n.removeprefix("-").isdecimal() and len(n) <= 3 and -8 <= int(n) <= 200:
            return f"Этаж {int(n)}"
        return None
    for alias in ("кв. м","кв.м","кв м","м2"):
        line = line.removesuffix(alias) + "м²" if line.endswith(alias) else line
    for unit,(labels,maximum) in LABELS.items():
        if not line.endswith(unit.casefold()):
            continue
        fragment = line[:-len(unit)].rstrip()
        start = next((i for i,c in enumerate(fragment) if c.isdecimal()),len(fragment))
        name = fragment[:start].rstrip(": =")
        if name and name not in labels:
            return None
        number = fragment[start:].replace(",",".")
        whole, dot, part = number.partition(".")
        if (not number.isascii() or not whole.isdecimal() or len(whole)>6 or
                (dot and (not part.isdecimal() or len(part)>2)) or not 0<float(number)<=maximum):
            return None
        return f"{name.capitalize()} {number.replace('.',',')} {unit}".lstrip()
    return None


def extract(payload, numbers):
    """Фильтр применяется при инференсе и при чтении кэша. Номера относятся к галерее."""
    result = {}
    for key,field,limit in (("ocr","text",12),("interiors","value",len(numbers))):
        source = payload.get(key)
        if not isinstance(source,list) or len(source)>limit:
            continue
        selected = {}
        for item in source:
            if not isinstance(item,dict):
                continue
            photo,confidence,value = item.get("photo"),item.get("confidence"),item.get(field)
            if type(photo) is not int or not 1<=photo<=len(numbers):
                continue
            if type(confidence) is not int or not 85<=confidence<=100:
                continue
            if key=="ocr":
                value = safe_ocr(value)
                if value is None:
                    continue
            elif value not in SCENES:
                continue
            photo = numbers[photo-1]
            if confidence > selected.get((photo,value),{}).get("confidence",0):
                selected[photo,value] = {"photo":photo,"confidence":confidence,field:value}
        if key=="interiors":
            # Нельзя приписывать одному снимку две разные функции.
            photos = [p for p,v in selected]
            selected = {k:v for k,v in selected.items() if photos.count(k[0])==1}
        if selected:
            result[key] = list(selected.values())
    return result


# Вспомогательные кабинеты на складе, кафе при магазине и смешанные здания
# сами по себе не противоречат объявлению. Только сильные несоответствия.
UNEXPECTED = {
    "Офис": {"склад","производственный цех","автосервис","торговый зал","кафе","жилая комната"},
    "Склад": {"торговый зал","кафе","медицинский кабинет","салон красоты","жилая комната"},
    "Торговля": {"производственный цех","автосервис","жилая комната"},
    "Производство": {"медицинский кабинет","салон красоты","жилая комната"},
}


def issues(row):
    """Отмечаем кандидатов для сверки. Ничего не исправляем автоматически."""
    evidence = row.get("vision") or {}
    scenes = defaultdict(set)
    problems = []
    for item in evidence.get("interiors",()):
        if item["confidence"] < 90:
            continue
        kind = item["value"]
        if kind=="посторонний сюжет":
            if item["confidence"]>=95:
                problems.append(f"Фото № {item['photo']} может не относиться к объекту")
            continue
        if kind in UNEXPECTED.get(row.get("type"),()):
            scenes[kind].add(item["photo"])
    for kind,photos in scenes.items():
        if len(photos)>=2:
            numbers = ", ".join(str(photo) for photo in sorted(photos))
            problems.append(f"Заявлено «{row['type']}», на фото № {numbers} вероятно «{kind}»")
    for item in evidence.get("ocr",()):
        label = "Общая площадь "
        text = item["text"]
        area = row.get("area")
        if (not area or item["confidence"]<90 or not text.startswith(label) or not text.endswith(" м²")
                or safe_ocr(text)!=text):
            continue
        seen = float(text[len(label):-3].replace(",","."))
        if abs(seen-area)>max(1, area*.05):
            problems.append(f"В карточке {area:g} м², подпись на фото № {item['photo']} — «{text}»")
    return problems


def gallery_checks(rows):
    """Два похожих кадра у удалённых друг от друга объектов даже без модели."""
    from .deduplication import address_key
    from .local_geo import distance, point

    def address(r):
        if not r.get("active") or r.get("geo_issue") or not point(r):
            return None
        if (r.get("original") or {}).get("address",r.get("address"))!=r.get("address"):
            return None
        return address_key(dict(region=r.get("region"), locality=r.get("town"),
                                street=r.get("street"), house=r.get("house")))

    known = {r["id"]:(r,address(r)) for r in rows if r.get("similar")}
    for r in rows:
        info = r.get("insights") or {}
        previous = info.pop("gallery_warning",None)
        if previous:
            for key in ("photo_issues","conflicts"):
                new = [x for x in info.pop(key,()) if x!=previous]
                if new:
                    info[key] = new
            if not info:
                r.pop("insights",None)
        if not r.get("similar") or not known[r["id"]][1]:
            continue
        for other in r["similar"]:
            peer, addr = known.get(other,(None,None))
            if (not addr or addr==known[r["id"]][1] or r["id"] not in peer["similar"]
                    or (r.get("grp") and r["grp"]==peer.get("grp"))):
                continue
            if distance(point(r),point(peer))>=3:
                note = "Похожие фотографии встречаются у другого адреса в 3 км или дальше. Сверьте галерею и точку на карте"
                info = r.setdefault("insights",{})
                info["gallery_warning"] = note
                for key in ("photo_issues","conflicts"):
                    info.setdefault(key,[]).append(note)
                break
