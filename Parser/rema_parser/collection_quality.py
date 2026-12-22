"""Контроль заполненности полей по площадке, виду объекта и операции."""
import json
from math import isfinite
from pathlib import Path

from .collection_progress import write_json_atomic
from .records import STATUS_FOUND, unsupported_rent_period


FIELDS = ("price", "area_m2", "title", "address_raw", "description", "date_published")
MIN_SAMPLE = 20
DROP = 20  # процентных пунктов


def price_state(record, text=None):
    """Классифицируем только видимый блок цены. Условную цену не заменяем нулём."""
    state = record.get("price_status")
    if state in ("auction_start", "negotiable", "on_request", "unverified", "confirmed"):
        return state
    phrase = " ".join(str(text or "").casefold().split())
    if any(w in phrase for w in ("аукцион", "торги", "начальная цена", "стартовая цена")):
        return "auction_start"
    if "договорн" in phrase or "по договорённости" in phrase or "по договоренности" in phrase:
        return "negotiable"
    if "по запросу" in phrase or "уточняйте" in phrase or "по телефону" in phrase:
        return "on_request"
    if record.get("price") is not None:
        amount = _number(record.get("price"))
        if amount is None:
            return "parse_error"
        return "listed" if amount > 1 else "unverified"
    if not phrase or "не указан" in phrase or phrase in ("—", "-"):
        return "absent"
    if record.get("operation_kind") != "sale" and any(c.isdigit() for c in phrase):
        words = phrase.replace("/", " / ").split()
        if any(unsupported_rent_period(" ".join(words[i:i+2])) for i in range(len(words))):
            return "short_term"
    return "parse_error"


def _number(value):
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if isfinite(number) and number >= 0 else None


def _amounts(row):
    """Сравниваем только одинаковые единицы, годовую аренду приводим к месяцу."""
    area = _number(row.get("area_m2"))
    amount = _number(row.get("price"))
    period = row.get("rent_period") if row.get("operation_kind") == "rent" else None
    if period == "year":
        period = "month"
        if amount is not None:
            amount /= 12
    total, rate = amount, None
    if row.get("price_basis") == "per_sqm":
        total, rate = None, amount
    elif area and total is not None:
        rate = total / area
    given = _number(row.get("source_price_per_m2"))
    given_period = row.get("source_price_per_m2_rent_period") if row.get("operation_kind") == "rent" else None
    if given_period == "year":
        given_period = "month"
        if given is not None:
            given /= 12
    if given_period != period:
        given = None
    return area, total, period, rate, given


def anomalies(record, previous):
    flags = {}
    area, total, period, rate, given = _amounts(record)
    # Условные цены и торги нельзя сравнивать с рыночной ставкой.
    placeholder = record.get("price") in (0, 1) or record.get("price_status") in (
        "negotiable", "on_request", "unverified", "auction_start")
    if placeholder:
        flags["условная цена"] = [None, _number(record.get("price"))]
    elif total is not None and rate and given is not None and abs(given - rate) > max(.005, rate * .2):
        flags["ставка на сайте и по расчёту"] = [round(given, 2), round(rate, 2)]
    if not isinstance(previous, dict) or previous.get("operation_kind") != record.get("operation_kind"):
        return flags
    old_area, old_total, old_period, old_rate, _ = _amounts(previous)
    if old_area and area is not None and abs(area - old_area) >= .3 * old_area:
        flags["площадь, м²"] = [old_area, area]
    if period == old_period and not placeholder and previous.get("price") not in (0, 1):
        for field, a, b in (("цена", old_total, total), ("цена за м²", old_rate, rate)):
            if a is not None and b is not None and abs(a - b) > .005 and max(a, b) >= 2 * min(a, b):
                flags[field] = [round(a, 2), round(b, 2)]
    return flags


def _read(path):
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            return data
    except FileNotFoundError:
        return {}
    except (OSError, ValueError, RecursionError):
        pass
    print(f"[REMA] Не удалось прочитать предыдущие показатели {path.name}.")
    return {}


