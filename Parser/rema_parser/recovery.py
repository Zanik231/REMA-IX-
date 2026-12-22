"""Отдельный повтор площадки между плановыми запусками Windows и CLI."""
import json
import math
import os
import socket
import time
from pathlib import Path
from uuid import uuid4

from .collection_progress import write_json_atomic


HOSTS = {"ru09": "www.tomsk.ru09.ru", "avito": "www.avito.ru", "cian": "tomsk.cian.ru"}
LEASE_SECONDS = 600


def network_failure(error):
    message = str(error).casefold()
    return any(s in message for s in ("nameresolutionerror", "err_name_not_resolved", "getaddrinfo failed",
                                      "failed to resolve", "temporary failure in name resolution",
                                      "err_internet_disconnected", "network is unreachable", "winerror 10051"))


def _read(path):
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            return data
    except (OSError, ValueError, RecursionError):
        pass
    return {}


def _path(root, source):
    return Path(root) / "logs" / f"{source}-recovery.json"


def _session_time(root, filename):
    path = Path(root) / (filename or os.getenv("REMA_CIAN_COOKIES_FILE") or "config/cian-browser-cookies.json")
    try:
        return path.stat().st_mtime_ns
    except OSError:
        return 0


def _next_login_check(root):
    due = max(_until(root, "cian"), math.ceil(time.time()) + 600)
    write_json_atomic(_path(root, "cian"), dict(due=due, attempt=0))


def wait_for_login(root, filename=None):
    try:
        write_json_atomic(Path(root) / "logs/cian-login-wait.json", {"mtime": _session_time(root, filename)})
        _next_login_check(root)
    except OSError:
        print("[cian] Проверка обновления входа отложена до планового сбора.")


def login_ready(root, filename=None):
    """Проверяем только обновление файла, не открывая гостевые страницы."""
    previous = _read(Path(root) / "logs/cian-login-wait.json").get("mtime")
    if previous is None:
        return True
    current = _session_time(root, filename)
    if current and current != previous:
        return True
    _next_login_check(root)
    print("[cian/пауза] Ожидаю обновления входа. Запрос не отправлен.")
    return False


def _until(root, source):
    # Сроки принадлежат загрузчикам. Планировщик их не изменяет и не снимает.
    pause = _read(Path(root) / "logs" / f"{source}-pause.json").get("until")
    return math.ceil(pause) if type(pause) in (float, int) and 0 < pause <= 253402300800 else 0


def record_result(root, source, *, offline=False, paused=False):
    path = _path(root, source)
    now = math.ceil(time.time())
    until = _until(root, source) if paused or offline else 0
    try:
        if offline:
            previous = _read(path).get("attempt", 0)
            attempt = min(5, previous + 1) if type(previous) is int and previous >= 0 else 1
            due = max(until, now + min(60, 5 * 2 ** (attempt - 1)) * 60)
            print(f"[{source}/сеть] Ошибка сети или DNS. Проверю доступность через {due - now} сек.")
        elif until > now:
            due, attempt = until, 0
            print(f"[{source}] До окончания паузы {due - now} сек. Затем возможен отдельный повтор.")
        else:
            path.unlink(missing_ok=True)
            return
        write_json_atomic(path, dict(due=due, attempt=attempt))
    except OSError:
        print(f"[{source}/сеть] Не удалось сохранить расписание повтора.")


def _due(data, *, include_reserved=False):
    due = data.get("due")
    if due == 0:
        lease = data.get("lease_until")
        if type(lease) is int and (include_reserved or lease <= time.time()):
            due = lease
    return due if type(due) is int and 0 < due <= 253402300800 else 0


def pending(root, *, include_reserved=False):
    jobs = {}
    for source in HOSTS:
        due = _due(_read(_path(root, source)), include_reserved=include_reserved)
        if due:
            jobs[source] = max(due, _until(root, source))
    return jobs


def take_due(root, jobs):
    """Результат снимает резервирование. После аварии повтор снова доступен."""
    from .runner import CollectionBusy, reserve_sources
    ready = []
    now = time.time()
    request_id = uuid4().hex
    for source, due in jobs.items():
        if source not in HOSTS or due > now:
            continue
        path = _path(root, source)
        try:
            # Тот же системный замок, что при загрузке, исключает повтор
            # параллельно с долгим обходом или выдачей другим процессом.
            locks = Path(root)/(os.getenv("REMA_LOG_DIR") or "logs")
            with reserve_sources(locks, [source]):
                data = _read(path)
                stamp = _due(data)
                if not 0 < stamp <= now or _until(root, source) > now:
                    continue
                write_json_atomic(path, dict(due=0, attempt=data.get("attempt", 0),
                                             lease_until=math.ceil(now)+LEASE_SECONDS, request=request_id))
                ready.append(source)
        except CollectionBusy:
            continue
        except OSError:
            print(f"[{source}/сеть] Не удалось подтвердить повтор. Ожидаю планового сбора.")
    if ready:
        return dict(mode="recovery", sources=ready, id=request_id)


def dns_available(root, source):
    state = _read(_path(root, source))
    if not state.get("attempt"):
        return True
    try:
        socket.getaddrinfo(HOSTS[source], 443, type=socket.SOCK_STREAM)
    except OSError:
        record_result(root, source, offline=True)
        return False
    return True


def configure(options, request):
    options.recovery = True
    options.sources = tuple(name for name in HOSTS if name in request["sources"])
    if not options.sources:
        raise ValueError("Не задана площадка для повтора.")
    options.no_geocode = True
    options.enrich_descriptions = False
    return options
