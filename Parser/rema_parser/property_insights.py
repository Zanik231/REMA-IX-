"""Локальная сверка объявлений. В отчёт попадают только заранее заданные формулировки."""
from collections import defaultdict

from . import photo_matches, visual_evidence
from .renovation import normalize_renovation_state

AMENITIES = {
    "heating": "Отопление", "gates": "Ворота", "separate_entrance": "Отдельный вход",
    "shop_windows": "Витрины", "parking": "Парковка", "water": "Водоснабжение",
    "sewer": "Канализация", "ventilation": "Вентиляция", "electricity": "Электричество",
    "security": "Охрана", "loading": "Погрузка и разгрузка", "air_conditioning": "Кондиционирование",
    "first_line": "Первая линия", "traffic": "Высокий трафик",
}
WORDS = {
    name:key for key,names in {
        "heating": "отопление отопления отоплением отапливается отапливаются отапливаемый отапливаемая отапливаемое",
        "gates": "ворота ворот воротами",
        "shop_windows": "витрина витрины витрин витринами",
        "parking": "парковка парковку парковки парковкой автопарковка автостоянка автостоянки стоянка машино-места",
        "water": "водоснабжение водоснабжения водоснабжением водопровод водопровода водой вода воды воду хвс гвс",
        "sewer": "канализация канализации канализацией водоотведение водоотведения",
        "ventilation": "вентиляция вентиляции вентиляцией",
        "electricity": "электричество электричества электричеством электроснабжение электроснабжения электроэнергия",
        "security": "охрана охраны охраной охрану",
        "loading": "пандус пандуса пандусом",
        "air_conditioning": "кондиционер кондиционеры кондиционера кондиционеров кондиционирование кондиционирования",
    }.items() for name in names.split()
}
HYPOTHETICAL = ("можно","возможн","возможен","планиру","предстоит","рядом","поблизости","неподалеку",
                "вблизи","подключени","подключить","нужно","необходимо","будет","будут","проект",
                "перспектив","подвести","провести","опциональн","жела")
STATES = {
    "condition": {
        "требуется ремонт": ("требуется ремонт","нужен ремонт","под ремонт","требует ремонта",
                             "требуется капитальный ремонт","нужен капитальный ремонт","требует капитального ремонта",
                             "требуется косметический ремонт","нужен косметический ремонт","требует косметического ремонта"),
        "хорошее": ("хороший ремонт","хорошее состояние","хорошем состоянии","сделан косметический ремонт",
                    "выполнен косметический ремонт","ремонт не требуется","не требует ремонта"),
        "отличное": ("отличное состояние","отличном состоянии","свежий ремонт","новый ремонт","отличный ремонт"),
        "удовлетворительное": ("удовлетворительное состояние","удовлетворительном состоянии"),
    },
    "finish": {
        "без отделки": ("без отделки","без внутренней отделки"),
        "черновая": ("черновая отделка","черновой отделкой","черновой отделке"),
        "предчистовая": ("предчистовая отделка","предчистовой отделкой","предчистовой отделке","white box"),
        "чистовая": ("чистовая отделка","чистовой отделкой","чистовой отделке"),
        "стандартная": ("стандартная отделка","стандартный ремонт","типовой ремонт"),
        "улучшенная": ("дизайнерская отделка","дизайнерский ремонт","премиальная отделка","улучшенная отделка"),
    },
}
RENOVATION = {
    "требуется ремонт": ("condition", "требуется ремонт"),
    "в хорошем состоянии": ("condition", "хорошее"),
    "в отличном состоянии": ("condition", "отличное"),
    "черновая отделка": ("finish", "черновая"),
}
MEASUREMENTS = {
    "area": ("Площадь, м²",("общая площадь помещения","общая площадь объекта","общая площадь")),
    "power": ("Мощность, кВт",("выделенная мощность","электрическая мощность","мощность")),
    "floor": ("Этаж",("этаж помещения:","этаж:")),
    "floors": ("Этажность",("этажность здания:","этажность:")),
}


