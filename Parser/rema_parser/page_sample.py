"""Обезличенные примеры для повторного разбора цен и площадей. HTML создаётся заново."""
from html import escape
from itertools import groupby
import json

from bs4 import BeautifulSoup

from .records import (PROPERTY_VIEWS, STATUS_FOUND, SourceError, area_unit_code, remove_old_prices,
                      sanitize_text, to_float)


_WORDS = frozenset("""
    р руб рубль рублей рубля млн миллион миллиона миллионов т тыс тысяч тысячи тысяча
    кв м га сот сотка сотку сотки соток гектар гектара гектаров за в на мес месяц год г
    сутки сут день неделю нед ч час ежемесячно ежегодно посуточно почасово
    ндс с без включен включая плюс не включено от до все запросу по запрос договорная
    торги аукцион начальная цена указана уточняйте единица распознана
""".split())
_INVALID = "единица не распознана"
_AREA = ("площадь", "площади", "общая площадь", "площадь участка", "площадь помещения")
_RATES = ("цена за метр", "цена за сотку", "цена за гектар")


def _safe(value):
    """Переносим только ограниченную лексику единиц и суммы, без исходных атрибутов."""
    s = sanitize_text(value).casefold().replace("ё","е")
    if len(s) > 160 or any(c not in "0123456789 .,₽()/²^%+" and not c.isalpha() for c in s):
        return _INVALID
    for alpha, chars in groupby(s, key=str.isalpha):
        token = "".join(chars)
        if alpha and token not in _WORDS:
            return _INVALID
        # Вырезаем телефоноподобные значения, в том числе числа с пробелами и скобками.
        if not alpha:
            digits = "".join(c for c in token if c in "0123456789")
            if len(digits) >= 10 or ("+" in token and digits):
                return _INVALID
    return escape(s)


def _number(value):
    if not isinstance(value, (str, int, float)) or isinstance(value, bool):
        return None
    n = to_float(value)
    return n if n is not None and 0 <= n < 1_000_000_000 else None


def _check(source, kind, operation):
    if source not in ("avito", "cian", "ru09") or kind not in PROPERTY_VIEWS or operation not in ("sale", "rent"):
        raise ValueError("Неизвестная площадка, вид объекта или сделка")


def _ru09(html, kind):
    from . import ru09
    soup = ru09.make_soup(html, subset="detail")
    if gallery := soup.find(id="realty_gallery_images"):
        gallery.decompose()
    attrs, _ = ru09._table_fields(soup)
    key, label = ("тип участка","Земельный участок") if kind=="land" else ("тип объекта","Офисное")
    yield f'<table><tr class="realty_detail_attr"><td>{key}</td><td>{label}</td></tr>'
    for field in ("площадь участка","общая площадь"):
        if attrs.get(field):
            yield f'<tr class="realty_detail_attr"><td>{field}</td><td>{_safe(attrs[field])}</td></tr>'
    # Явные периоды из строк условий. Сохраняются только словарные значения.
    for field in ru09.rent_evidence.PAYMENT_FIELDS:
        period = attrs.get(field, "").casefold().rstrip(".")
        if period in ru09.rent_evidence.PERIODS:
            yield f'<tr class="realty_detail_attr"><td>{escape(field)}</td><td>{escape(period)}</td></tr>'
    for field in sorted(ru09.rent_evidence.PRICE_FIELDS):
        if field in attrs and (value := _safe(attrs[field])) != _INVALID:
            yield f'<tr class="realty_detail_attr"><td>{escape(field)}</td><td>{value}</td></tr>'
    yield '</table>'
    prices = soup.find_all("div", class_="realty_detail_price", limit=4)
    remove_old_prices(prices)
    for node in prices:
        if node.name and node.get_text(strip=True):
            yield f'<div class="realty_detail_price">{_safe(ru09._price_text(node))}</div>'


def _avito(html, kind, operation):
    from . import avito
    soup = BeautifulSoup(html, "html.parser")
    marks = avito._detail_markers(soup)
    heading = "Участок" if kind=="land" else "Офис"
    raw = (avito._first_text(marks["item-view/title-info"])
           or avito._first_text(soup.find_all("h1",itemprop="name"))
           or avito._first_text(soup.find_all("meta",property="vk:title")))
    if raw:
        amount, unit = avito._title_size(raw, operation, kind=="land")
        if _number(amount) is not None and area_unit_code(unit):
            heading += f", {_safe(format(amount,'f').rstrip('0').rstrip('.'))} {_safe(unit)}"
    yield f'<h1 itemprop="name">{heading}</h1><ul data-marker="item-view/item-params">'
    for group in marks["item-view/item-params"][:4]:
        for node in group.select('li, [data-marker="item-view/item-params-item"]', limit=60):
            key, _, value = node.get_text(" ",strip=True).partition(":")
            label, _, unit = sanitize_text(key).casefold().partition(",")
            if label in _AREA and (not unit or area_unit_code(unit)):
                suffix = ", " + _safe(unit) if unit else ""
                yield f'<li>{label}{suffix}: {_safe(value)}</li>'
            elif label == "аренда части" and sanitize_text(value).casefold()=="возможна":
                yield '<li>Аренда части: возможна</li>'
    yield "</ul>"
    nodes = marks["item-view/item-price"] + marks["item-price"]
    remove_old_prices(marks["item-view/item-price-container"])
    remove_old_prices([n for n in nodes if n.name])
    node = next((n for n in nodes if n.name and n.get_text(strip=True)), None)
    if node:
        main = _safe(node.get_text(" ",strip=True))
        yield f'<div data-marker="item-view/item-price-container"><span data-marker="item-view/item-price">{main}</span>'
        previous = ""
        for text in avito._price_suffixes(node):
            value = _safe(text[len(previous):])
            if value == _INVALID:
                break
            yield f'<span>{value}</span>'
            previous = text
        yield "</div>"


