"""Ориентиры для проверки участка. Кадастровые номера и исходные тексты остаются вне HTML."""
from collections import defaultdict
import json
from math import cos, radians
import os
from pathlib import Path

from .cadastre import _number, _pin
from .land_purpose import purpose
from .local_geo import _ring
from .records import VIEW_LAND
from .settings import PROJECT_ROOT


def _usage(value):
    if isinstance(value,str):
        key = " ".join(value.casefold().replace("ё","е").split()).strip(" .")
        return purpose(dict(category=VIEW_LAND, land_vri=key)) or _USES.get(key)


_GPS_LABELS = ("координаты земельного участка", "координаты участка", "координаты")
_VRI_LABELS = ("вид разрешенного использования", "разрешенное использование", "назначение участка",
               "назначение земли", "статус участка", "участок под", "земля под", "ври", "назначение")


def _field(line, labels):
    for name in labels:
        if line.startswith(name) and line[len(name):len(name)+1] in " :№=–—-":
            return line[len(name):].lstrip(" :№=–—-")
    return ""


def _coordinate_pair(value):
    """Только явная пара десятичных градусов в порядке широта, долгота."""
    value = value.strip().rstrip(".").replace("°","")
    for delim in (";",", "," ",","):
        if value.count(delim)!=1:
            continue
        coords = [c.strip().replace(",",".") for c in value.split(delim)]
        if all(c.isascii() and 4<=len(c.partition(".")[2])<=8 and
               all(p.isdigit() for p in (c.partition(".")[0],c.partition(".")[2])) for c in coords):
            return _pin("70:",*coords)


def _numbers(text):
    """Не объединяем номера нескольких участков, включая соседние упоминания."""
    compact = text.replace(": ",":").replace(" :",":")
    for symbol in ("№",",",";","(",")","/"):
        compact = compact.replace(symbol," ")
    numbers = set()
    for word in compact.split():
        if word.count(":")>=3 and (n:=_number(":".join(word.strip(".[]").split(":")[-4:]))):
            numbers.add(n)
    return numbers


_USES = {
    "индивидуальное жилищное строительство": "ИЖС",
    "индивидуального жилищного строительства": "ИЖС",
    "для строительства индивидуального жилого дома": "ИЖС",
    "для индивидуальной жилой застройки": "ИЖС",
    "ведение личного подсобного хозяйства": "ЛПХ",
    "личное подсобное хозяйство": "ЛПХ",
    "для ведения садоводства": "СНТ / ДНП",
    "для ведения дачного хозяйства": "СНТ / ДНП",
    "для ведения сельскохозяйственного производства": "Сельскохозяйственное",
    "для размещения промышленных объектов": "Промышленное",
}


def described_use(text):
    """Только явные формулировки ВРИ. Географическое название не является назначением."""
    values = set()
    lines = text[:16000].casefold().replace("ё","е").replace(";", "\n").replace("•", "\n").replace(". ", "\n")
    for line in lines.splitlines():
        phrase = " ".join(line.split()).strip(" .•–—-")
        if key := _field(phrase,_VRI_LABELS):
            if value := _usage(key):
                values.add(value)
    return values


def _inside_point(number, ring):
    """Выбираем середину отрезка внутри контура, в том числе для вогнутого участка."""
    if not isinstance(ring,list) or not 4<=len(ring)<=4097 or ring[0]!=ring[-1]:
        return
    points = []
    for xy in ring:
        if not isinstance(xy,list) or len(xy)!=2 or not all(type(v) in (float,int) for v in xy):
            return
        if not _pin(number,xy[1],xy[0]):
            return
        points.append(tuple(xy))
    ys = sorted({p[1] for p in points})
    if len(ys)<2 or ys[-1]-ys[0]>.5:
        return
    if len(set(points[:-1]))!=len(points)-1 or max(x for x,_ in points)-min(x for x,_ in points)>.75:
        return
    # Горизонтальная прямая не проходит через вершины.
    y = sum(max(zip(ys,ys[1:]),key=lambda v:v[1]-v[0]))/2
    xs = sorted(a+(c-a)*(y-b)/(d-b) for (a,b),(c,d) in zip(points,points[1:]) if (b>y)!=(d>y))
    if not xs or len(xs)%2:
        return
    x = sum(max(zip(xs[::2],xs[1::2]),key=lambda v:v[1]-v[0]))/2
    pin = _pin(number,y,x)
    if not pin or _ring(pin,points) is not True:
        return
    # Локальная аппроксимация площади нужна только для отсева грубых несовпадений.
    area = abs(sum((a-x)*(d-y)-(c-x)*(b-y) for (a,b),(c,d) in zip(points,points[1:])))
    area *= 111195**2*cos(radians(y))/2
    if 1<=area<10**10:
        return pin, round(area,2)


