"""Один сбор на площадку и последовательные запуски службы."""
import os
import subprocess
import time
import traceback
from contextlib import ExitStack, contextmanager
from datetime import timedelta

from .records import TOMSK_TIMEZONE, now_dt


def windows_service_session():
    """В сеансе 0 Windows обычный Chromium не открывает окон на рабочем столе пользователя."""
    if os.name != "nt":
        return False
    import ctypes

    session = ctypes.c_ulong()
    ok = ctypes.windll.kernel32.ProcessIdToSessionId(os.getpid(), ctypes.byref(session))
    return bool(ok and session.value == 0)


def service_interval():
    value = os.getenv("REMA_SERVICE_INTERVAL_MINUTES", "120")
    if not value.isascii() or not value.isdecimal() or len(value) > 5 or not 1 <= int(value) <= 10080:
        raise ValueError("REMA_SERVICE_INTERVAL_MINUTES должна быть от 1 до 10080 минут")
    return int(value)


class CollectionBusy(Exception):
    pass


@contextmanager
def service_ollama():
    """Запускать только настроенную локальную модель. Чужой процесс не останавливаем."""
    import requests
    from .description_ai import ollama_session

    url = os.getenv("REMA_OLLAMA_URL", "").rstrip("/")
    if url != "http://127.0.0.1:11434":
        yield
        return
    process = None
    try:
        with ollama_session(url) as session:
            try:
                try:
                    response = session.get(url + "/api/tags", timeout=5, allow_redirects=False)
                except requests.ConnectionError:
                    print("[Служба] Запускаю локальный Ollama для обработки описаний.", flush=True)
                    env = {k: v for k, v in os.environ.items() if not k.startswith(("REMA_", "DB_", "PG"))}
                    env["OLLAMA_HOST"] = "127.0.0.1:11434"
                    process = subprocess.Popen([os.environ["REMA_SERVICE_OLLAMA_EXE"], "serve"],
                                               env=env, stdin=subprocess.DEVNULL)
                    for _ in range(60):
                        if process.poll() is not None:
                            raise OSError("Ollama завершился при запуске")
                        time.sleep(0.5)
                        try:
                            response = session.get(url + "/api/tags", timeout=5, allow_redirects=False)
                            break
                        except requests.ConnectionError:
                            continue
                    else:
                        raise OSError("Ollama не запустился за 30 секунд")
                response.raise_for_status()
                models = [item["name"] for item in response.json()["models"]]
                model = os.getenv("REMA_OLLAMA_MODEL", "qwen3:4b")
                if model in models or model + ":latest" in models:
                    print(f"[Служба] Ollama доступен. Модель {model} установлена.", flush=True)
                else:
                    print(f"[Служба] Модель {model} отсутствует в списке Ollama.", flush=True)
            except (OSError, ValueError, KeyError, TypeError) as error:
                print(f"[Служба] Не удалось проверить Ollama ({type(error).__name__}). Сбор продолжится.", flush=True)
        yield
    finally:
        if process is not None and process.poll() is None:
            process.terminate()
            process.wait(timeout=15)


@contextmanager
def reserve_sources(directory, sources):
    """Блокировки снимает ОС при закрытии файлов, в том числе после аварии."""
    directory.mkdir(parents=True, exist_ok=True)
    with ExitStack() as stack:
        for source in sorted(sources):
            handle = stack.enter_context((directory / f"collect_{source}.lock").open("a+b"))
            handle.seek(0)
            try:
                if os.name == "nt":
                    import msvcrt
                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except (BlockingIOError, PermissionError) as error:
                raise CollectionBusy(f"Уже идёт сбор {source}. Повторный запуск пропущен.") from error
        yield


def run_service(run_once, minutes, control=None, *, recovery_root=None):
    """Возобновление отдельных источников не сдвигает срок полного сбора."""
    try:
        following = control.restore(minutes) if control else None
        if following:
            print(f"[Служба] Следующий сбор в {following:%Y-%m-%d %H:%M:%S} (Томск).", flush=True)
        while True:
            request = control.wait(following) if control and following else None
            if recovery_root and following:
                from .recovery import pending, take_due
                jobs = pending(recovery_root,include_reserved=True)
                due = following.timestamp()
                time.sleep(max(0, min(due, min(jobs.values(), default=due)) - time.time()))
                if time.time() < due:
                    request = take_due(recovery_root, jobs)
                    if not request:
                        time.sleep(max(0, due - time.time()))
            custom = request is not None and request["mode"] != "full"
            action = ("повтор площадок" if custom and request["mode"] == "recovery"
                      else "выборочный сбор" if custom else "полный сбор")
            print(f"[Служба] {now_dt().astimezone(TOMSK_TIMEZONE):%Y-%m-%d %H:%M:%S} Томск. Начинаю {action}.", flush=True)
            try:
                if control:
                    code = run_once(control.begin(request, following))
                else:
                    code = run_once(request) if recovery_root else run_once()
            except Exception:
                traceback.print_exc()
                code = 1
            if code == 130:
                break
            if not custom and not (request and code == 8):
                following = now_dt().astimezone(TOMSK_TIMEZONE) + timedelta(minutes=minutes)
            print(f"[Служба] Код {code}. Следующий сбор в {following:%Y-%m-%d %H:%M:%S} (Томск).", flush=True)
            if control:
                control.finish(following, code)
            elif not recovery_root:
                time.sleep(minutes * 60)
    except KeyboardInterrupt:
        pass
    print("[Служба] Остановлена.", flush=True)
    return 0
