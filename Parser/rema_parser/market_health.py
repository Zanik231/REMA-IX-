"""Статическая панель. В HTML передаём счётчики и фиксированные подписи, без настроек и логов."""
from contextlib import closing
from datetime import date, datetime
from html import escape
import os
from pathlib import Path
from time import monotonic

from .collection_plan import NAMES, read
from .records import TOMSK_TIMEZONE, now_dt
from .settings import PROJECT_ROOT


def _probe(config):
    """Короткое отдельное чтение с ограничением времени. Старые схемы допустимы."""
    import psycopg2
    start = monotonic()
    with closing(psycopg2.connect(**dict(config, connect_timeout=3))) as db:
        db.set_session(readonly=True)
        with db.cursor() as cur:
            cur.execute("SET LOCAL statement_timeout = '3s'")
            cur.execute("""SELECT count(*), count(*) FILTER (WHERE is_active),
                            to_regclass('listing_priority') IS NOT NULL,
                            to_regclass('description_ai_job') IS NOT NULL
                            FROM market_supply""")
            total, active, review, ai = cur.fetchone()
            cur.execute("""SELECT src.name, count(*),
                       count(*) FILTER (WHERE s.date_last <= CURRENT_TIMESTAMP - interval '168 hours')
                       FROM market_supply s JOIN source_platform src USING(id_source)
                       WHERE s.is_active GROUP BY src.name""")
            counts = {name:(n, stale) for name, n, stale in cur.fetchall()}
            pending = jobs = None
            if review:
                cur.execute("""SELECT count(*) FROM listing_priority JOIN market_supply USING(id_supply)
                               WHERE is_active""")
                pending = cur.fetchone()[0]
            if ai:
                cur.execute("""SELECT count(*) FROM description_ai_job JOIN market_supply USING(id_supply)
                               WHERE completed_at IS NULL AND is_active""")
                jobs = cur.fetchone()[0]
    return dict(total=total, active=active, counts=counts, review=pending, jobs=jobs,
                ms=round((monotonic()-start)*1000))


def _verified(path):
    if path.is_symlink() or path.stat().st_size > 32768:
        return False
    data = read(path)
    dump = path.with_suffix("").with_suffix(".dump")
    if dump.is_symlink() or not dump.is_file():
        return False
    stat = dump.stat()
    return (stat.st_size > 0 and data.get("day") == path.name[5:15] and data.get("size") == stat.st_size
            and data.get("mtime") == stat.st_mtime_ns and type(data.get("listings")) is int
            and type(data.get("prices")) is int)


def _dump_name(name):
    if len(name) != 20 or not name.startswith("rema_") or not name.endswith(".dump"):
        return False
    try:
        return date.fromisoformat(name[5:15]).isoformat() == name[5:15]
    except ValueError:
        return False


def _backup(root, now, notices):
    from .verified_backup import candidates
    failed = any("резервное копирование" in text for text in notices)
    if os.getenv("REMA_DAILY_BACKUP") == "0":
        return "wait", "Отключено", "Автоматические суточные копии выключены."
    path = os.getenv("REMA_BACKUP_DIR", "").strip()
    if path and (not Path(path).is_absolute() or Path(path).as_posix().startswith("//")):
        return "bad", "Настройки", "Проверьте каталог копий службы."
    folders = candidates(root)
    latest, unverified, denied = None, False, False
    for folder in folders:
        try:
            if folder.is_symlink():
                continue
            with os.scandir(folder) as entries:
                dumps = sorted((p.name for p in entries if _dump_name(p.name)), reverse=True)
            for name in dumps:
                stamp = date.fromisoformat(name[5:15])
                marker = (folder/name).with_suffix(".verified.json")
                if stamp <= now.date() and marker.is_file() and _verified(marker):
                    latest = max(latest or stamp, stamp)
                    break
                unverified = True
        except FileNotFoundError:
            continue
        except (ValueError, OSError):
            denied = True
    detail = ("Последнее проверенное восстановление за " + latest.strftime("%d.%m.%Y")
              if latest else "Подтверждённое восстановление не найдено.")
    if failed or (denied and latest != now.date()):
        permission = denied or any("резервное копирование (PermissionError)" in n for n in notices)
        return "bad", ("Проверить доступ" if permission else "Сбой проверки"), detail
    if unverified:
        return "warn", "Без проверки", detail
    if not latest:
        return "wait", "Нет данных", detail
    if (now.date()-latest).days > 1:
        return "warn", "Копия устарела", detail
    return "ok", "Подтверждено", detail


