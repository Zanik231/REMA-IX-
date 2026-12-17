import threading
import time
from typing import Any, Callable, TypeVar

T = TypeVar("T")

_lock = threading.Lock()
_store: dict[str, tuple[float, Any]] = {}


def get_or_set(key: str, ttl_seconds: float, loader: Callable[[], T]) -> T:
    now = time.monotonic()
    with _lock:
        entry = _store.get(key)
        if entry is not None and entry[0] > now:
            return entry[1]

    value = loader()
    with _lock:
        _store[key] = (time.monotonic() + ttl_seconds, value)
    return value


def invalidate(prefix: str | None = None) -> None:
    with _lock:
        if prefix is None:
            _store.clear()
            return
        for key in [k for k in _store if k.startswith(prefix)]:
            del _store[key]