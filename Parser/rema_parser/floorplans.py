"""Выбор и валидация планировок. Читаем только подписи, без пересчёта по масштабу."""
from math import isfinite


MAX_ROOMS = 20
MIN_CONFIDENCE = 80
MAX_AREA = 1_000_000
MAX_SIDE = 1_000

PROMPT = (
    "Если на фото есть поэтажный план или планировка, выбери один самый читаемый чертёж. "
    "Только для него прочти числовые подписи и верни plan с photo и confidence. "
    "area_m2 — явно указанная общая площадь объекта в м², floor — номер изображённого этажа, "
    "floors_total — явно указанное количество этажей в здании. Не путай эти два числа. "
    "rooms — до 20 неповторяющихся комнат этого плана. Для каждой укажи подписанную площадь "
    "area_m2 в м² и/или пару подписанных размеров length_m и width_m в метрах. Размеры в "
    "миллиметрах переведи в метры лишь при явно указанных единицах. Не вычисляй площадь "
    "по размерам, не измеряй линии на картинке. Не путай площадь с номером комнаты. "
    "Не переноси цифры с адресов, рекламных надписей и ценников. Не объединяй разные "
    "планы или этажи. Пропусти неразборчивые поля. Без подписанных данных пропусти plan."
)


def line_score(image):
    """Приоритет светлой схемы с длинными горизонтальными и вертикальными штрихами."""
    small = image.convert("L")
    small.thumbnail((192, 192))
    w, h = small.size
    if min(w, h) < 40:
        return 0
    hist = small.histogram()
    if sum(hist[215:]) < .48*w*h or sum(hist[:145]) < .005*w*h:
        return 0
    pixels = small.tobytes()

    def strokes(lines, length):
        hits = 0
        threshold = max(10, length//6)
        for line in lines:
            run = 0
            for value in line:
                run = run+1 if value < 170 else 0
                if run >= threshold:
                    hits += 1
                    break
        return hits

    horizontal = strokes((pixels[y*w:(y+1)*w] for y in range(h)), w)
    vertical = strokes((pixels[x::w] for x in range(w)), h)
    if min(horizontal, vertical) < 2:
        return 0
    return min(horizontal, vertical) * sum(hist[215:]) / (w*h)


def schema(count):
    area = {"type": "number", "minimum": .01, "maximum": MAX_AREA}
    side = {"type": "number", "minimum": .01, "maximum": MAX_SIDE}
    room = {"type": "object", "additionalProperties": False, "properties": {
        "area_m2": area, "length_m": side, "width_m": side}}
    return {"type": "object", "additionalProperties": False, "required": ["photo", "confidence"],
            "properties": {
                "photo": {"type": "integer", "minimum": 1, "maximum": count},
                "confidence": {"type": "integer", "minimum": 0, "maximum": 100},
                "area_m2": area, "floor": {"type": "integer", "minimum": -10, "maximum": 200},
                "floors_total": {"type": "integer", "minimum": 1, "maximum": 200},
                "rooms": {"type": "array", "maxItems": MAX_ROOMS, "items": room}}}


def _number(value, maximum):
    if type(value) in (float, int) and .01 <= value <= maximum and isfinite(value):
        return round(value, 3)


def _room(data):
    if not isinstance(data, dict):
        return None
    area = _number(data.get("area_m2"), MAX_AREA)
    length = _number(data.get("length_m"), MAX_SIDE)
    width = _number(data.get("width_m"), MAX_SIDE)
    room = {}
    if area:
        room["area_m2"] = area
    if length and width:
        # Значительное расхождение бывает у непрямоугольных комнат. Оставляем
        # прочитанную площадь, не пытаемся исправлять или вычислять стороны.
        if not area or abs(length*width-area) <= max(.2, area*.15):
            room.update(length_m=length, width_m=width)
    return room or None


def validated(data, numbers):
    """Модель видит номера 1…3. В отчёте нужны настоящие номера фото в галерее."""
    if not isinstance(data, dict):
        return None
    index, confidence = data.get("photo"), data.get("confidence")
    if type(index) is not int or not 1 <= index <= len(numbers):
        return None
    if type(confidence) is not int or not MIN_CONFIDENCE <= confidence <= 100:
        return None
    result = {}
    area = _number(data.get("area_m2"), MAX_AREA)
    if area:
        result["area_m2"] = area
    floor, total = data.get("floor"), data.get("floors_total")
    if type(floor) is int and -10 <= floor <= 200:
        result["floor"] = floor
    if type(total) is int and 1 <= total <= 200:
        result["floors_total"] = total
        if result.get("floor", 0) > total:
            del result["floor"], result["floors_total"]
    rooms = data.get("rooms")
    if isinstance(rooms, list) and 1 <= len(rooms) <= MAX_ROOMS:
        clean = [room for item in rooms if (room := _room(item))]
        # Проверяем подписанные площади и пары размеров, не подставляя расчётные числа.
        footprint = sum(r.get("area_m2") or r["length_m"] * r["width_m"] for r in clean)
        if clean and (not area or footprint <= area*1.05):
            result["rooms"] = clean
    if result:
        return dict(photo=numbers[index-1], confidence=confidence, **result)
    return None
