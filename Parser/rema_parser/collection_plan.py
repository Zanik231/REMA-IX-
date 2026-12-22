"""Приоритеты полного обхода и оценка оставшегося времени по успешным запускам."""
import hashlib
import json
from statistics import median
import time
from datetime import datetime, timedelta
from html import escape

from .collection_progress import collection_scope, write_json_atomic
from .records import PROPERTY_VIEWS, TOMSK_TIMEZONE

NAMES = {"avito":"Авито","cian":"Циан","ru09":"Ру09"}


def read(path):
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
        return value if isinstance(value,dict) else {}
    except (OSError,ValueError,RecursionError):
        return {}


def save(path,data):
    try:
        write_json_atomic(path,data)
    except OSError:
        print(f"[Очередь] Не удалось сохранить {path.name}.")


class Signals:
    """Сравниваем с последним успешным сохранением, а не с последней выдачей."""
    def __init__(self,path,scope):
        self.path,self.scope = path,scope
        data = read(path)
        fields = data.get("items")
        self.before = fields if data.get("scope")==scope and isinstance(fields,dict) else {}
        self.current, self.confirmed, self.changed = {},{},set()

    def note(self,identifier,signal):
        if not signal:
            return
        self.current[identifier] = signal
        if identifier in self.before and signal != self.before[identifier]:
            self.changed.add(identifier)

    def observe(self,identifier,kind,url,text,photos):
        # Не сохраняем адреса, текст выдачи и параметры URL.
        if not text:
            return
        images = [str(x).split("?")[0] for x in photos if x]
        body = json.dumps([kind,url.split("?")[0]," ".join(text.split()),images],ensure_ascii=False)
        self.note(identifier,hashlib.sha256(body.encode()).hexdigest())

    def confirm(self,identifier):
        if identifier in self.current:
            self.confirmed[identifier] = self.current[identifier]

    def finish(self):
        if self.confirmed:
            merged = {k:v for k,v in self.before.items() if k not in self.confirmed}
            merged.update(self.confirmed)
            save(self.path,dict(scope=self.scope,items=dict(list(merged.items())[-50000:])))
        print(f"[Очередь] Изменений выдачи {len(self.changed)}, подтверждено карточек {len(self.confirmed)}.")


def page_order(pairs, active, signals, published=None):
    """Сначала новые от свежих к старым, затем изменившиеся и остальные."""
    changed = signals.changed if signals else ()
    dates = published or {}
    return sorted(pairs, key=lambda p: (0, -dates.get(p[0], 0)) if p[0] not in active
                  else (1 if p[0] in changed else 2, 0))


class Plan:
    def __init__(self,folder,args,config):
        self.folder = folder
        self.history_path = folder/"collection-history.json"
        self.path = folder/"collection-plan.json"
        self.scopes = {s:collection_scope(s,args,config) for s in args.sources}
        previous = read(self.history_path)
        self.history = previous.get("durations",{}) if previous.get("scopes")==self.scopes else {}
        self.history = self.history if isinstance(self.history,dict) else {}
        metrics = read(folder/"quality-monitor.json").get("metrics",{})
        self.metrics = metrics if isinstance(metrics,dict) else {}
        self.order = sorted(args.sources,key=lambda s:-self.urgency(s))
        self.steps,self.blocked,self.current = {},[],None
        self.started = time.monotonic()
        self.start_stamp = datetime.now(TOMSK_TIMEZONE).isoformat(timespec="seconds")
        self.post_started = None
        self.write("running")
        print("[Очередь] Порядок обхода — "+" → ".join(NAMES[s] for s in self.order))

    def weight(self,source,kind,operation):
        key = "/".join((NAMES[source],operation,PROPERTY_VIEWS[kind]))
        row = self.metrics.get(key)
        if not isinstance(row,dict):
            return 0
        count, fresh = row.get("count"),row.get("fresh")
        if type(count) is int and count>0 and type(fresh) in (float,int) and 0<=fresh<=100:
            return round(count*(100-fresh)/100)
        return 0

    def urgency(self,source):
        return sum(self.weight(source,k,op) for k in PROPERTY_VIEWS for op in ("sale","rent"))

    def sections(self,source,sections):
        return sorted(sections,key=lambda pair:-self.weight(source,*pair))

    def samples(self,source):
        a = self.history.get(source)
        return [v for v in a if type(v) in (float,int) and 0<v<7*86400][-5:] if isinstance(a,list) else []

    def learn(self,source,elapsed):
        self.history[source] = (self.samples(source)+[max(.01,round(elapsed,2))])[-5:]

    def begin(self,source):
        self.current,self.since,self.last = source,time.monotonic(),time.monotonic()
        self.steps[source] = dict(status="running",processed=0,stale=self.urgency(source))
        self.write("running")

    def progress(self,record):
        item = self.steps[self.current]
        item["processed"] += 1
        item["section"] = [record.get("object_view"),record.get("operation_kind")]
        if time.monotonic()-self.last>=15:
            self.last=time.monotonic()
            self.write("running")

    def end(self,source,success,reason=""):
        elapsed = time.monotonic()-self.since
        self.steps[source].update(status="complete" if success else "partial",seconds=round(elapsed,1),reason=reason)
        if success:
            self.learn(source,elapsed)
        else:
            self.blocked.append(source)
        self.current=None
        if len(self.steps)==len(self.order):
            self.post_started=time.monotonic()
        self.write("running")

    def finish(self,*,interrupted=False):
        if self.post_started is not None and not self.blocked and not interrupted:
            self.learn("post",time.monotonic()-self.post_started)
        save(self.history_path,dict(scopes=self.scopes,durations=self.history))
        self.write("partial" if interrupted or self.blocked or len(self.steps)<len(self.order) else "complete")

    def write(self,status):
        now = datetime.now(TOMSK_TIMEZONE)
        left = [s for s in self.order if s not in self.steps or s==self.current]+["post"]
        eta = None
        if status=="running" and not self.blocked and all(self.samples(s) for s in left):
            seconds = sum(median(self.samples(s)) for s in left)
            if self.current:
                seconds -= time.monotonic()-self.since
            if seconds>0:
                eta=(now+timedelta(seconds=seconds)).isoformat(timespec="seconds")
        state = dict(started=self.start_stamp,updated=now.isoformat(timespec="seconds"),
             status=status,order=self.order,steps=self.steps,blocked=self.blocked,estimated_finish=eta,
             duration_seconds=round(time.monotonic()-self.started,1))
        save(self.path,state)
        try:
            from .market import publish
            publish(self.folder/"collection-status.html",render_status(state,self.folder))
        except OSError:
            print("[Очередь] Страница состояния недоступна.")
        if eta:
            print(f"[Очередь] Ожидаемое завершение обхода {eta[:10]} {eta[11:16]} по Томску.")


