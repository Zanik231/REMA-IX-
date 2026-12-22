"""Период конкретной цены ru09. Совпадение двух сумм без календарной единицы его не доказывает."""
from .records import _number_and_unit, area_to_m2, parse_price_block, price_consistency, sanitize_text, to_float, unsupported_rent_period

PAYMENT_FIELDS = ("период оплаты", "периодичность оплаты", "период платежей", "период цены",
                  "периодичность арендной платы", "периодичность внесения арендной платы",
                  "условия оплаты", "периодичность платежей", "расчётный период", "период платежа",
                  "расчетный период", "периодичность внесения платежей", "частота оплаты",
                  "порядок внесения арендной платы", "период расчета аренды")
PERIODS = {
    "ежемесячно": "month", "ежемесячная": "month", "помесячно": "month",
    "месяц": "month", "за месяц": "month", "в месяц": "month", "раз в месяц": "month",
    "каждый месяц": "month", "мес": "month", "ежегодно": "year", "ежегодная": "year",
    "за год": "year", "год": "year", "в год": "year", "раз в год": "year", "каждый год": "year",
    "один раз в месяц": "month", "1 раз в месяц": "month", "один раз в год": "year", "1 раз в год": "year",
}
LABELS = ("стоимость аренды", "цена аренды", "оплата за аренду", "арендная плата",
          "общая стоимость офисного блока", "стоимость", "цена", "аренда", "плата за аренду",
          "общая стоимость", "арендный платеж", "арендный платёж", "ставка аренды",
          "арендная ставка", "стоимость аренды помещения", "ставка", "аренда помещения",
          "размер арендной платы", "стоимость аренды офиса", "стоимость аренды склада",
          "базовая арендная ставка", "арендная плата за помещение", "аренда за всё помещение")
MONTHLY = ("плата в месяц", "аренда в месяц", "цена в месяц", "аренда за месяц",
           "ежемесячный платеж", "ежемесячный платёж", "месячная арендная плата",
           "ежемесячная арендная плата", "месячная аренда", "стоимость в месяц",
           "стоимость аренды в месяц", "арендная плата в месяц", "аренда в мес.",
           "ежемесячная стоимость аренды", "месячная ставка аренды",
           "ежемесячная плата за аренду", "аренда ежемесячно", "арендная плата за месяц",
           "ежемесячная оплата", "месячный платеж за аренду", "в месяц за аренду")
ANNUAL = ("арендная плата в год", "аренда в год", "стоимость аренды в год", "годовая арендная плата")
RATE_LABELS = {
    f"{label} за {unit}{period}": f" за {unit}{period}"
    for label in ("ставка", "ставка аренды", "стоимость аренды", "аренда", "цена")
    for unit in ("м²", "м2", "кв.м", "кв. м", "кв.м.", "1 м²", "1 кв.м", "1 кв.м.", "сотку", "га")
    for period in ("", " в месяц", " в год")
}
PRICE_FIELDS = set(LABELS + MONTHLY + ANNUAL).union(RATE_LABELS)


def _close(total, expected):
    return abs(total - expected) <= max(.01, total * .005)


def _lines(text):
    """Начало поля или предложения, не произвольное число в тексте."""
    for line in text.replace("•","\n").replace(";","\n").splitlines():
        line = sanitize_text(line).casefold().strip(" ·-–—")
        if not line:
            continue
        yield line
        for i, char in enumerate(line[:-1]):
            if char in ".!?" and line[i+1] == " ":
                yield line[i+2:i+162]


def _quote(label, value):
    # За периодом могут идти условия оплаты. Не отбрасываем единицы площади!
    value = value.strip().replace("т.р ", "т.р. ").replace("ежемесячно", "в месяц")
    value = value.replace("помесячно", "в месяц").replace("ежегодно", "в год")
    for marker in ("+", ", ", " (коммунал", " без коммунал", " включая коммунал", " плюс "):
        value = value.partition(marker)[0].strip()
    for marker in ("в месяц.", "в мес.", "/мес.", "/месяц.", "в год.", "/год."):
        prefix, sep, suffix = value.partition(marker)
        if sep and suffix and suffix.startswith(" ") and not suffix.lstrip().startswith(
                ("/", "за ", "с м", "на м", "м²", "м2", "кв", "в год", "в мес")):
            value = prefix + marker
            break
    for prefix in ("составляет ", "составит ", "в размере ", "равна "):
        if value.startswith(prefix):
            value = value[len(prefix):]
            break
    for term in ("месяц","год"):
        for prefix in ("за один", "за 1", "в один", "в 1", "каждый"):
            value = value.replace(f" {prefix} {term}", f" в {term}")
    if label in RATE_LABELS:
        value += RATE_LABELS[label]
    terms = parse_price_block(value.rstrip("."))
    if not terms:
        return None
    implied = "month" if label in MONTHLY else "year" if label in ANNUAL else None
    if implied and terms["rent_period"] not in (None, implied):
        return None
    terms["rent_period"] = terms["rent_period"] or implied
    return terms


