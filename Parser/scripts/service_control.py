"""Одноразовые команды приложения в закрытом каталоге установленной службы."""
from copy import copy
from datetime import datetime
import json
import os
import time
from uuid import uuid4

from rema_parser.records import TOMSK_TIMEZONE, now_dt


def tomsk():
    return now_dt().astimezone(TOMSK_TIMEZONE)


def valid_request(payload, ticket):
    if not isinstance(payload, dict) or not ticket or payload.get("ticket") != ticket:
        return False
    key = payload.get("id")
    if not isinstance(key, str) or len(key) != 32 or any(c not in "0123456789abcdef" for c in key):
        return False
    fields = {"ticket", "id", "mode"}
    if payload.get("mode") in ("full", "hold"):
        return set(payload) == fields
    choices = {
        "mode": ("trial", "write"), "source": ("all", "ru09", "avito", "cian"),
        "operation": ("sale", "rent", "both"), "kind": ("commercial", "land", "both"),
        "pages": ("1", "3", "5", "10"), "limit": ("1", "5", "20", "all"),
    }
    return set(payload) == fields.union(choices) and all(payload[k] in values for k, values in choices.items())


def collection_options(options, request, log):
    """Сформировать параметры на основе текущей версии CLI в процессе сбора."""
    opts = copy(options)
    opts.log = str(log)
    if not request:
        return opts
    if request["mode"] == "recovery":
        from rema_parser.recovery import configure
        return configure(opts, request)
    if request["mode"] == "full":
        opts.ru09_recheck_hours = 0
        opts.cian_recheck_hours = 0
        return opts
    opts.full = False
    opts.source = request["source"]
    if opts.source != "all":
        opts.sources = (opts.source,)
    opts.operation, opts.property_type = request["operation"], request["kind"]
    opts.pages = int(request["pages"])
    opts.limit = None if request["limit"] == "all" else int(request["limit"])
    opts.no_removal_check = True
    opts.no_db = request["mode"] == "trial"
    opts.cian_audit = str(log.with_suffix(".cian.json"))
    if opts.no_db:
        target = log.parent.parent / "exports" / "desktop" / log.stem.removeprefix("server_")
        opts.export, opts.media_dir = str(target / "result"), str(target / "media")
        opts.enrich_descriptions = False
    return opts


class ServiceControl:
    def __init__(self, root, resume_at=None):
        self.root = root
        self.directory = root / "logs" / "desktop"
        self.status = self.directory / "state.json"
        self.request = self.directory / "request.json"
        self.logs = root / (os.getenv("REMA_LOG_DIR") or "logs")
        self.resume_at = resume_at
        self.state = {}
        self.failed = False

    def publish(self, phase, due, **details):
        self.state = dict(version=1, phase=phase, due=due.isoformat() if due else "",
                          ticket=uuid4().hex if phase == "idle" else "", **details)
        try:
            self.directory.mkdir(parents=True, exist_ok=True)
            pending = self.status.with_suffix(".tmp")
            pending.write_text(json.dumps(self.state), encoding="utf-8")
            pending.replace(self.status)
            self.failed = False
        except OSError:
            # При потере доступа к файлу состояния сбор по расписанию продолжается.
            if not self.failed:
                print("[Служба] Не удалось обновить состояние для приложения.", flush=True)
            self.failed = True

    def restore(self, minutes):
        due = self.resume_at
        last = {}
        try:
            data = json.loads(self.status.read_text(encoding="utf-8-sig"))
            if isinstance(data, dict) and data.get("version") == 1 and data.get("phase") in ("idle", "manual", "hold"):
                if not due:
                    due = datetime.fromisoformat(data["due"]).astimezone(TOMSK_TIMEZONE)
                last = {key: data[key] for key in ("id", "log", "code", "mode") if key in data}
                if data["phase"] == "manual":
                    last["code"] = 130
        except (OSError, KeyError, ValueError, TypeError, OverflowError):
            pass
        if due and 0 < (due - tomsk()).total_seconds() <= minutes * 60:
            self.publish("idle", due, **last)
            return due
        return None

    def take(self):
        try:
            # Запрос публикуется переименованием. Один билет действует до первого запуска.
            with self.request.open("rb") as stream:
                raw = stream.read(1025)
                age = time.time() - os.fstat(stream.fileno()).st_mtime
            self.request.unlink()
            if len(raw) <= 1024 and -2 <= age < 15:
                item = json.loads(raw)
                if valid_request(item, self.state.get("ticket")):
                    return item
        except (OSError, ValueError, RecursionError):
            pass
        return None

    def wait(self, due):
        from rema_parser.recovery import pending, take_due
        jobs = pending(self.root,include_reserved=True)
        while (remaining := (due - tomsk()).total_seconds()) > 0:
            item = self.take()
            if item and tomsk() < due:
                if item["mode"] != "hold":
                    return item
                # Окно для остановки через диспетчер служб Windows. При сбое клиента пауза ограничена.
                last = {key: self.state[key] for key in ("id", "log", "code", "mode") if key in self.state}
                self.publish("hold", due, **dict(last, id=item["id"]))
                time.sleep(60)
                self.publish("idle", due, **last)
            elif jobs and min(jobs.values()) <= time.time() and tomsk() < due:
                # Команды оператора и очередной полный сбор имеют приоритет.
                recovery = take_due(self.root, jobs)
                if recovery:
                    return recovery
                # У отдельной площадки срок мог сдвинуться. Не теряем остальные задания.
                jobs = {key: max(stamp,time.time()+60) for key, stamp in
                        pending(self.root,include_reserved=True).items()}
            else:
                time.sleep(min(1, remaining))
        return None

    def begin(self, request, due):
        stamp = tomsk().strftime("%Y-%m-%d_%H-%M-%S_%f")
        mode = request["mode"] if request else "schedule"
        manual = mode in ("trial", "write", "recovery")
        prefix = "recovery_" if mode == "recovery" else "server_" if manual else "collect_"
        name = prefix + stamp + ".log"
        self.publish("manual" if manual else "full", due if manual else None,
                     id=request["id"] if request else "", mode=mode, log=name)
        if request and self.failed:
            raise OSError("Не удалось подтвердить команду приложения")
        return {"request": request, "log": str(self.logs / name)}

    def finish(self, due, code):
        details = {key: self.state[key] for key in ("id", "log", "mode") if key in self.state}
        self.publish("idle", due, code=code, **details)