def _photos(media_dir, now):
    counts, paused = [], []
    try:
        if not media_dir.is_dir():
            return "wait", "Нет данных", "Каталог медиа недоступен."
        for source, label in NAMES.items():
            folder = media_dir/".photo-queue"/source
            try:
                with os.scandir(folder) as files:
                    counts.append(sum(1 for f in files if f.name.endswith(".json")
                                      and f.name.isascii() and f.name[:-5].isdecimal()
                                      and f.is_file(follow_symlinks=False)))
                until = read(folder/"pause.json").get("until")
                if type(until) is int and until > now.timestamp():
                    paused.append(label)
            except FileNotFoundError:
                counts.append(0)
    except OSError:
        return "warn", "Недоступно", "Проверьте доступ к очереди фотографий."
    description = " · ".join(f"{key} {count}" for key, count in zip(NAMES.values(), counts))
    if paused:
        description += ". Пауза — " + ", ".join(paused)
    return ("warn" if paused else "ok"), str(sum(counts)), description


def _telegram(directory):
    if os.getenv("REMA_TELEGRAM_ENABLED") != "1":
        return "wait", "Отключено", "Личные уведомления выключены."
    status = read(directory/"telegram-status.json").get("status")
    labels = {
        "sent":("ok", "Доставлено", "Telegram подтвердил приём подборки."),
        "baseline":("ok", "База создана", "Запомнили совпадения без отправки."),
        "quiet":("ok", "Нет новых", "Фильтры проверены при последнем сборе."),
        "cooldown":("wait", "Пауза", "Действует ограничение частоты отправки."),
        "rejected":("bad", "Отказ Telegram", "Проверьте бота и личный чат."),
        "unknown":("warn", "Нет подтверждения", "Ответ не получен. Повтор этой отправки исключён."),
        "invalid":("bad", "Настройки", "Проверьте переменные, правила и доступ к файлам."),
    }
    return labels.get(str(status), ("wait", "Ожидает", "Нужен полный обход с активными объявлениями."))


CAUSES = {
    "access": "Площадка запросила подтверждение входа или доступа.",
    "pause": "Повтор отложен до разрешённого времени.",
    "rate_limit": "Площадка ограничила частоту запросов. Интервал увеличен.",
    "reduced": "Обработана уменьшенная порция. Продолжение по расписанию.",
    "network": "Нет соединения с площадкой. Проверьте сеть и DNS.",
    "layout": "Проверьте изменения разметки и пропавшие поля.",
    "db": "Сбой подключения или записи в PostgreSQL.",
    "area": "Запись пропущена из-за отсутствия площади.",
    "skip": "Все полученные записи пропущены при сохранении.",
    "cache": "Часть обхода пропущена по истории проверок или контрольной точке.",
    "empty": "Ни одной записи. Проверьте наполнение разделов выдачи.",
    "error": "Обход прерван до сохранения данных. Проверьте журнал запуска.",
}


def record_updates(directory, source, code, issue, writes):
    """Храним только счётчики и код причины без сырых ошибок, URL и настроек."""
    from .collection_plan import save
    path = directory/f"{source}-updates.json"
    previous = read(path)
    stats = writes or {}
    count = sum(stats.get(k,0) for k in ("inserted","updated","deactivated"))
    when = int(now_dt().timestamp())
    reason = ""
    if code in (2,4) or stats.get("errors"):
        reason = "db"
    elif "нет соединения" in issue:
        reason = "network"
    elif "HTTP 429" in issue:
        reason = "reduced" if "уменьшенная порция" in issue else "rate_limit"
    elif "плановая пауза" in issue:
        reason = "pause"
    elif "вход" in issue or "доступа" in issue:
        reason = "access"
    elif "разметк" in issue or "поле" in issue:
        reason = "layout"
    elif not count:
        reason = ("area" if stats.get("missing_area") else "skip" if stats.get("skipped")
                  else "error" if code!=0 else "cache" if stats.get("partial") else "empty")
    runs = previous.get("idle")
    runs = runs if type(runs) is int and runs>=0 else 0
    last = previous.get("last_write")
    save(path,dict(updated=when,writes=count,reason=reason,idle=0 if count else runs+1,
                   last_write=when if count else last if type(last) is int else None))