def _measurements(text):
    """Только подписанные величины с однозначными единицами, без диапазонов и пересчёта частей."""
    values = defaultdict(set)
    if not text:
        return values
    text = text[:30000].casefold().replace("кв. м","м²").replace("кв.м","м²")
    for line in text.replace(";","\n").replace(". ","\n").splitlines():
        line = " ".join(line.split()).strip(" -—•.").replace(" :",":")
        for field, (_, labels) in MEASUREMENTS.items():
            label = next((name for name in labels if line.startswith(name)), None)
            if not label:
                continue
            tail = line[len(label):].lstrip(" :")
            if field in ("floor","floors"):
                number = tail.partition(" из ")[0].strip()
                if not number.removeprefix("-").isdecimal() or len(number)>3:
                    continue
            else:
                number = tail.rstrip().removeprefix("- ").replace(",",".")
                units = ("м²","м2","кв м") if field=="area" else ("квт",)
                unit = next((key for key in units if number.endswith(key)),None)
                if unit is None:
                    continue
                number = number[:-len(unit)].strip()
                if (not number.replace(".","",1).isdecimal() or len(number)>9
                        or len(number.partition(".")[2])>2):
                    continue
            values[field].add(float(number))
    return {k:v for k,v in values.items() if len(v)==1}


def _amenity(word, previous, following):
    if word in WORDS:
        if word.startswith("вод") and previous in ("до","у","из","возле"):
            return None
        return WORDS[word]
    if word.startswith("вход") and (previous.startswith(("отдельн","собственн")) or following=="отдельный"):
        return "separate_entrance"
    if previous.startswith("тепл") and word.startswith(("склад","бокс","помещени","мастерск")):
        return "heating"
    if previous.startswith("витринн") and word.startswith(("окн","остеклен")):
        return "shop_windows"
    if previous.startswith("охраняем") and word.startswith("территори"):
        return "security"
    if previous in ("зона","зоны") and word in ("разгрузки","погрузки"):
        return "loading"
    if previous in ("первая","первой","1-я") and word in ("линия","линии"):
        return "first_line"
    if previous.startswith(("высок","интенсивн","больш")) and word.startswith(("трафик","проходимост")):
        return "traffic"
    return None


def _negative(before, after):
    if after and after[0].startswith(("нет","отсутству")):
        return True
    if len(after)>=2 and after[0]=="не" and after[1].startswith(("работа","предусмотрен","проведен","подключен","име")):
        return True
    if before and before[-1].startswith(("центральн","газов","подземн","собственн","сво","горяч","холодн","отдельн")):
        before = before[:-1]
    return (bool(before and before[-1] in ("нет","без","не","отсутствует","отсутствуют"))
            or len(before)>=2 and before[-2]=="не" and before[-1].startswith(("подключен","проведен","предусмотрен","работа")))


def _extract(text):
    """Фиксируем явную полярность. Молчание в описании не означает отсутствия."""
    values = defaultdict(set)
    if not text:
        return values
    text = text[:30000].casefold().replace("ё","е").replace(" но ",";").replace(" однако ",";")
    text = text.translate(str.maketrans(".,;!?\r:", "\n\n\n\n\n\n ")).replace(" — "," ").replace(" - "," ")
    for fragment in text.splitlines():
        words = fragment.split()
        if not words or any(w.startswith(HYPOTHETICAL) for w in words):
            continue
        phrase = " " + " ".join(words) + " "
        if " по границе " in phrase or " в шаговой доступности " in phrase:
            continue
        last, negative = 0, False
        for i,word in enumerate(words):
            prev = words[i-1] if i else ""
            after = words[i+1:i+3]
            following = after[0] if after else ""
            key = _amenity(word,prev,following)
            if key:
                before = words[max(last,i-3):i]
                negative = _negative(before,after) or (negative and before in (["и"],["или"],["ни"]))
                values[key].add(not negative)
                last = i+1
            if (word.startswith("неотапливаем") or
                    prev.startswith("холодн") and word in ("склад","бокс","помещение","ангар")):
                values["heating"].add(False)
            if word=="вход" and (prev in ("совместный","общий") or following in ("совместный","общий")):
                values["separate_entrance"].add(False)
        if any(w.startswith(("ремонт","состоян","отделк","box")) for w in words):
            for key, levels in STATES.items():
                for label, alternatives in levels.items():
                    for alt in alternatives:
                        prefix, hit, _ = phrase.partition(" "+alt+" ")
                        if hit and not prefix.endswith((" не"," нет"," без")):
                            values[key].add(label)
                            break
    return values


