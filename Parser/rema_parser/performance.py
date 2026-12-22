"""Необязательные агрегированные замеры без URL, паролей и содержимого страниц."""
from contextlib import contextmanager
from functools import wraps
import json
from pathlib import Path
from threading import Lock
from time import perf_counter


class Measurements:
    def __init__(self):
        self._lock = Lock()
        self.reset()

    def reset(self, enabled=False):
        with self._lock:
            self.enabled = enabled
            self._values = {}
            self._started = perf_counter()

    @contextmanager
    def time(self, stage):
        if not self.enabled:
            yield
            return
        started = perf_counter()
        try:
            yield
        finally:
            elapsed = perf_counter() - started
            with self._lock:
                item = self._values.setdefault(stage, {"count": 0, "seconds": 0.0, "max_seconds": 0.0})
                item["count"] += 1
                item["seconds"] += elapsed
                item["max_seconds"] = max(item["max_seconds"], elapsed)

    def snapshot(self):
        with self._lock:
            stages = {name: dict(value, mean_seconds=value["seconds"] / value["count"])
                      for name, value in sorted(self._values.items())}
        return {"wall_seconds": perf_counter() - self._started, "stages": stages}

    def write(self, path):
        report = self.snapshot()
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"[Замеры] {path}")
        for name, item in report["stages"].items():
            print(f"  {name}: {item['count']} выз., всего {item['seconds']:.3f} с, "
                  f"среднее {item['mean_seconds'] * 1000:.2f} мс")

    def summary(self, path):
        from .collection_progress import write_json_atomic
        from .records import now_dt,TOMSK_TIMEZONE
        report = self.snapshot()
        report["updated"] = now_dt().astimezone(TOMSK_TIMEZONE).isoformat()
        stages = report["stages"]
        report["longest"] = sorted(stages,key=lambda n:stages[n]["seconds"],reverse=True)[:5]
        write_json_atomic(path,report,indent=2)


measurements = Measurements()


def measured(stage):
    def decorate(function):
        @wraps(function)
        def wrapped(*args, **kwargs):
            if not measurements.enabled:
                return function(*args, **kwargs)
            with measurements.time(stage):
                return function(*args, **kwargs)
        return wrapped
    return decorate