def area_quote(line):
    """Указанная площадь и непосредственно следующая за ней строка тарифа."""
    for group in (("аренда ", "сдается ", "сдаётся ", "сдам "),
                  ("офис", "помещение", "склад", "участок", "блок", "лот", "площадь", "кабинет", "зал", "павильон")):
        for label in group:
            if line.startswith(label) and (label.endswith(" ") or line[len(label):len(label)+1] in " :–—-№"):
                line = line[len(label):].lstrip(" :–—-")
                break
    if line.startswith("№"):
        ident,_,line = line[1:].strip().partition(" ")
        if not ident.rstrip(":").isdecimal():
            return
        line = line.lstrip(" :–—-")
    line = line.removeprefix("площадью ")
    if not line or not line[0].isdecimal():
        return
    value,tail = _number_and_unit(line)
    for unit in ("кв. м.", "кв. м", "кв.м.", "кв.м", "м²", "м2", "сотки", "соток", "сотка", "сот.", "сот", "га"):
        if tail.startswith(unit) and (area := area_to_m2(value,unit)):
            remainder = tail[len(unit):].strip()
            if remainder[:1] in (":","–","—","-","="):
                remainder = remainder[1:].strip()
            elif remainder.startswith(("по ", "за ")):
                remainder = remainder[3:].strip()
            else:
                continue
            for label in ("цена", "аренда", "стоимость"):
                if remainder.startswith(label):
                    remainder = remainder[len(label):].lstrip(" :–—-")
                    break
            if remainder:
                return area, remainder


def _evidence(line, record, structured):
    name, _, value = line.partition(":")
    if structured and name.strip() in PAYMENT_FIELDS:
        period = PERIODS.get(value.strip().rstrip("."))
        if period:
            return period, "conditions"
    area = to_float(record.get("area_m2"))
    price = to_float(record.get("price"))
    labels = LABELS + MONTHLY + ANNUAL
    if name.strip() in RATE_LABELS:
        labels = (name.strip(),)
    if area and area > 0:
        labels += (f"аренда всех {area:g} м²",)
        # Привязка тарифа к явно указанной площади, а не к произвольной
        # сумме в рекламе. Валюта и период обязательны, как в обычной цене.
        pair = area_quote(line)
        if pair and pair[0] == area:
            line = "аренда: " + pair[1]
    for label in labels:
        if not line.startswith(label) or line[len(label):len(label)+1] not in " :–—-":
            continue
        quote = _quote(label, line[len(label):].lstrip(" :–—-"))
        if not quote or not quote["rent_period"]:
            continue
        period, amount = quote["rent_period"], quote["price"]
        if quote["price_basis"] == record["price_basis"] and amount == price:
            return period, "conditions" if structured else "description"
        if (quote["price_basis"] == "per_sqm" and record["price_basis"] == "total"
                and area and area > 0 and _close(price,amount*area)):
            rate = to_float(record.get("source_price_per_m2"))
            if rate is None or _close(amount,rate):
                return period, "conditions_rate" if structured else "description_rate"
    return None, None


def infer(record):
    """Возвращает только доказанный период исходной цены и основание для него."""
    price = to_float(record.get("price"))
    if (record.get("operation_kind") != "rent" or not price or price <= 1
            or record.get("price_basis") not in ("total","per_sqm")
            or record.get("_price_state") not in (None,"listed","confirmed")):
        return None, None
    conditions = record.get("_rent_conditions") or ()
    description = record.get("description") or ""
    text = sanitize_text("\n".join([description,*conditions])).casefold()
    words = text.replace("/", " / ").split()
    if (any(unsupported_rent_period(" ".join(words[i:i+2])) for i in range(len(words)))
            or "в квартал" in text or "за квартал" in text):
        return None, None
    evidence = {}
    for block, structured in (("\n".join(conditions), True),(description, False)):
        for line in _lines(block):
            period, source = _evidence(line, record, structured)
            if period:
                evidence.setdefault(period, source)
    rate_period = record.get("source_price_per_m2_rent_period")
    if rate_period in ("month","year") and record["price_basis"] == "total":
        for period in ("month","year"):
            check = price_consistency(dict(record,rent_period=period))
            if check and _close(check["total"],check["expected"]):
                evidence.setdefault(period,"rate")
    if len(evidence) != 1:
        return None, None
    period, source = next(iter(evidence.items()))
    if period == "month" and source == "description" and any(w in text for w in ("в год","за год","/год")):
        return None, None
    if period == "year" and source == "description":
        # Год в свободном тексте без другого подтверждения может относиться к договору.
        if rate_period != "year" or not (check := price_consistency(dict(record,rent_period=period))):
            return None, None
        if not _close(check["total"],check["expected"]):
            return None, None
        source = "rate"
    return period, source


def complete(record):
    if record.get("operation_kind") != "rent":
        return
    if not record.get("rent_period"):
        period, source = infer(record)
        if not period:
            return
        record.update(rent_period=period, _rent_period_source=source)
    if record.get("source_price_per_m2") and not record.get("source_price_per_m2_rent_period"):
        period = record["rent_period"]
        check = price_consistency(dict(record, source_price_per_m2_rent_period=period))
        if record.get("price_basis") == "per_sqm" or (check and _close(check["total"],check["expected"])):
            record["source_price_per_m2_rent_period"] = period
    record["_price_check"] = price_consistency(record)