def _describe(row, description=None, renovation=None):
    """Используем только фиксированные подписи. Исходный текст и контакты не сохраняем."""
    sources = [("описание", {**_extract(description), **_measurements(description)}),
               ("заголовок", _extract(row.get("title")))]
    facts = {}
    if isinstance(row.get("entrance"), bool):
        facts["separate_entrance"] = {row["entrance"]}
    state = RENOVATION.get(normalize_renovation_state(renovation))
    if state:
        facts[state[0]] = {state[1]}
    for key in MEASUREMENTS:
        if key in sources[0][1] and type(row.get(key)) in (int,float):
            facts[key] = {row[key]}
    sources.insert(0, ("характеристики", facts))
    observations = defaultdict(list)
    for source, fields in sources:
        for key, values in fields.items():
            observations[key].extend((source, val) for val in sorted(values))
    return observations


def attach(cur, rows, *, cache_dir=None):
    """Выгрузить из той же транзакции только нужные для сравнения факты."""
    if not rows:
        return
    from .observation_cache import ObservationCache
    cache = ObservationCache(cache_dir)
    by_id = {row["id"]: row for row in rows}
    cur.execute("""
        SELECT s.id_supply,s.description_text,to_jsonb(d)->>'renovation_state' AS renovation
        FROM market_supply s LEFT JOIN LATERAL (
            SELECT * FROM spec_market_deal
            WHERE id_supply=s.id_supply ORDER BY id_market_deal LIMIT 1
        ) d ON true
        WHERE s.id_supply=ANY(%s::bigint[])
    """, (list(by_id),))
    for item in cur:
        row = by_id[item["id_supply"]]
        row["_observations"] = cache.describe(_describe, row, item.get("description_text"), item.get("renovation"))
    cache.commit()


def _family(field, value):
    # Уровень качества и стадия ремонта — разные характеристики.
    if field == "condition" and value in ("хорошее", "отличное", "удовлетворительное"):
        return "готово"
    if field == "finish":
        return "подготовка" if value in ("без отделки", "черновая", "предчистовая") else "готово"
    return value


def _plan_conflicts(row, plan):
    if not plan or plan.get("confidence",0) < 80:
        return
    for label, key, field in (("Площадь", "area", "area_m2"), ("Этаж", "floor", "floor"), ("Этажность", "floors", "floors_total")):
        current, proposed = row.get(key), plan.get(field)
        if current is None or proposed is None or current == proposed:
            continue
        if key == "area" and abs(current - proposed) <= max(1, current*.05):
            continue
        yield f"{label} · в характеристиках {current:g}, на плане № {plan['photo']} вероятно {proposed:g}"


def _summarize(row, observations):
    vision = row.get("vision") or {}
    result = {}
    signals, pros, cons = {}, [], []
    conflicts = list(_plan_conflicts(row, vision.get("plan")))
    photo_issues = visual_evidence.issues(row)
    if photo_issues:
        result["photo_issues"] = photo_issues
        conflicts.extend(photo_issues)
    for name in ("grade","finish","condition","separate_entrance","shop_windows","gates"):
        feat = (vision.get("features") or {}).get(name)
        if not feat or feat.get("confidence",0)<80:
            continue
        key = "finish" if name == "grade" else name
        if name == "finish" and feat["value"] == "требуется ремонт":
            key = "condition"
        observations[key].append((f"фото № {feat['photo']}, предположение", feat["value"]))
    for field, evidence in observations.items():
        source, value = evidence[0]
        if field in MEASUREMENTS:
            if len(evidence)==2:
                delta = abs(value - evidence[1][1])
                if delta > (max(1,value*.05) if field=="area" else 0):
                    conflicts.append(f"{MEASUREMENTS[field][0]} · характеристики — {value:g}, "
                                     f"описание — {evidence[1][1]:g}")
            continue
        if len({_family(field,v) for _,v in evidence}) > 1:
            name = AMENITIES[field] if field in AMENITIES else ("Отделка" if field=="finish" else "Ремонт")
            labels = {True:"есть", False:"нет"}
            explanations = [f"{src} — {labels.get(val,val)}" for src,val in evidence]
            conflicts.append(f"{name} · " + ", ".join(dict.fromkeys(explanations)))
            continue
        if field in ("finish","condition"):
            result[field] = f"{value} ({source})"
        if not any(src in ("описание","заголовок") for src,_ in evidence):
            continue
        if field in AMENITIES:
            signals[field] = value
            label = AMENITIES[field]
            if value:
                pros.append(label)
            else:
                cons.append(f"{label} — нет")
        if field == "condition":
            if value in ("отличное","хорошее"):
                pros.append("Отличное состояние" if value=="отличное" else "Хорошее состояние")
            elif value == "требуется ремонт":
                cons.append("Требуется ремонт")
        if field == "finish" and value in ("черновая","без отделки"):
            cons.append("Нет чистовой отделки")
    for key, item in (("pros",pros),("cons",cons),("signals",signals),("conflicts",conflicts)):
        if item:
            result[key] = item
    return result


