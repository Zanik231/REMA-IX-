"""Частоты снижения цены по завершённым наблюдениям за независимыми объектами."""
from collections import defaultdict
from datetime import datetime, timedelta

from .records import VIEW_LAND
from .valuation import _current, _priced, _positive

PERIODS = (7, 14, 30)
MIN_OBJECTS = 30
MAX_GAP = timedelta(hours=36)
WINDOW = timedelta(days=max(PERIODS))


def _cohort(row, *, in_progress=False):
    """Фиксируем признаки на дату старта, чтобы будущее снижение не меняло группу."""
    kind = row.get("purpose" if row.get("category") == VIEW_LAND else "type")
    place = (row.get("region"), row.get("town"))
    age = row.get("days")
    maximum = MAX_GAP.total_seconds() / 3600 if in_progress else 24
    if (not _current(row) or not _priced(row) or row.get("hours", 0) > maximum
            or not _positive(row.get("area")) or not all(place)
            or not kind or kind == "Не указано" or row.get("op") not in ("sale", "rent")
            or type(age) is not int or age < 0):
        return None
    age_range = 0 if age < 30 else 1 if age < 90 else 2
    discounted = (row.get("price_path") or {}).get("percent", 0) > 0
    return [*place, row["op"], row["category"], kind, age_range, discounted]


def _quote(row):
    return round(row["unit"] * row["area"], 2)


def _track(row):
    return [row.get("site"), row.get("ext"), row["area"], row.get("basis"), row.get("period"),
            row.get("grp") or row["id"], row.get("decision")]


def _observation_time(row, now):
    if not row.get("stamp"):
        return now
    actual = datetime.fromisoformat(row["stamp"])
    return min(now, actual)


def _update(window, row, now, transition):
    """Неотслеживаемая цена или значительный перерыв цензурируют весь пример."""
    start = datetime.fromisoformat(window["at"])
    last = datetime.fromisoformat(window["last"])
    until = start + WINDOW
    if now < start:
        raise ValueError("Более ранний снимок")
    if not window.get("terminal"):
        if transition:
            at, kind = transition
            if kind != "removed" or at-last > MAX_GAP:
                return "skip"
            # Подтверждённое снятие завершает наблюдение, но пример попадёт
            # в статистику одновременно с выжившими объектами своего дня.
            window["terminal"] = True
        elif row is None:
            return "skip"
        elif not (cohort := _cohort(row, in_progress=True)):
            return "skip"
        else:
            observed = _observation_time(row, now)
            if (cohort[:5] != window["cohort"][:5] or _track(row) != window["track"]
                    or observed < last or observed-last > MAX_GAP):
                return "skip"
            if observed > last:
                window["last"] = observed.isoformat()
                if observed < start:
                    return "skip"
                if window["drop"] is None and _quote(row) < window["quote"] and observed <= until:
                    window["drop"] = (observed-start).total_seconds() / 86400
            if observed < until:
                return "waiting"
    return "ready" if now >= until else "waiting"


def follow(rows, now, state, transitions):
    """Один завершённый интервал на группу дублей и один незавершённый на карточку.

    В HTML передаются только сводка и частоты. История содержит признаки,
    известные на старте наблюдения, без описаний, адресов и контактов.
    """
    windows = state.setdefault("windows", {})
    results = state.setdefault("results", {})
    current = {str(r["id"]): r for r in rows}
    expiry = now - timedelta(days=365)
    for group, result in list(results.items()):
        if datetime.fromisoformat(result["end"]) < expiry:
            del results[group]
    for key, window in list(windows.items()):
        start = datetime.fromisoformat(window["at"])
        first = next(((at, kind) for at, kind in transitions.get(key, ()) if start < at <= now), None)
        status = _update(window, current.get(key), now, first)
        if status == "waiting":
            continue
        del windows[key]
        if status != "ready" or start + WINDOW < expiry:
            continue
        group = str(window["track"][5])
        results[group] = dict(end=(start + WINDOW).isoformat(), id=key, cohort=window["cohort"],
                              area=window["track"][2], drop=window["drop"])

    cohorts = defaultdict(list)
    used = set()
    for group, result in sorted(results.items(), key=lambda item: item[1]["end"], reverse=True):
        # Группа дублей могла быть пересобрана после завершения окна.
        row = current.get(result["id"])
        group = str(row.get("grp") or row["id"]) if row else group
        if group in used:
            continue
        used.add(group)
        cohorts[tuple(result["cohort"])].append((group, result["area"], result["drop"]))

    covered = 0
    groups = {str(w["track"][5]) for w in windows.values()}
    for key, row in current.items():
        row.pop("drop_chance", None)
        cohort = _cohort(row)
        if not cohort:
            continue
        group = str(row.get("grp") or row["id"])
        if key not in windows and group not in groups:
            windows[key] = dict(at=now.isoformat(), last=_observation_time(row, now).isoformat(),
                                cohort=cohort, track=_track(row), quote=_quote(row), drop=None)
            groups.add(group)
        sample = [drop for gid, size, drop in cohorts.get(tuple(cohort), ())
                  if gid != group and .67 <= size / row["area"] <= 1.5]
        if len(sample) < MIN_OBJECTS:
            continue
        hits = [sum(d is not None and d <= horizon for d in sample) for horizon in PERIODS]
        row["drop_chance"] = dict(count=len(sample), hits=hits,
                                  percent=[round(100 * n / len(sample), 1) for n in hits])
        covered += 1
    return dict(waiting=len(windows), completed=len(used), covered=covered, minimum=MIN_OBJECTS)
