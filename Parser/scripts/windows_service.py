"""Точка входа WinSW. Главный процесс Python получает команду остановки напрямую."""
from datetime import datetime
import json
import os
from pathlib import Path
import subprocess
import sys
import time

CODE = Path(__file__).resolve().parents[1]
ROOT = Path(os.getenv("REMA_SERVICE_ROOT") or CODE)


def load_config():
    if not (ROOT / "config/rema_config.bat").is_file():
        raise FileNotFoundError("Нет config/rema_config.bat в каталоге службы")
    # BAT используется только для чтения настроек. Содержимое окружения не журналируем.
    command = Path(os.environ["SystemRoot"]) / "System32/cmd.exe"
    result = subprocess.run(
        f'"{command}" /d /u /q /c call "%REMA_ENV_BAT%" --service >nul && set',
        env=dict(os.environ, REMA_ENV_BAT=str(CODE / "scripts/env.bat")),
        cwd=ROOT, stdin=subprocess.DEVNULL, capture_output=True, timeout=30)
    if result.returncode:
        raise RuntimeError("Не удалось прочитать конфигурацию службы")
    for line in result.stdout.decode("utf-16le").splitlines():
        key, sep, value = line.partition("=")
        if key in ("REMA_ENV_BAT", "REMA_SERVICE_ROOT"):
            continue
        if sep and (key.startswith("REMA_") or key in ("PGCLIENTENCODING", "PLAYWRIGHT_BROWSERS_PATH")):
            os.environ[key] = value
    if not os.getenv("REMA_DB_NAME"):
        raise RuntimeError("Не задана БД для службы")


def resume_after_update(*, wait=True):
    """Проверка под учётной записью службы при обновлении между двумя сборами."""
    from rema_parser.records import TOMSK_TIMEZONE, SourceError
    from rema_parser.runner import service_interval

    source = "avito" if (ROOT / "config/avito-resume-at.txt").is_file() else "cian"
    marker = ROOT / f"config/{source}-resume-at.txt"
    if not marker.is_file():
        return
    try:
        scheduled = datetime.strptime(marker.read_text(encoding="utf-8-sig").strip(), "%Y-%m-%d %H:%M:%S")
        resume_at = scheduled.replace(tzinfo=TOMSK_TIMEZONE).timestamp()
    except (OSError, ValueError, OverflowError):
        print("[Служба] Не удалось прочитать время возобновления сбора.", flush=True)
        return
    if not 0 < resume_at - time.time() <= service_interval() * 60:
        return
    try:
        if source == "avito":
            from rema_parser.avito_service_login import check_service_access
            from rema_parser.avito import AvitoRateLimited
            from rema_parser.runner import reserve_sources
            with reserve_sources(ROOT / (os.getenv("REMA_LOG_DIR") or "logs"), ["avito"]):
                try:
                    check_service_access()
                except AvitoRateLimited as error:
                    print(f"[avito] {error}", flush=True)
        else:
            from rema_parser.cian_public import open_browser
            with open_browser(login=True, headless=True, service=True):
                print("[cian] Вход подтверждён в рабочем профиле службы. Объявления не собирались.", flush=True)
    except Exception as error:
        # Не записываем в журнал содержимое исключений браузера.
        reason = getattr(error, "state", None) if isinstance(error, SourceError) else None
        print(f"[{source}] Проверка службы не пройдена ({reason or type(error).__name__}).", flush=True)
    print(f"[Служба] Следующий сбор в {scheduled:%Y-%m-%d %H:%M:%S} (Томск).", flush=True)
    if wait:
        time.sleep(max(0, resume_at - time.time()))
    return scheduled.replace(tzinfo=TOMSK_TIMEZONE)


def start_worker(job):
    """Запускаем тот же вход WinSW с теми же флагами, без второго планировщика."""
    entry = ROOT / "service_host.py" if ROOT != CODE else CODE / "scripts/windows_service.py"
    command = [sys.executable, "-I", "-B", "-X", "utf8", "-u", str(entry),
               "--worker", *sys.argv[1:]]
    return subprocess.run(command, cwd=ROOT, input=json.dumps(job).encode("utf-8")).returncode


def worker():
    from rema_parser.cli import parse_args, _run_once
    from scripts.service_control import collection_options

    job = json.load(sys.stdin.buffer)
    args = parse_args(["--service", *(arg for arg in sys.argv[2:] if arg != "--check")])
    if job is None:
        from scripts.check_full import main as check
        print(f"[Служба] Исходники: {CODE}. Рабочая папка: {ROOT}.", flush=True)
        return check()
    options = collection_options(args, job["request"], Path(job["log"]))
    print(f"[Служба] Сбор PID {os.getpid()}, код из {CODE}.", flush=True)
    return _run_once(options)


def main():
    if ROOT == CODE:
        sys.path.insert(0, str(CODE))
    if sys.argv[1:2] == ["--worker"]:
        return worker()
    load_config()
    if ROOT == CODE:
        from scripts.check_full import main as check
        status = check()
    else:
        status = start_worker(None)
    if "--check" in sys.argv[1:]:
        return status
    if status:
        print("[Служба] Проверьте диагностику выше. Доступные источники продолжат работу.", flush=True)
    from rema_parser.runner import run_service, service_interval, windows_service_session
    if windows_service_session():
        from scripts.service_control import ServiceControl

        control = ServiceControl(ROOT, resume_after_update(wait=False))
        return run_service(start_worker, service_interval(), control)
    from rema_parser.cli import main as collect
    sys.argv.insert(1, "--service")
    resume_after_update()
    return collect()


if __name__ == "__main__":
    sys.exit(main())