def enrich(rows, audit, directory, *, limit=1200, segments=None):
    """Вызывать после проверки актуальности фото и до расчёта метрик."""
    for row in rows:
        observed = row.pop("_observations", None)
        if observed is None and row.get("insights"):
            continue
        insight = _summarize(row, observed if observed is not None else _describe(row))
        if insight:
            row["insights"] = insight
        else:
            row.pop("insights", None)
    stats = {}
    if directory is not None and audit and audit.get("index"):
        stats = photo_matches.enrich(rows, audit, directory, limit=limit, segments=segments)
    visual_evidence.gallery_checks(rows)
    return stats


def _money(amount):
    return f"{round(amount):,}".replace(",", " ")+" ₽"


def _brief(r):
    """Короткое заключение по фактам снимка. Не пересказываем рекламный текст."""
    data = r.get("insights") or {}
    title = r.get("purpose") or r.get("type")
    if not title or title=="Не указано":
        title = "Земля" if r.get("category")=="Земля" else "Коммерческий объект"
    area = r.get("area")
    if area and area>0:
        title += f", {area:g} м²".replace(".",",")
    lines = [title+"."]
    if "transient" in r.get("tags",()):
        lines.append("Последняя проверка не удалась. Снятие не подтверждено.")
    elif not r.get("active"):
        lines.append("Снято с размещения. Дата и цена сделки неизвестны.")
    elif r.get("stale"):
        lines.append("Сначала стоит подтвердить актуальность объявления.")
    elif r.get("price_issue"):
        lines.append("До сравнения с рынком требуется сверить цену.")
    elif r.get("op")=="rent" and r.get("price") and r.get("period") not in ("month","year"):
        lines.append("Период оплаты требует уточнения.")
    elif r.get("unit") and area and area>0:
        price = round(r["unit"]*area)
        amount = _money(price)+(" в месяц" if r.get("op")=="rent" else "")
        estimate = r.get("estimate")
        if estimate and estimate.get("mid",0)>0:
            gap = round((price/estimate["mid"]-1)*100)
            direction = "выше" if gap>0 else "ниже"
            note = f"на {abs(gap)}% {direction} медианы" if gap else "на уровне медианы"
            lines.append(f"Цена {amount}, {note} по выборке из {len(estimate['ids'])} аналогов.")
        else:
            lines.append(f"Цена {amount}. Надёжной оценки по аналогам пока нет.")
    else:
        lines.append("Сравнимая ставка не определена.")
    if data.get("pros"):
        lines.append("Преимущества · " + ", ".join(x.lower() for x in data["pros"][:2])+".")
    if data.get("conflicts"):
        lines.append("Нужна сверка. "+data["conflicts"][0]+".")
    elif data.get("cons"):
        lines.append("Ограничения · " + ", ".join(data["cons"][:2])+".")
    elif r.get("similar"):
        lines.append("Есть похожие фото в других объявлениях. Сопоставьте объекты.")
    return " ".join(lines)


def summarize(rows):
    """Строится после расчёта диапазона и контроля актуальности."""
    for row in rows:
        row["brief"] = _brief(row)