def _update_detail(directory, source, root, now):
    state = read(directory/f"{source}-updates.json")
    bits = []
    reason = CAUSES.get(str(state.get("reason")))
    if type(state.get("writes")) is int:
        bits.append(f"записано {state['writes']}")
    if type(state.get("idle")) is int and state["idle"]:
        bits.append(f"циклов без записи {state['idle']}")
    def local(value):
        return datetime.fromtimestamp(value,TOMSK_TIMEZONE).strftime("%d.%m %H:%M")
    last = state.get("last_write")
    if type(last) is int and 0<last<4102444800:
        bits.append(f"последняя запись {local(last)}")
    if reason:
        bits.append(reason)
    if root is not None:
        logs = root/"logs"
        recovery = read(logs/f"{source}-recovery.json")
        pause = read(logs/f"{source}-pause.json").get("until")
        due = max((x for x in (pause,recovery.get("due"),recovery.get("lease_until"))
                   if type(x) in (float,int) and now.timestamp()<x<4102444800),default=0)
        if due:
            bits.append("повтор не раньше "+local(due))
    return " · ".join(bits), reason and state["reason"]!="cache"


def _sources(directory, notices, counts, *, root=None, now=None):
    plan = read(directory/"collection-plan.json")
    steps = plan.get("steps") if isinstance(plan.get("steps"), dict) else {}
    output = []
    for source, label in NAMES.items():
        step = steps.get(source)
        step = step if isinstance(step, dict) else {}
        message = next((text for text in notices if text.startswith(label+" · ")), step.get("reason", ""))
        status = step.get("status")
        detail = "Нет сводки по активным объявлениям."
        if counts is not None:
            total, stale = counts.get(label, (0, 0))
            detail = f"Активных {total} · без проверки 7 дней {stale}"
        if type(step.get("processed")) is int:
            detail += f" · обработано {step['processed']}"
        level, title = "wait", "Нет данных об обходе"
        if message or status == "partial":
            level, title = "warn", "Неполный обход"
            for keyword, explanation in (("уменьшенная порция", "Уменьшенная порция после HTTP 429"),
                                         ("http 429", "Ограничение частоты (HTTP 429)"),
                                         ("плановая пауза", "Плановая пауза"), ("проверка доступа", "Проверка доступа"),
                                         ("вход", "Проверить вход"), ("нет соединения", "Нет соединения"),
                                         ("разметк", "Проверить разметку")):
                if keyword in str(message).casefold():
                    title = explanation
                    break
        elif status == "running":
            title = "Идёт сбор"
        elif status == "complete":
            level, title = "ok", "Обход завершён"
        elif counts is not None and counts.get(label, (0, 0))[0]:
            title = "Есть снимок"
        layout = read(directory/f"{source}-layout.json")
        if layout.get("layout") or layout.get("fields"):
            detail += " · проверьте разметку"
            level = "warn"
        extra, warning = _update_detail(directory,source,root,now or now_dt())
        if extra:
            detail += " · "+extra
        if warning and level=="ok":
            level,title = "warn","Проверить обновления"
        output.append((label, level, title, detail))
    return output


def _card(name, level, value, detail):
    return (f'<article class="{level}"><h3>{escape(name)}</h3>'
            f'<strong>{escape(value)}</strong><p>{escape(detail)}</p></article>')


