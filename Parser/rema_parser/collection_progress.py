"""Продолжение прерванного обхода Авито и Циана в службе."""
import hashlib
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile
import time


# На Авито одна штатная пауза после HTTP 429 может длиться сутки.
MAX_AGE = {"cian": 24 * 3600, "avito": 48 * 3600}


def service_progress(root, source, args, config):
    if (source not in MAX_AGE or not getattr(args, "service", False) or args.no_db
            or args.pages is not None or args.limit is not None or args.export):
        return None
    # У разных БД, архивов и поисковых фильтров разный набор готовых карточек.
    # В файл не попадают ни параметры подключения, ни адреса поиска.
    urls = [os.getenv(f"REMA_{source.upper()}_{suffix}_URL", "")
            for suffix in ("SALE", "RENT", "LAND_SALE", "LAND_RENT")]
    scope = [source, args.operation, args.property_type, str(args.media_dir or "media"), urls,
             [config.get(key) for key in ("host", "port", "database", "user")]]
    digest = hashlib.sha256(json.dumps(scope).encode()).hexdigest()
    return ServiceProgress(root / "logs" / f"{source}-progress.json", source, digest)


class ServiceProgress:
    def __init__(self, path, source, scope):
        self.path = path
        self.source = source
        self.scope = scope
        self.started = int(time.time())
        self.previous = set()
        self.saved = set()
        self.skipped = set()
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if data["scope"] != scope:
                return
            started, ids = data["started"], data["ids"]
            if type(started) is not int or not isinstance(ids, list) or not all(
                    isinstance(i, str) and i.isascii() and i.isdecimal() and len(i) <= 100 for i in ids):
                raise ValueError
            if not 0 <= self.started - started < MAX_AGE[source]:
                return
            # Новая пауза не продлевает срок уже собранных данных.
            self.started = started
            self.previous = set(ids)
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

    def finish(self, *, paused):
        """Вызывать только после успешной фиксации последней транзакции БД."""
        if self.previous:
            print(f"[{self.source}] Пропущено уже сохранённых карточек: {len(self.skipped)}.", flush=True)
        try:
            if not paused:
                self.path.unlink(missing_ok=True)
            elif self.saved:
                ids = sorted(self.previous | self.saved)
                state = dict(scope=self.scope, started=self.started, ids=ids)
                self.path.parent.mkdir(parents=True, exist_ok=True)
                with NamedTemporaryFile(dir=self.path.parent, delete=False) as file:
                    staging = Path(file.name)
                try:
                    staging.write_text(json.dumps(state), encoding="utf-8")
                    staging.replace(self.path)
                finally:
                    staging.unlink(missing_ok=True)
                print(f"[{self.source}] Для продолжения обхода сохранено ID: {len(ids)}.", flush=True)
        except OSError:
            print(f"[{self.source}] Не удалось обновить {self.path.name}. Возможен повтор карточек.", flush=True)
