"""Явная локальная консолидация идентичных WEBP. По умолчанию только оценка."""
import argparse
import os
from pathlib import Path
import stat
from uuid import uuid4

from .archive_audit import _plain, digest_file, inventory
from .media_store import SOURCES, listing_folder
from .runner import CollectionBusy, reserve_sources
from .settings import PROJECT_ROOT


FILES = frozenset(f"photo-{i:02}.webp" for i in range(1,11))


def _photo(root, rel):
    parts = rel.split("/")
    if len(parts)!=4 or parts[0] not in SOURCES or parts[-1] not in FILES:
        return None
    try:
        path = listing_folder(root,parts[0],parts[2])/parts[3]
    except ValueError:
        return None
    if path.relative_to(root).as_posix()!=rel or path.resolve()!=path:
        return None
    return path


def _access(path, meta):
    if os.name!="nt":
        return meta.st_uid,meta.st_gid,stat.S_IMODE(meta.st_mode)
    # Жёсткая ссылка разделяет права доступа с оригиналом. Сравним владельца,
    # группу и DACL. При невозможности прочитать их оставляем оба экземпляра.
    import ctypes
    from ctypes import wintypes
    get_info = ctypes.WinDLL("advapi32",use_last_error=True).GetFileSecurityW
    get_info.argtypes = [wintypes.LPCWSTR,wintypes.DWORD,ctypes.c_void_p,
                         wintypes.DWORD,ctypes.POINTER(wintypes.DWORD)]
    get_info.restype = wintypes.BOOL
    size = wintypes.DWORD()
    get_info(str(path),7,None,0,ctypes.byref(size))
    if not 0<size.value<=1_048_576:
        raise OSError("Дескриптор доступа недоступен")
    buffer = ctypes.create_string_buffer(size.value)
    if not get_info(str(path),7,buffer,size.value,ctypes.byref(size)):
        raise ctypes.WinError(ctypes.get_last_error())
    return buffer.raw


def _stamp(path):
    meta = path.lstat()
    if not _plain(meta) or not stat.S_ISREG(meta.st_mode) or not meta.st_ino or not meta.st_size:
        raise ValueError("Недопустимый файл")
    return meta.st_dev, meta.st_ino, meta.st_size, meta.st_mtime_ns, _access(path,meta)


def _identical(one, two):
    with one.open("rb") as left,two.open("rb") as right:
        for chunk in iter(lambda:left.read(256*1024),b""):
            if chunk!=right.read(len(chunk)):
                return False
        return not right.read(1)


def _link(one,two,digest,apply):
    first,second = _stamp(one),_stamp(two)
    if (first[0]!=second[0] or first[1]==second[1] or first[2]!=second[2]
            or first[4]!=second[4] or two.lstat().st_nlink!=1):
        return 0
    if digest_file(one)!=digest or not _identical(one,two):
        return 0
    if apply:
        staging = two.with_name(".link-"+uuid4().hex)
        staging.hardlink_to(one)
        try:
            if (_stamp(one)!=first or _stamp(two)!=second or two.lstat().st_nlink!=1
                    or not staging.samefile(one)):
                return 0
            staging.replace(two)
        finally:
            staging.unlink(missing_ok=True)
    return second[2]


def compact(root,audit,*,apply=False,limit=500):
    root = Path(root).absolute()
    if (root.resolve()!=root or Path(audit["root"]).absolute()!=root or
            (apply and root.as_posix().startswith("//")) or limit<1):
        raise ValueError("Проверьте локальный путь к архиву и лимит")
    seen = {}
    count = errors = size = 0
    for rel,item in audit["index"].items():
        if not isinstance(item,list) or len(item)!=4 or not isinstance(item[2],str):
            continue
        try:
            path = _photo(root,rel)
            if path is None:
                continue
            original = seen.setdefault(item[2],path)
            if original==path:
                continue
            saved = _link(original,path,item[2],apply)
            if saved:
                count += 1
                size += saved
                if count>=limit:
                    break
        except (OSError,ValueError):
            errors += 1
    return dict(count=count,bytes=size,errors=errors,applied=apply)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply",action="store_true",help="заменить подтверждённые копии жёсткими ссылками")
    parser.add_argument("--limit",type=int,default=500)
    parser.add_argument("--media-dir",default="media",type=Path)
    args = parser.parse_args()
    if args.limit<1:
        parser.error("Лимит должен быть положительным")
    root = PROJECT_ROOT/args.media_dir
    logs = PROJECT_ROOT/(os.getenv("REMA_LOG_DIR") or "logs")
    if not root.is_dir() or root.resolve()!=root or root.as_posix().startswith("//"):
        parser.error("Нужен локальный каталог архива без перенаправления")
    try:
        with reserve_sources(logs,SOURCES):
            audit_path = logs/"market"/"media-audit.json"
            audit = inventory(root,audit_path,limit=0)
            result = compact(root,audit,apply=args.apply,limit=args.limit)
            if result["applied"] and result["count"]:
                inventory(root,audit_path,limit=0)
    except (OSError,CollectionBusy,ValueError) as error:
        parser.error(f"Архив занят или недоступен ({type(error).__name__})")
    title = "Заменено" if args.apply else "Подходят для замены"
    print(f"{title} {result['count']}, байт {result['bytes']}, пропущено из-за ошибок {result['errors']}.")
    return int(bool(result["errors"]))


if __name__=="__main__":
    raise SystemExit(main())