def _entry(number, feature):
    geometry = feature.get("geometry")
    if not isinstance(geometry,dict) or geometry.get("type")!="Polygon":
        return
    rings = geometry.get("coordinates")
    if not isinstance(rings,list) or len(rings)!=1:
        return
    if result := _inside_point(number,rings[0]):
        return *result, _usage(feature["properties"].get("land_vri"))


def reference(wanted, path=None):
    """Опциональный локальный GeoJSON с простыми контурами WGS84. Не читаем URL."""
    configured = path or os.getenv("REMA_PARCEL_GEOJSON","").strip()
    if not configured or not wanted:
        return {}
    try:
        file = Path(PROJECT_ROOT) / configured
        if file.is_symlink() or file.stat().st_size>64*1024**2:
            raise ValueError
        data = json.loads(file.read_text(encoding="utf-8-sig"))
        if not isinstance(data,dict) or data.get("type")!="FeatureCollection" or not isinstance(data.get("features"),list):
            raise ValueError
        results = defaultdict(set)
        for feature in data["features"]:
            if not isinstance(feature,dict) or not isinstance(feature.get("properties"),dict):
                continue
            number = _number(feature["properties"].get("cadastral_number"))
            if number and number in wanted:
                results[number].add(_entry(number,feature))
        return {key:next(iter(group)) for key,group in results.items() if len(group)==1 and None not in group}
    except (OSError,ValueError,TypeError,OverflowError,RecursionError):
        print("[Участки] Проверьте локальный справочник REMA_PARCEL_GEOJSON.")
        return {}


def collect(row, item, groups):
    """Номер профиля проверяется на противоречия и повторные номера в описании."""
    text = (item.get("description_text") or "")[:16000]
    number = _number(item.get("cadastre"))
    matches = _numbers(text) if ":" in text else set()
    if number:
        matches.add(number)
    land = row.get("category")==VIEW_LAND
    if len(matches)>1 or row.get("lots"):
        if land:
            row["parcel_blocked"] = True
        return
    if not number and land and matches:
        # Не принимаем чужой кадастровый номер из произвольной части описания.
        for line in text.replace(";", "\n").replace(". ", "\n").splitlines():
            key = _field(line.strip().casefold(),("кадастровый номер участка","кадастровый номер","к/н"))
            if key and (parsed:=_number(key.rstrip("."))) in matches:
                number = parsed
    region = (row.get("region") or "").casefold()
    if number and region.startswith("томск") and not number.startswith("70:"):
        if land:
            row["parcel_blocked"] = True
        return
    if number:
        groups[number].append(row)
    if not land:
        return
    values = described_use(text)
    if label := _usage(item.get("land_vri")):
        row["vri_label"] = label
    if values:
        row["land_evidence"] = sorted(values)
    # Без привязки к региону по координатам не угадываем порядок осей.
    if not region.startswith("томск") or text.casefold().count("координат")!=1:
        return
    for line in text.replace(". ", "\n").replace("•","\n").splitlines():
        label = " ".join(line.casefold().split()).removeprefix("gps-").removeprefix("gps ")
        if pin := _coordinate_pair(_field(label,_GPS_LABELS)):
            row["parcel_text"] = list(pin)


def attach_references(groups):
    refs = reference({n for n,items in groups.items() if any(r["category"]==VIEW_LAND for r in items)})
    for number,rows in groups.items():
        if len(rows)>25 or len({r.get("category") for r in rows})!=1:
            for row in rows:
                if row.get("category")==VIEW_LAND:
                    row["parcel_blocked"] = True
            continue
        first = min(r["id"] for r in rows)
        for row in rows:
            if len(rows)>1:
                row["cad_group"] = first
            if row["category"]!=VIEW_LAND or number not in refs:
                continue
            pin,area,vri = refs[number]
            if not row.get("area") or abs(area/row["area"]-1)>.1:
                row["parcel_blocked"] = True
                continue
            row["parcel_map"] = dict(pin=list(pin),vri=vri)
