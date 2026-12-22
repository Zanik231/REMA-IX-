"""Сопоставление цен одних и тех же карточек в двух дневных срезах."""
from collections import defaultdict
import json
from pathlib import Path
from statistics import median

from .valuation import MIN_PEERS, indices, _positive


def _panel(rows):
    # Один представитель группы выбран так же, как при расчёте общей медианы.
    # При смене представителя цена площадки могла измениться из-за комиссии.
    from .market_analysis import eligible
    groups = set()
    result = defaultdict(dict)
    for r in rows:
        key = (r["category"], r["op"])
        group = (key, r.get("grp") or r["id"])
        if not eligible(r) or r.get("hours", 0) >= 168 or group in groups:
            continue
        groups.add(group)
        if not _positive(r.get("unit")) or not _positive(r.get("area")):
            continue
        identity = (r["id"], r.get("site"), r.get("ext"), r["area"], r.get("type"),
                    r.get("basis"), r.get("period"))
        result[key][identity] = (r["unit"], r.get("purpose"))
    return result


def _archive(folder, day):
    # Архив создан функцией market.render. Не выполняем скрипты из отчёта.
    path = folder / (day + ".html")
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 96 * 1024**2:
        return {}
    with path.open(encoding="utf-8") as stream:
        for line in stream:
            if line.startswith("const data="):
                value, _ = json.JSONDecoder().raw_decode(line, len("const data="))
                if value.get("date") == day and isinstance(value.get("rows"), list):
                    return _panel(value["rows"])
                break
    return {}


def attach(rows, series, today, folder):
    """В журнал попадает только сводка. За каждый нужный день читаем один архив."""
    if not isinstance(folder, Path) or len(series) < 2:
        return
    base_dates = defaultdict(list)
    for category, segment in indices(series, today).items():
        for op, comparisons in segment.items():
            for period, base in comparisons.items():
                base_dates[base["date"]].append((category, op, period, base["count"]))
    current = _panel(rows)
    snapshot = series[today.isoformat()]
    for day, requests in base_dates.items():
        try:
            previous = _archive(folder, day)
        except (OSError, ValueError, RecursionError, KeyError, TypeError, AttributeError):
            continue
        for category, op, period, count in requests:
            key = (category, op)
            today_count = snapshot["by_category"][category][op]["priced"]
            if key not in previous or key not in current:
                continue
            ratios = []
            for identity, (rate, purpose) in current[key].items():
                if identity not in previous[key]:
                    continue
                old_rate, old_purpose = previous[key][identity]
                if old_purpose and purpose and purpose != old_purpose:
                    continue
                ratios.append(rate / old_rate)
            coverage = min(100, round(100 * len(ratios) / max(count, today_count), 1))
            detail = dict(count=len(ratios), coverage=coverage, date=day, current=today_count,
                          change=round((median(ratios)-1)*100, 2) if len(ratios) >= MIN_PEERS else None)
            snapshot.setdefault("pairs", {}).setdefault(category, {}).setdefault(op, {})[period] = detail
