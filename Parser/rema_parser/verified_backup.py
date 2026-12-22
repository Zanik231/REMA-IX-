"""Суточная копия и проверка восстановления в отдельном одноразовом кластере."""
from datetime import datetime
from hashlib import sha256
import json
import os
from pathlib import Path
import secrets
import shutil
import socket
import subprocess
from tempfile import TemporaryDirectory

from .collection_progress import write_json_atomic
from .records import TOMSK_TIMEZONE


def pg_bin():
    configured = os.getenv("REMA_PG_BIN")
    if configured:
        folder = Path(configured)
    else:
        binary = shutil.which("pg_dump")
        if binary:
            folder = Path(binary).parent
        else:
            base = Path(os.getenv("ProgramFiles", "C:/Program Files")) / "PostgreSQL"
            folder = max((p.parent for p in base.glob("*/bin/pg_dump.exe")),
                         key=lambda p: int(p.parent.name) if p.parent.name.isdigit() else 0, default=None)
    if not folder or not folder.is_absolute():
        raise FileNotFoundError("Укажите REMA_PG_BIN")
    return folder


def _run(folder, utility, *args, cwd, env, timeout=600):
    exe = folder / (utility + (".exe" if os.name == "nt" else ""))
    # Без вывода параметров соединения, паролей и текста дампа в общие журналы.
    result = subprocess.run([str(exe), *map(str, args)], cwd=cwd, env=env, stdin=subprocess.DEVNULL,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=timeout)
    if result.returncode:
        raise RuntimeError(f"{utility} ({result.returncode})")


def _local_env():
    return {k:v for k,v in os.environ.items() if not k.upper().startswith(("PG", "REMA_", "DB_"))}


def verify(dump, folder, work):
    """pg_restore получает только порт локального экземпляра после проверки каталога."""
    import psycopg2
    data = (work / "data").resolve()
    password = secrets.token_urlsafe(32)
    user = "rema_restore_test"
    pwfile = work / "secret"
    pwfile.write_text(password + "\n", encoding="utf-8")
    env = _local_env()
    args = dict(cwd=work, env=env)
    _run(folder, "initdb", "-D", data, "--no-locale", "--encoding=UTF8", "-A", "scram-sha-256",
         "-U", user, "--pwfile", pwfile, **args)
    pwfile.unlink()
    with socket.socket() as sock:
        sock.bind(("127.0.0.1",0))
        port = sock.getsockname()[1]
    ctl = ["-D",data,"-t","45","-w"]
    try:
        _run(folder, "pg_ctl", *ctl, "-l", work/"pg.log", "-o", f"-h 127.0.0.1 -p {port} -F", "start", **args)
        from contextlib import closing
        with closing(psycopg2.connect(host="127.0.0.1", port=port, dbname="postgres", user=user,
                                      password=password, connect_timeout=5)) as db, db.cursor() as cur:
            db.autocommit = True
            cur.execute("SHOW data_directory")
            if Path(cur.fetchone()[0]).resolve() != data:
                raise RuntimeError("Неверный каталог проверки")
            _run(folder, "pg_restore", "--host=127.0.0.1", "-p", port, "-U", user, "-d", "postgres",
                 "--no-password", "--no-owner", "--no-privileges", "--exit-on-error", dump,
                 cwd=work, env=dict(env, PGPASSWORD=password))
            cur.execute("""SELECT (SELECT count(*) FROM market_supply),
                                  (SELECT count(*) FROM price_history),
                                  EXISTS (SELECT 1 FROM price_history h LEFT JOIN market_supply s USING(id_supply)
                                          WHERE s.id_supply IS NULL)""")
            listings, prices, orphan = cur.fetchone()
            if orphan:
                raise RuntimeError("Нарушена связь истории цен")
            return dict(listings=listings, prices=prices)
    finally:
        if (data/"postmaster.pid").is_file():
            _run(folder, "pg_ctl", *ctl, "stop", "-m", "fast", **args)


def _database_size(config):
    from contextlib import closing
    import psycopg2
    with closing(psycopg2.connect(**config)) as db, db.cursor() as cur:
        db.set_session(readonly=True)
        cur.execute("SELECT pg_database_size(current_database())")
        return cur.fetchone()[0]


