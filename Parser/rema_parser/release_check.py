"""Сравнение последствий обновления на полном снимке. Ничего не удаляет и не исправляет."""
from collections import defaultdict
from hashlib import sha256
import json
from pathlib import Path
from .collection_progress import write_json_atomic


def build_id():
    digest = sha256()
    for path in sorted(Path(__file__).parent.glob("*.py")):
        digest.update(path.read_bytes())
    return digest.hexdigest()[:12]


MIN_SAMPLE = 20
# Пороги для контроля заполненности. Изменять данные для их достижения нельзя.
MINIMUM = {"unit":80, "coords":60, "type":75, "purpose":60, "period":80, "fresh":80, "price_ok":95}
LABELS = {"unit":"сопоставимые цены", "coords":"координаты", "type":"тип помещения",
          "purpose":"назначение земли", "period":"период аренды", "fresh":"актуальность",
          "price_ok":"согласованность цен"}


def coverage(rows):
    """Фиксированные минимумы, в том числе для первой установки и стабильных пропусков."""
    buckets = defaultdict(list)
    for r in rows:
        if r.get("active"):
            buckets[f"{r['site']}/{r['op']}/{r['category']}"].append(r)
    result = []
    for group, offers in sorted(buckets.items()):
        if len(offers)<MIN_SAMPLE:
            continue
        def add(key, sample, test):
            if len(sample)<MIN_SAMPLE:
                return
            valid = sum(bool(test(r)) for r in sample)
            goal = MINIMUM[key]
            if valid*100 < goal*len(sample):
                result.append(dict(group=group,field=key,label=LABELS[key],valid=valid,count=len(sample),
                                   percent=round(100*valid/len(sample),1),minimum=goal))
        add("coords",offers,lambda r:r.get("lat") is not None and r.get("lon") is not None and not r.get("geo_issue"))
        add("fresh",offers,lambda r:not r.get("stale"))
        add("unit",offers,lambda r:r.get("unit") and not r.get("price_issue"))
        add("price_ok",offers,lambda r:not r.get("price_issue"))
        if offers[0].get("category")=="Земля":
            add("purpose",offers,lambda r:r.get("purpose") not in (None,"","Не указано","Другое"))
        else:
            add("type",offers,lambda r:r.get("type") not in (None,"","Не указано"))
        if offers[0].get("op")=="rent":
            priced = [r for r in offers if (r.get("price") or 0)>1 and r.get("price_state") in (None,"listed","confirmed")]
            add("period",priced,lambda r:r.get("period") in ("month","year"))
    return result


def check(rows, directory, now):
    path = directory/"quality-monitor.json"
    try:
        prev = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(prev,dict) or not isinstance(prev.get("reference"),dict):
            prev = {}
    except (OSError,ValueError):
        prev = {}
    ref = prev.get("reference",{}).copy()
    buckets = defaultdict(list)
    for r in rows:
        if r["active"]:
            buckets[f"{r['site']}/{r['op']}/{r['category']}"].append(r)
    metrics, alerts = {}, []
    for key in sorted(set(buckets)|set(ref)):
        offers = buckets[key]
        n = len(offers)
        def percent(test):
            return round(100*sum(1 for r in offers if test(r))/n,1) if n else 0
        data = metrics[key] = dict(count=n, unit=percent(lambda r:r.get("unit")),
                 coords=percent(lambda r:r.get("lat") is not None and r.get("lon") is not None),
                 type=percent(lambda r:r.get("type") not in ("Не указано",None,"")),
                 fresh=percent(lambda r:not r["stale"]), price_ok=percent(lambda r:not r.get("price_issue")))
        previous = ref.get(key,{})
        issues = []
        if previous.get("count",0)>=20 and n<previous["count"]*.75:
            issues.append("число карточек")
        if n>=20 and previous.get("count",0)>=20:
            for field, title in (("unit","цены"),("coords","координаты"),("type","типы"),
                                 ("fresh","актуальность"),("price_ok","согласованность цен")):
                if previous.get(field,0)-data[field]>=10:
                    issues.append(title)
        if issues:
            alerts.append(key+" · "+", ".join(issues))
        else:
            ref[key] = data
    floors = coverage(rows)
    reasons = defaultdict(list)
    for alert in alerts:
        group, _, labels = alert.partition(" · ")
        reasons[group].append(labels)
    for f in floors:
        reasons[f["group"]].append(f"{f['label']} {f['percent']:g}% при минимуме {f['minimum']}%")
    alerts = [group+" · "+", ".join(fields) for group,fields in sorted(reasons.items())]
    build = build_id()
    changed = bool(prev and prev.get("build")!=build)
    baseline = prev.get("metrics") if changed else prev.get("before_update")
    write_json_atomic(path,dict(updated=now.isoformat(),build=build,changed=changed,metrics=metrics,
                               before_update=baseline, reference=ref,alerts=alerts,coverage=floors,minimum=MINIMUM),indent=2)
    print(f"[Контроль] Версия {build}. Проверено групп {len(metrics)}, предупреждений {len(alerts)}.")
    for alert in alerts:
        print("[Контроль] Проверить показатели · "+alert)
    return alerts
