"""Состояние повторных и прерванных обходов в службе."""
import hashlib
import json
import os
from pathlib import Path
from tempfile import mkstemp
import time

from .collection_output import detail
from .records import operations, property_kinds


# На Авито одна штатная пауза после HTTP 429 может длиться сутки.
MAX_AGE = {"cian": 24 * 3600, "avito": 48 * 3600}


def write_json_atomic(path, data, *, indent=None):
    """Читатели видят либо прежний JSON, либо полностью записанный новый."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = mkstemp(dir=path.parent, prefix=f".{path.name}-", suffix=".tmp")
    staging = Path(name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as file:
            json.dump(data, file, ensure_ascii=False, indent=indent, default=str)
        staging.replace(path)
    finally:
        staging.unlink(missing_ok=True)


def collection_scope(source, args, config):
    urls = [os.getenv(f"REMA_{source.upper()}_{suffix}_URL", "")
            for suffix in ("SALE", "RENT", "LAND_SALE", "LAND_RENT")]
    scope = [source, args.operation, args.property_type, str(args.media_dir or "media"), urls,
             [config.get(key) for key in ("host", "port", "database", "user")]]
    return hashlib.sha256(json.dumps(scope).encode()).hexdigest()


class RecentRu09:
    """Срок от последней подтверждённой проверки каждого ID. Пропуск срок не продлевает."""
    def __init__(self, root, args, config):
        self.path = root / "logs/ru09-recent.json"
        self.scope = collection_scope("ru09", args, config)
        self.started = int(time.time())
        self.saved = set()
        self.previous = set()
        self.signals = {}
        self.old_signals = {}
        self.ttl = args.ru09_recheck_hours * 3600
        self.interval = max(60, int(getattr(args, "interval_minutes", 120)) * 60)
        self.checked = {}
        self.carried = {}
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if (data["scope"] == self.scope and type(data["started"]) is int
                    and 0 <= self.started - data["started"] < self.ttl
                    and isinstance(data["ids"], list)):
                previous = data.get("checked", {})
                if not isinstance(previous, dict):
                    raise ValueError
                # Формат первой версии содержал одну дату на весь список.
                for identifier in data["ids"]:
                    if not isinstance(identifier, str):
                        continue
                    stamp = previous.get(identifier, data["started"] if "checked" not in data else None)
                    if type(stamp) is int and stamp <= data["started"] and 0 <= self.started-stamp < self.ttl:
                        self.checked[identifier] = stamp
                self.previous = set(self.checked)
                self.interval = max(self.interval, self.started - data["started"])
                if isinstance(data.get("signals"), dict):
                    self.old_signals = data["signals"]
        except FileNotFoundError:
            pass
        except (OSError, ValueError, KeyError, TypeError, RecursionError):
            print("[ru09] Не удалось прочитать список недавних проверок. Проверяю все карточки.")

    def take(self):
        # Под блокировкой площадки расходуем список до первого запроса.
        # Если процесс прервётся, следующий запуск проверит все карточки.
        try:
            self.path.unlink(missing_ok=True)
            return self.previous
        except OSError:
            print("[ru09] Не удалось сбросить список недавних проверок. Проверяю все карточки.")
            self.previous.clear()
            return self.previous

    def balance(self, deferred, catalog_size):
        """Переносим часть будущего пика на этот обход, не откладывая просроченные ID."""
        from math import ceil
        slots = max(2, ceil(self.ttl / self.interval))
        no_signal = sum(1 for i in deferred if not self.signals.get(i))
        goal = ceil((catalog_size-no_signal) / slots + no_signal / 2)
        due = catalog_size - len(deferred)
        advance = max(0, goal - due)
        if advance and catalog_size >= 20:
            # При равных сроках перемешиваем номера независимо от раздела и сортировки сайта.
            candidates = [i for i in deferred if self.started - self.checked[i] >= self.interval]
            candidates.sort(key=lambda i: (self.checked[i], bool(self.signals.get(i)),
                                           hashlib.sha256(i.encode()).digest()))
            earlier = candidates[:advance]
            deferred.difference_update(earlier)
            if earlier:
                print(f"[ru09] Равномерная перепроверка. Заранее проверю карточек {len(earlier)}.")
        # Если в выдаче нет достаточно данных для отпечатка, сохраняем прежний
        # предел в один пропуск. Подтверждённое совпадение не сдвигает дату.
        self.carried = {i: self.checked[i] for i in deferred
                        if self.signals.get(i) and self.signals[i] == self.old_signals.get(i)}

    def finish(self):
        try:
            checked = self.carried | dict.fromkeys(self.saved, self.started)
            write_json_atomic(self.path, dict(scope=self.scope, started=self.started, ids=sorted(checked),
                              checked=checked, signals={i:self.signals[i] for i in checked if i in self.signals}))
        except OSError:
            print("[ru09] Не удалось записать список недавних проверок.")


class RecentCian:
    """Сравнение с последней успешно открытой и сохранённой карточкой."""
    def __init__(self, root, args, config):
        self.path = root / "logs/cian-recent.json"
        self.scope = collection_scope("cian", args, config)
        self.started = int(time.time())
        self.previous, self.current, self.saved = {}, {}, {}
        self.deferred = set()
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            self.path.unlink()
            if (data["scope"] == self.scope and type(data["started"]) is int
                    and 0 <= self.started - data["started"] < args.cian_recheck_hours * 3600
                    and isinstance(data["items"], dict)):
                self.previous = data["items"]
        except FileNotFoundError:
            pass
        except (OSError, ValueError, KeyError, TypeError, RecursionError):
            print("[cian] Не удалось прочитать список недавних проверок. Проверяю все карточки.")

    def observe(self, identifier, kind, url, text, photo):
        # Одна ссылка и неполная разметка не подтверждают неизменность цены.
        if not any(ch.isdigit() for ch in text) or not any(unit in text.casefold() for unit in ("₽", "руб")):
            self.current.pop(identifier, None)
            return
        payload = json.dumps([kind, url, text, photo], ensure_ascii=False)
        self.current[identifier] = hashlib.sha256(payload.encode()).hexdigest()

    def skip(self, identifier, active):
        if (identifier in active and identifier in self.current
                and self.previous.get(identifier) == self.current[identifier]):
            self.deferred.add(identifier)
            return True
        return False

    def confirm(self, identifier):
        if identifier in self.current:
            self.saved[identifier] = self.current[identifier]

    def finish(self):
        print(f"[cian] Недавно проверено, без повторного запроса: {len(self.deferred)}.")
        try:
            write_json_atomic(self.path, dict(scope=self.scope, started=self.started, items=self.saved))
        except OSError:
            print("[cian] Не удалось сохранить список недавних проверок.")


def service_progress(root, source, args, config):
    if (source not in MAX_AGE or not getattr(args, "service", False) or args.no_db
            or args.pages is not None or args.limit is not None or args.export):
        return None
    # У разных БД, архивов и поисковых фильтров разный набор готовых карточек.
    # В файл не попадают ни параметры подключения, ни адреса поиска.
    digest = collection_scope(source, args, config)
    return ServiceProgress(root / "logs" / f"{source}-progress.json", source, digest)


def collection_sections(args, progress=None):
    """После паузы даём очередь следующему разделу, сохраняя все разделы в обходе."""
    sections = [(kind, op) for kind in property_kinds(args) for op in operations(args.operation)]
    plan = getattr(args,"collection_plan",None)
    if plan and plan.current and not (progress and progress.next_section):
        sections = plan.sections(plan.current,sections)
    if not progress or len(sections) < 2:
        yield from sections
        return
    labels = [f"{kind}/{op}" for kind, op in sections]
    start = labels.index(progress.next_section) if progress.next_section in labels else 0
    for offset in range(len(sections)):
        index = (start + offset) % len(sections)
        progress.following_section = labels[(index + 1) % len(sections)]
        detail(f"[{progress.source}] Начинаю раздел {labels[index]}.")
        yield sections[index]


class ServiceProgress:
    def __init__(self, path, source, scope):
        self.path = path
        self.source = source
        self.scope = scope
        self.started = int(time.time())
        self.previous = {}
        self.saved = set()
        self.skipped = set()
        self.next_section = self.following_section = None
        self._checkpoint_count = 0
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if data["scope"] != scope:
                return
            started, ids = data["started"], data["ids"]
            if type(started) is not int or not isinstance(ids, list) or not all(
                    isinstance(i, str) and i.isascii() and i.isdecimal() and len(i) <= 100 for i in ids):
                raise ValueError
            # У старого формата одна дата на все ID. У новых попыток свой срок,
            # поэтому пауза не продлевает и не сокращает срок других карточек.
            later = data.get("later", {})
            if not isinstance(later, dict) or any(
                    type(stamp) is not int or stamp < started for stamp in later.values()):
                raise ValueError
            for identifier in ids:
                stamp = later.get(identifier, started)
                if 0 <= self.started - stamp < MAX_AGE[source]:
                    self.previous[identifier] = stamp
            # Порядок разделов не даёт права пропускать просроченные ID.
            if started <= self.started and isinstance(data.get("next_section"), str):
                self.next_section = data["next_section"]
            if self.previous:
                print(f"[{source}] Продолжаю обход. Ранее сохранено карточек: {len(self.previous)}.", flush=True)
        except FileNotFoundError:
            pass
        except (OSError, ValueError, TypeError, KeyError, RecursionError):
            print(f"[{source}] Не удалось прочитать {path.name}. Начинаю обход заново.", flush=True)

    def should_skip(self, identifier):
        if identifier in self.previous:
            self.skipped.add(identifier)
            return True
        return identifier in self.saved

    def mark_saved(self, identifier):
        self.saved.add(identifier)
        # Запуск без новых готовых карточек не сдвигает очередь разделов.
        self.next_section = self.following_section

    def checkpoint(self):
        """Сохранить ID с готовыми медиа только после подтверждения транзакции БД."""
        if len(self.saved) == self._checkpoint_count:
            return
        stamps = self.previous | dict.fromkeys(self.saved, self.started)
        first = min(stamps.values())
        state = dict(scope=self.scope, started=first, ids=sorted(stamps), next_section=self.next_section,
                     later={i: stamp for i, stamp in stamps.items() if stamp != first})
        try:
            write_json_atomic(self.path, state)
            self._checkpoint_count = len(self.saved)
        except OSError:
            print(f"[{self.source}] Не удалось обновить {self.path.name}. Возможен повтор карточек.", flush=True)

    def finish(self, *, paused):
        if self.previous:
            print(f"[{self.source}] Пропущено уже сохранённых карточек: {len(self.skipped)}.", flush=True)
        if paused:
            self.checkpoint()
            if self._checkpoint_count:
                count = len(self.previous) + self._checkpoint_count
                print(f"[{self.source}] Для продолжения обхода сохранено ID: {count}.", flush=True)
                if self.next_section and self._checkpoint_count == len(self.saved):
                    print(f"[{self.source}] Следующий обход начнётся с {self.next_section}.", flush=True)
            return
        try:
            self.path.unlink(missing_ok=True)
        except OSError:
            print(f"[{self.source}] Не удалось удалить {self.path.name}.", flush=True)