def render_status(state,folder):
    """Локальный файл открывается в браузере без HTTP-сервера."""
    titles = dict(waiting="Ожидает",running="Идёт сбор",partial="Неполный обход",complete="Завершено")
    status = state.get("status","waiting")
    refresh = '<meta http-equiv="refresh" content="20">' if status=="running" else ""
    eta = state.get("estimated_finish")
    if status=="waiting":
        caption = "Здесь появится очередь следующего полного обхода."
    elif status!="running":
        caption = f"Продолжительность — {round(state['duration_seconds']/60,1)} мин."
    elif state.get("blocked"):
        caption = "Часть источников недоступна. Срок полного обновления пока неизвестен."
    elif eta:
        caption = f"Ожидаемое завершение — {eta[:10]} в {eta[11:16]} по Томску."
    else:
        caption = "Для прогноза нужны завершённые обходы всех площадок."
    rows = []
    for source in state.get("order",[]):
        item = state.get("steps",{}).get(source,{})
        section = " · ".join({"sale":"продажа","rent":"аренда"}.get(s,s) for s in item.get("section",[]) if s)
        fields = [NAMES[source],titles[item.get("status","waiting")],item.get("processed","—"),
                  item.get("reason") or section or "—"]
        rows.append("<tr>"+"".join("<td>"+escape(str(v))+"</td>" for v in fields)+"</tr>")
    links = []
    for file,title in [("replay","Повторный разбор"),("collection-plan","Очередь JSON"),
                       *((k+"-layout","Разметка · "+v) for k,v in NAMES.items())]:
        if (folder/(file+".json")).is_file():
            links.append(f'<a href="{file}.json">{title}</a>')
    stamp = state.get("updated","").replace("T"," ")[:19]
    return f"""<!doctype html><html lang="ru"><meta charset="utf-8">{refresh}
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>REMA · Ход сбора</title>
<style>body{{margin:6vh auto;padding:0 4vw;max-width:950px;background:#f2f6fa;color:#142d44;font:15px/1.5 Segoe UI,sans-serif}}
table{{border-collapse:collapse;width:100%;background:white}}td,th{{padding:13px;border-bottom:1px solid #dde5ec;text-align:left}}
th{{background:#11314e;color:white}}main{{overflow:auto}}a{{color:#08665d}}small{{color:#506478}}p{{font-size:17px}}</style>
<a href="index.html">← Карта и рынок</a><h1>Ход сбора · {titles[status]}</h1>
<p>{escape(caption)}</p><main><table><thead><tr><th>Источник</th><th>Состояние</th><th>Обработано</th>
<th>Последний раздел или причина</th></tr></thead><tbody>{''.join(rows)}</tbody></table></main>
<p><small>{escape(stamp)} · Время Томска. Во время сбора страница обновляется каждые 20 секунд.
Прогноз учитывает до пяти успешных запусков.</small></p><nav>{' &nbsp; / &nbsp; '.join(links)}</nav></html>"""