def _safe_offer(offer, kind, operation):
    """Оставляем только исходные числовые поля и известные единицы Циана."""
    category = "office" if kind=="commercial" else "land"
    if kind=="land" and str(offer.get("category","")).startswith("commercialLand"):
        category = "commercialLand"
    result = {"id":123,"category":category + operation.title()}
    for key in ("totalArea", "landArea", "pricePerUnitAreaRur", "priceTotalRur"):
        if (n := _number(offer.get(key))) is not None:
            result[key] = n
    for field,key in (("land","area"), ("building","totalArea")):
        data = offer.get(field)
        if isinstance(data,dict) and (n := _number(data.get(key))) is not None:
            result[field] = {key:n}
            if field=="land" and data.get("areaUnitType") in ("hectare","sotka","squareMeter"):
                result[field]["areaUnitType"] = data["areaUnitType"]
    terms = offer.get("bargainTerms")
    if isinstance(terms,dict):
        copy = result["bargainTerms"] = {}
        for key in ("price", "priceRur"):
            if (n := _number(terms.get(key))) is not None:
                copy[key] = n
        if terms.get("currency") in ("rub","rur","RUB","RUR"):
            copy["currency"] = terms["currency"]
        for key in ("period","rentPeriod","paymentPeriod"):
            if terms.get(key) in ("month","monthly","year","annual","yearly"):
                copy[key] = terms[key]
        if terms.get("priceType") is not None:
            allowed = ("all","total","whole","squareMeter","square_meter","perSquareMeter","per_sqm","forMeter")
            copy["priceType"] = terms["priceType"] if terms["priceType"] in allowed else "unknown"
    return result


def _cian(html, kind, operation):
    from . import cian_public as site
    soup = site._detail_soup(html)
    canonical = soup.select_one('link[rel="canonical"][href]')
    data = {}
    if canonical:
        identifier, _ = site._card_url(canonical["href"], operation, kind)
        data = site._offer_data(soup,identifier)
    else:
        offers = [item for value in site._json_values(soup) for item in site._walk(value)
                  if isinstance(item.get("offer"),dict) and "category" in item["offer"]]
        if len(offers) == 1:
            data = offers[0]
    offer = data.get("offer",{})
    label = "Участок" if kind=="land" else "Офис"
    yield f"<h1>{label}</h1>"
    if offer:
        state = _safe_offer(offer,kind,operation)
        yield f'<template>{escape(json.dumps(state, separators=(",",":")))}</template>'
    facts = {**site._data_facts(offer), **site._facts(soup), **site._data_facts(data)}
    yield "<dl>"
    for key in _AREA + _RATES:
        if facts.get(key):
            yield f'<dt>{key}</dt><dd>{_safe(facts[key])}</dd>'
    yield "</dl>"
    node = soup.select_one('[data-testid="price-amount"]')
    container = node.find_parent(attrs={"data-name":"PriceInfo"}) if node else soup.select_one('[data-name="PriceInfo"]')
    amount = site._node_text(node) or data.get("offerPrice")
    info = site._node_text(container)
    if amount:
        yield f'<div data-name="PriceInfo"><span data-testid="price-amount">{_safe(amount)}</span>'
        if info and isinstance(amount,str) and info.startswith(amount):
            yield f'<span>{_safe(info[len(amount):])}</span>'
        yield "</div>"
    elif info:
        yield f'<div data-name="PriceInfo">{_safe(info)}</div>'


def extract(source, html, kind, operation):
    """Формируем автономный образец, без ссылок, скриптов и исходных идентификаторов."""
    _check(source, kind, operation)
    if source=="ru09":
        fragments = _ru09(html,kind)
    elif source=="avito":
        fragments = _avito(html,kind,operation)
    else:
        fragments = _cian(html,kind,operation)
    result = "".join(fragments)
    if len(result)>8192:
        raise SourceError("Слишком большой пример")
    return f'<html data-source="{source}" data-id="123"><body>{result}</body></html>'


def parse(source, sample, kind, operation):
    """Прогоняем текущий разборщик без каких-либо запросов к площадке."""
    _check(source, kind, operation)
    if source=="avito":
        from . import avito
        url = f"https://www.avito.ru/tomsk/{avito.SECTIONS[kind]}/sample_123"
        return avito._detail(sample,operation,url,kind=kind)
    if source=="ru09":
        from . import ru09
        item = ru09.parse_detail_html(sample, object_view=PROPERTY_VIEWS[kind],
                                      operation_kind=operation, expected_id="123")
        if item.pop("page_state") != "ok":
            raise SourceError("Не удалось разобрать пример ru09")
        row = ru09.new_record("123",operation)
        row.update(item,check_status=STATUS_FOUND)
        return ru09.finalize(row)
    from . import cian_public as site
    soup = BeautifulSoup(sample, "html.parser")
    section = "suburban" if kind=="land" else "commercial"
    if template := soup.find("template"):
        state = _safe_offer(json.loads(template.get_text()),kind,operation)
        if state["category"].startswith("commercialLand"):
            section = "commercial"
        script = soup.new_tag("script",type="application/json")
        script.string = json.dumps({"offer":state})
        template.replace_with(script)
    url = f"https://tomsk.cian.ru/{operation}/{section}/123/"
    row = site.detail(soup,operation,kind=kind,url=url)
    if not row:
        raise SourceError("Не удалось разобрать пример Циана")
    return row