def render(config, directory, notices=(), *, rows=None, media_dir=None, root=None, now=None):
    now = (now or now_dt()).astimezone(TOMSK_TIMEZONE)
    root = Path(root or PROJECT_ROOT)
    notices = [text for text in notices if isinstance(text, str)]
    data = {}
    if config:
        try:
            data = _probe(config)
            database = ("ok", "Доступна", f"Активных {data['active']} из {data['total']} · чтение {data['ms']} мс")
        except Exception:
            database = ("bad", "Ошибка чтения", "Проверьте соединение, схему и права доступа PostgreSQL.")
    else:
        database = ("wait", "Без подключения", "Открыт сохранённый снимок. Проверка БД при следующем запуске.")
    counts = data.get("counts")
    if counts is None and rows is not None:
        counts = {}
        for row in rows:
            if row.get("active"):
                site = row["site"]
                total, stale = counts.get(site, (0, 0))
                counts[site] = total+1, stale+int(bool(row.get("stale")))
    systems = [_card("PostgreSQL", *database), _card("Резервные копии", *_backup(root, now, notices)),
               _card("Telegram", *_telegram(directory))]
    queues = []
    for key, label, detail in [("review", "Проверка цен", "Приоритетный повторный обход."),
                               ("jobs", "Анализ описаний", "Ожидают обработки, включая отложенные.")]:
        count = data.get(key)
        if count is None and key == "review" and rows is not None:
            candidates = sum(bool(r.get("active") and r.get("price_issue")) for r in rows)
            queues.append(_card(label, "wait", f"В снимке {candidates}", "Кандидаты на сверку. Очередь в БД не проверена."))
        elif count is None:
            queues.append(_card(label, "wait", "Нет данных", "Нужен доступ к таблице очереди."))
        else:
            queues.append(_card(label, "ok", str(count), detail))
    queues.append(_card("Дозагрузка фотографий", *_photos(Path(media_dir or root/"media"), now)))
    resources = read(directory/"resource-plan.json")
    if all(type(resources.get(k)) is int for k in ("threads","browsers","background")):
        value = "Qwen после сбора" if resources.get("defer_ai") else "Совместная обработка"
        systems.append(_card("Ресурсы", "wait", value, f"Потоки карточек {resources['threads']} · "
                             f"пересъёмка {resources['browsers']} · лимит фоновой проверки {resources['background']}"))
    sources = [_card(*entry) for entry in _sources(directory, notices, counts,root=root,now=now)]
    links = ['<a href="index.html">← Карта и рынок</a>']
    if (directory/"collection-status.html").is_file():
        links.append('<a href="collection-status.html">Ход сбора →</a>')
    return f"""<!doctype html><html lang="ru"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>REMA · Здоровье парсера</title><style>
*{{box-sizing:border-box}}body{{margin:0 auto;padding:32px 5vw;max-width:1180px;background:#f3f6fa;color:#14314a;font:16px/1.5 "Segoe UI",sans-serif}}
nav{{display:flex;flex-wrap:wrap;justify-content:space-between}}a{{color:#08665d}}h1{{line-height:1.2;margin-bottom:8px}}
h2{{margin:28px 0 10px;font-size:19px}}h3{{margin:0 0 8px;font-size:16px}}p{{margin:5px 0;color:#475c70;font-size:14px}}
section{{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:14px}}
article{{border-radius:11px;background:white;padding:18px;border:1px solid #dfe7ef;border-top:4px solid currentColor;overflow-wrap:anywhere}}
strong{{font-size:21px}}article h3{{color:#14314a}}.ok{{color:#0a7060}}.wait{{color:#486681}}.warn{{color:#935100}}.bad{{color:#ad3028}}
@media(max-width:800px){{section{{grid-template-columns:1fr}}body{{padding:22px 4vw}}h1{{font-size:27px}}}}
</style></head><body><nav>{''.join(links)}</nav><main><h1>Здоровье парсера</h1>
<p>Обновлено {now:%d.%m.%Y в %H:%M} по Томску. Данные на момент формирования отчёта.</p>
<h2>Источники</h2><section>{''.join(sources)}</section>
<h2>Очереди</h2><section>{''.join(queues)}</section>
<h2>База и службы</h2><section>{''.join(systems)}</section></main></body></html>"""


def refresh(config, directory, notices=(), **options):
    from .market import publish
    try:
        directory.mkdir(parents=True, exist_ok=True)
        publish(directory/"health.html", render(config, directory, notices, **options))
        return True
    except Exception:
        print("[Рынок] Панель здоровья не обновлена. Проверьте права чтения и записи.")
        return False
