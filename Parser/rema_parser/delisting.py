"""Проверка пропавших ID после успешного полного обхода браузерных площадок."""
from bisect import bisect_right
import json
from math import ceil
import time

from .collection_progress import write_json_atomic
from .recovery import network_failure
from .records import PROPERTY_VIEWS, STATUS_REMOVED, SourceError, SourcePaused, new_listing


class ListingReview:
    def __init__(self, args, db):
        self.args = args
        self.db = db if getattr(args, "full", False) and not getattr(args, "no_db", False) else None
        self.unbounded = (getattr(args, "pages", None) is None and not getattr(args, "limit", None)
                          and not getattr(args, "ids", None))
        self.limit = (getattr(args, "removal_limit", None)
                      if self.db is not None and self.unbounded and not getattr(args, "no_removal_check", False)
                      else 0)
        self.seen = set()
        self.missing = {}
        self.priority = {}
        if self.db is not None and self.unbounded and hasattr(self.db,"priority_ids"):
            queued = self.db.priority_ids()
            if isinstance(queued,dict):
                self.priority = queued

    def ordered(self, cards, active, validate):
        """Сначала подтверждаем доступ к выдаче, затем ограниченная очередь прямых ссылок."""
        first = True
        for pair in cards:
            if first and self.priority:
                first = False
                selected = set()
                budget = {True: 3, False: 2}
                for identifier, suspicious in self.priority.items():
                    if identifier not in active or identifier in self.seen or not budget[suspicious]:
                        continue
                    try:
                        canonical, url = validate(active[identifier])
                    except (SourceError, ValueError, TypeError):
                        continue
                    if canonical != identifier:
                        continue
                    budget[suspicious] -= 1
                    selected.add(identifier)
                    self.seen.add(identifier)
                    yield identifier, url, True
                    if not any(budget.values()):
                        break
                if selected:
                    print(f"[Очередь] Проверены ссылки приоритетных карточек — {len(selected)}.")
            yield pair[0],pair[1],False

    def active(self, kind, operation):
        if self.db is None:
            return {}
        urls = self.db.active_listing_urls(operation, object_view=PROPERTY_VIEWS[kind])
        return urls if isinstance(urls, dict) else {}

    def complete(self, kind, operation, urls, ids):
        if not self.unbounded:
            return
        self.seen.update(ids)
        coverage = getattr(self.args, "coverage", None)
        if coverage is not None and coverage.observe_section(PROPERTY_VIEWS[kind], operation, ids) is False:
            return
        if coverage is not None and not ids and len(urls) >= 5:
            coverage.empty_section(PROPERTY_VIEWS[kind], operation, len(urls))
            return
        if self.limit != 0:
            for identifier in urls.keys() - ids:
                self.missing[identifier] = (kind, operation, urls[identifier])

    def check_missing(self, root, source, source_name, check):
        # Объявление могло сменить раздел. Решение принимаем после всех выдач.
        ids = sorted(self.missing.keys() - self.seen)
        if not ids:
            return
        # Не начинаем каждый раз с тех же нераспознанных или ещё активных карточек.
        cursor = root / "logs" / f"{source}-removal.json"
        start = 0
        try:
            previous = json.loads(cursor.read_text(encoding="utf-8"))["last"]
            start = bisect_right(ids, previous)
        except (OSError, ValueError, KeyError, TypeError, RecursionError):
            pass
        limit = self.limit if self.limit is not None else min(30, max(5, ceil(len(ids) / 10)))
        batch = (ids[start:] + ids[:start])[:limit]
        print(f"[{source}] Отсутствуют в выдаче: {len(ids)}. Проверяю по ссылкам: {len(batch)}.", flush=True)
        last = None
        try:
            for identifier in batch:
                kind, operation, url = self.missing[identifier]
                try:
                    removed = check(identifier, url, kind, operation)
                except SourcePaused:
                    raise
                except (SourceError, OSError) as error:
                    if network_failure(error):
                        raise SourcePaused(str(error)) from error
                    print(f"[{source}/снятие] ID {identifier}: статус не изменён. {error}", flush=True)
                    removed = False
                last = identifier
                if removed:
                    row = new_listing(source_name, identifier, url, operation)
                    row.update(check_status=STATUS_REMOVED, object_view=PROPERTY_VIEWS[kind])
                    print(f"[{source}/снятие] ID {identifier}: подтверждено снятие.", flush=True)
                    yield row
                time.sleep(1)
        finally:
            if last:
                try:
                    write_json_atomic(cursor, {"last": last})
                except OSError:
                    print(f"[{source}/снятие] Не удалось сохранить позицию проверки.")