class CollectionQuality:
    def __init__(self, source, *, root=None, scope=None):
        self.source = source
        self.sections = {}
        self.coverage = {}
        self.anomalies = []
        self.layout = []
        self.price_states = {}
        self.parse_errors = []
        self.broken_fields = []
        self.parse_examples = []
        self.scope = scope
        self.reference = {}
        if scope:
            self.coverage_path = root / "logs" / f"{source}-coverage.json"
            data = _read(self.coverage_path)
            if data.get("scope") == scope and isinstance(data.get("counts"), dict):
                self.reference = data["counts"]

    def observe_section(self, view, operation, ids):
        key = f"{view}/{operation}"
        count = len(set(ids))
        previous = self.reference.get(key)
        if type(previous) is not int or previous < 0:
            previous = None
        # Отдельная проверка выдачи. Пропущенные свежие карточки тоже учитываются.
        warning = previous is not None and ((previous > 0 and not count)
                   or (previous >= MIN_SAMPLE and count * 10 <= previous * 7))
        self.coverage[key] = dict(count=count, previous=previous, warning=warning)
        return not warning

    def empty_section(self, view, operation, active):
        row = self.coverage.get(f"{view}/{operation}")
        if row is not None:
            row.update(warning=True, previous=active)

    def observe(self, record, previous=None):
        if record.get("check_status") != STATUS_FOUND:
            if "разбора" in str(record.get("notes")):
                self.parse_errors.append(record.get("external_id"))
            return
        state = record.get("_price_state") or price_state(record)
        if state=="parse_error" and len(self.parse_examples)<5:
            self.parse_examples.append(record.get("external_id"))
        self.price_states[state] = self.price_states.get(state, 0) + 1
        section = f"{record.get('object_view')}/{record.get('operation_kind')}"
        changes = anomalies(record, previous)
        if changes:
            self.anomalies.append(dict(id=record.get("external_id"), section=section, changes=changes))
        row = self.sections.setdefault(section, {"count": 0, "present": dict.fromkeys(FIELDS, 0), "samples": {}})
        row["count"] += 1
        for key, present in record.get("_layout", {}).items():
            markers = row.setdefault("markers", {})
            markers[key] = markers.get(key, 0) + int(bool(present))
            if not present:
                ids = row["samples"].setdefault("html:"+key,[])
                if len(ids)<5:
                    ids.append(record.get("external_id"))
        for field in FIELDS:
            if record.get(field) not in (None, ""):
                row["present"][field] += 1
            else:
                samples = row["samples"].setdefault(field, [])
                if len(samples) < 5:
                    samples.append(record.get("external_id"))

    def layout_alerts(self):
        issues = list(self.layout)
        issues.extend(f"проверить выдачу {key}" for key, row in self.coverage.items() if row["warning"])
        return issues

    def finish(self, root, log, *, completed, live, partial=False):
        baseline_path = root / "logs" / f"{self.source}-quality-baseline.json"
        baseline = _read(baseline_path) if live else {}
        changed = False
        warnings = []
        if self.anomalies:
            sample = ", ".join(str(item["id"]) for item in self.anomalies[:5])
            warnings.append(f"Цена или площадь требуют проверки. Объявлений — {len(self.anomalies)}. ID {sample}")
        for key, counts in self.coverage.items():
            if counts["warning"]:
                warnings.append(f"{key} в выдаче {counts['previous']} → {counts['count']}. "
                                "Проверка пропавших объявлений приостановлена.")
            elif completed and live:
                self.reference[key] = counts["count"]
        for key, row in self.sections.items():
            count = row["count"]
            rates = {k: round(n * 100 / count, 1) for k, n in row["present"].items()}
            row["percent"] = rates
            previous = baseline.get(key)
            if not isinstance(previous, dict):
                previous = {}
            row["previous_percent"] = previous
            if count < MIN_SAMPLE:
                continue
            healthy = True
            markers = dict(row.get("markers",{}))
            for name in previous:
                if name.startswith("html:"):
                    markers.setdefault(name[5:],0)
            for name, number in markers.items():
                rate = round(number * 100 / count, 1)
                marker = "html:" + name
                last = previous.get(marker)
                if isinstance(last, (float, int)) and last >= 70 and last-rate >= DROP:
                    self.layout.append(f"{key} блок {name} встречается в {rate}% вместо {last}%")
                    self.broken_fields.append(dict(section=key,field=marker,before=last,now=rate,
                                                   examples=row["samples"].get(marker,[])))
                    healthy = False
                rates[marker] = rate
            for field, rate in rates.items():
                if field.startswith("html:"):
                    continue
                last = previous.get(field)
                if type(last) in (float, int) and 0 <= last <= 100 and last - rate >= DROP:
                    warnings.append(f"{key} {field}: {last}% → {rate}%")
                elif field in ("price", "area_m2") and rate < 80:
                    warnings.append(f"{key} {field}: заполнено {rate}%")
                else:
                    continue
                self.broken_fields.append(dict(section=key,field=field,before=last,now=rate,
                                               examples=row["samples"].get(field,[])))
                self.layout.append(f"{key} · поле {field} · заполнено {rate}%")
                healthy = False
            if live and completed and healthy and not partial:
                baseline[key] = rates
                changed = True
            if not healthy and not partial:
                self.layout.append(f"проверить разметку {key}")
        if len(self.parse_errors) >= 3 or self.price_states.get("parse_error", 0) >= 3:
            self.layout.append("повторные ошибки разбора, проверьте поля и блок цены")
        if self.parse_examples:
            self.broken_fields.append(dict(section="price",field="price",examples=self.parse_examples,
                                           failures=self.price_states.get("parse_error",0)))
        if self.layout:
            print(f"[{self.source}/разметка] " + " · ".join(self.layout))
        for warning in warnings:
            print(f"[{self.source}/качество] Внимание: {warning}", flush=True)
        if log:
            report = Path(log).with_suffix(f".{self.source}.quality.json")
            write_json_atomic(report, dict(source=self.source, completed=completed, partial=partial, sections=self.sections,
                                           coverage=self.coverage, anomalies=self.anomalies,
                                           price_states=self.price_states, parse_errors=self.parse_errors[:20],
                                           broken_fields=self.broken_fields,layout=self.layout_alerts(), warnings=warnings), indent=2)
            if live:
                write_json_atomic(Path(log).parent/"market"/f"{self.source}-layout.json",
                                  dict(run=Path(log).stem,source=self.source,completed=completed,partial=partial,
                                       fields=self.broken_fields,layout=self.layout_alerts()),indent=2)
        if self.scope and live and completed and self.coverage:
            write_json_atomic(self.coverage_path, dict(scope=self.scope, counts=self.reference))
        if changed:
            write_json_atomic(baseline_path, baseline)