def candidates(root):
    """Поиск и проверка используют один порядок. Явный путь не подменяем."""
    override = os.getenv("REMA_BACKUP_DIR","").strip()
    if override:
        path = Path(override)
        if not path.is_absolute() or path.as_posix().startswith("//"):
            raise ValueError("Для копий требуется абсолютный локальный путь")
        return [path]
    root = Path(root)
    paths = [root/"backup"/"daily", root/"config"/"daily-backups"]
    # Закрытый профиль конкретной службы. У разных установок разные подпапки.
    # Не используем общие каталоги журналов, media и TEMP для хранения дампа.
    profile = Path(os.getenv("LOCALAPPDATA") or "")
    if profile.is_absolute() and not profile.as_posix().startswith("//") and not root.as_posix().startswith("//"):
        key = sha256(os.path.normcase(str(root)).encode()).hexdigest()[:16]
        paths.append(profile/("REMA-backups-"+key))
    # У установленной службы резервное место рядом с её закрытым состоянием.
    # Не путать с REMA_LOG_DIR, который может указывать в общую папку.
    service = os.getenv("REMA_SERVICE_ROOT")
    if (service and Path(service)==root and not root.as_posix().startswith("//")
            and root/"logs" != root/(os.getenv("REMA_LOG_DIR") or "logs")
            and (root/"logs/desktop").is_dir()):
        paths.append(root/"logs/desktop/daily-backups")
    return paths


def _probe_directory(directory):
    if directory.as_posix().startswith("//") or directory.resolve() != directory:
        raise ValueError("Для копий требуется локальный каталог без перенаправления")
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    # mkdir(exist_ok=True) успешно даже в доступном только для чтения каталоге.
    # Проверим и перенос дампа из подкаталога, и атомарную запись маркера.
    with TemporaryDirectory(dir=directory, prefix="probe-") as temp:
        first = Path(temp)/"probe"
        second = directory/(Path(temp).name+".tmp")
        first.write_bytes(b"test")
        first.rename(second)
        try:
            if second.read_bytes() != b"test":
                raise OSError("Не удалось прочитать пробную запись")
        finally:
            second.unlink()


def service_directory(root):
    """Подтвердить доступ до запуска pg_dump, не меняя права установки."""
    root = Path(root).resolve()
    paths = candidates(root)
    for i, directory in enumerate(paths):
        try:
            if i == 1 and not (root/"config").is_dir():
                continue
            _probe_directory(directory)
        except PermissionError:
            if len(paths) == 1:
                raise
            continue
        if i:
            place = ("локальный профиль службы" if not directory.is_relative_to(root) else
                     directory.relative_to(root).as_posix())
            print(f"[Копия] Основной каталог недоступен. Используется {place}.")
        return directory
    raise PermissionError(13, "Нет доступа к локальным каталогам копий")


def daily(config, directory, *, now=None):
    """Не заменять имеющиеся копии. Повторять проверку без создания второго дампа."""
    day = (now or datetime.now(TOMSK_TIMEZONE)).strftime("%Y-%m-%d")
    directory = Path(directory).resolve()
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    name = directory / ("rema_" + day + ".dump")
    marker = name.with_suffix(".verified.json")
    if any(p.resolve()!=p or p.is_symlink() for p in (name, marker)):
        raise ValueError("Копия или маркер ссылаются на другой файл")
    if name.is_file() and marker.is_file():
        try:
            state = json.loads(marker.read_text(encoding="utf-8"))
            if (state["day"]==day and state["size"] == name.stat().st_size > 0
                    and state["mtime"] == name.stat().st_mtime_ns
                    and type(state["listings"]) is int and type(state["prices"]) is int):
                return state
        except (ValueError, KeyError, TypeError):
            pass
    folder = pg_bin()
    # Запас для одноразового сервера и файлов БД, включая индексы.
    if shutil.disk_usage(directory).free < 2 * 1024**3 + 3 * _database_size(config):
        raise OSError("Недостаточно места для проверки")
    with TemporaryDirectory(dir=directory, prefix="verify-") as temp:
        work = Path(temp)
        if not name.exists():
            target = work/"new.dump"
            _run(folder, "pg_dump", "--host", config["host"], "--port", config["port"],
                 "--username", config["user"], "--dbname", config["database"], "--no-password",
                 "--format=custom", "--file", target, cwd=work,
                 env=dict(_local_env(), PGPASSWORD=config["password"], PGCONNECT_TIMEOUT="10"))
            if not target.stat().st_size:
                raise RuntimeError("Пустая копия")
            # Не заменять другую копию при одновременном запуске даже на POSIX.
            if os.name == "nt":
                target.rename(name)
            else:
                name.hardlink_to(target)
        state = verify(name, folder, work)
    state.update(day=day, size=name.stat().st_size, mtime=name.stat().st_mtime_ns)
    write_json_atomic(marker, state)
    return state
