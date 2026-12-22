"""Удаление старых завершённых журналов и их отчётов только из каталога журналов."""
from datetime import datetime
from pathlib import Path
import stat
import time

from .records import TOMSK_TIMEZONE

KEEP_LAST = 5
STAMP = "%Y-%m-%d_%H-%M-%S_%f"
SOURCES = ("ru09", "avito", "cian")


def _report(suffix):
    source, _, rest = suffix.partition(".")
    if source not in SOURCES:
        return False
    if rest == "quality.json" or suffix == "cian.json":
        return True
    token, _, kind = rest.partition(".")
    return kind == "vat.jsonl" and len(token) == 8 and all(c in "0123456789abcdef" for c in token)


def _runs(directory):
    # Не обходим подкаталоги. В частности, desktop со служебными командами не читается.
    logs = {"collect": [], "server": [], "recovery": []}
    reports = {}
    for path in directory.iterdir():
        stem, _, suffix = path.name.partition(".")
        kind, _, stamp = stem.partition("_")
        if kind not in logs:
            continue
        if suffix == "log":
            try:
                date = datetime.strptime(stamp, STAMP).replace(tzinfo=TOMSK_TIMEZONE)
            except ValueError:
                continue
            if date.year >= 2000 and date.strftime(STAMP) == stamp:
                logs[kind].append((date, path))
        elif _report(suffix):
            reports.setdefault(stem, []).append(path)
    for runs in logs.values():
        for date, path in sorted(runs, reverse=True)[KEEP_LAST:]:
            # Удаляем журнал последним, чтобы после ошибки можно было повторить очистку.
            yield date, [*reports.get(path.stem, ()), path]


def _snapshot(path, cutoff):
    info = path.lstat()
    if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_mtime >= cutoff
            or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
        return None
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns


def _recognized(path, size):
    # Проверяем происхождение по содержимому. Читаем только начало и конец даже у крупных отчётов.
    with path.open("rb") as stream:
        header = stream.read(4096)
        if path.suffix == ".log":
            first = header.partition(b"\n")[0].rstrip(b"\r")
            if not (first.startswith("[REMA] Журнал: ".encode()) and first.endswith(path.name.encode())):
                return False
            stream.seek(max(0, size - 4096))
            return stream.read(4096).rstrip().rpartition(b"\n")[2].startswith("Результат: ".encode())
        if path.name.endswith(".quality.json"):
            source = path.name.split(".")[1]
            return f'"source": "{source}"'.encode() in header and b'"sections":' in header
        if path.name.endswith(".cian.json"):
            return b'"missing_meaning":' in header and b'"records":' in header
        return header.startswith(b'{"source":') and b'"has_nds":' in header and b'"check_status":' in header


def cleanup_logs(directory, days, *, dry_run=False):
    """Вернуть число удалённых файлов или кандидатов на удаление при предварительном просмотре."""
    if type(days) is not int or days < 0:
        raise ValueError("Срок хранения журналов должен быть целым числом дней от 0.")
    if days == 0:
        return 0
    directory = Path(directory).absolute()
    cutoff = int(time.time()) - days * 86400
    count = size = errors = 0
    try:
        if directory.resolve() != directory:
            print("[Журналы] Очистка пропущена. Путь к папке содержит ссылку.")
            return 0
        for date, paths in _runs(directory):
            if date.timestamp() >= cutoff:
                continue
            try:
                snapshots = {path: _snapshot(path, cutoff) for path in paths}
                if not all(snapshots.values()):
                    continue
                if not all(_recognized(path, info[2]) for path, info in snapshots.items()):
                    continue
                for path, info in snapshots.items():
                    if _snapshot(path, cutoff) != info:
                        break
                    if dry_run:
                        print(f"[Журналы] К удалению — {path.name}")
                    else:
                        path.unlink()
                    count += 1
                    size += info[2]
            except OSError as error:
                errors += 1
                print(f"[Журналы] Пропущен запуск {paths[-1].name} ({type(error).__name__}).")
    except (OSError, RuntimeError) as error:
        print(f"[Журналы] Папка недоступна ({type(error).__name__}).")
        errors += 1
    action = "Можно удалить" if dry_run else "Удалено"
    print(f"[Журналы] {action} файлов — {count}, объём — {size / 1048576:.2f} МиБ. Ошибок — {errors}.")
    return count
