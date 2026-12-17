"""Загрузчик WinSW. Устанавливается рядом с REMAParser.exe, без исходников парсера."""
from contextlib import ExitStack
import ctypes
import importlib.util
import json
import os
from pathlib import Path
import stat
import sys
from types import ModuleType

HOME = Path(__file__).resolve().parent
BINDING = HOME / "code.json"
FOLDERS = ("scripts", "rema_parser", "sql")


def lock_directory(path, stack):
    """Запретить подмену каталога через переименование до выхода процесса."""
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    create = kernel.CreateFileW
    create.restype = ctypes.c_void_p
    create.argtypes = (ctypes.c_wchar_p, ctypes.c_ulong, ctypes.c_ulong, ctypes.c_void_p,
                       ctypes.c_ulong, ctypes.c_ulong, ctypes.c_void_p)
    # FILE_SHARE_READ | FILE_SHARE_WRITE, OPEN_EXISTING, BACKUP_SEMANTICS | OPEN_REPARSE_POINT
    handle = create(str(path), 0, 3, None, 3, 0x02200000, None)
    if handle == ctypes.c_void_p(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    stack.callback(kernel.CloseHandle, ctypes.c_void_p(handle))
    info = path.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        raise RuntimeError(f"Недопустимый каталог кода: {path}")
    return [info.st_dev, info.st_ino]


def directories(code, stack):
    if not code.is_absolute() or code.drive.startswith("\\") or ".." in code.parts:
        raise ValueError("Укажите абсолютный локальный путь к исходникам")
    for parent in reversed(code.parents):
        if parent != Path(code.anchor):
            lock_directory(parent, stack)
    lock_directory(code, stack)
    return {name: lock_directory(code / name, stack) for name in FOLDERS}


def launch(code):
    # В sys.path не попадают общая папка, её config и посторонние модули.
    # -B запрещает запись pyc, но не чтение старого кэша из SharedFiles.
    sys.pycache_prefix = str(HOME / "unused-pycache")
    os.environ["REMA_SERVICE_ROOT"] = str(HOME)
    scripts = ModuleType("scripts")
    scripts.__path__ = [str(code / "scripts")]
    sys.modules["scripts"] = scripts
    spec = importlib.util.spec_from_file_location("rema_parser", code / "rema_parser/__init__.py")
    package = importlib.util.module_from_spec(spec)
    sys.modules["rema_parser"] = package
    spec.loader.exec_module(package)
    if sys.argv[1:2] == ["--avito-login"]:
        from rema_parser.avito_service_login import main
    elif sys.argv[1:2] == ["--cian-login"]:
        del sys.argv[1]
        from rema_parser.cian_service_login import main
    else:
        from scripts.windows_service import main
    return main()


def run():
    if not sys.flags.isolated or not sys.dont_write_bytecode:
        raise RuntimeError("Запускайте загрузчик с параметрами -I -B")
    with ExitStack() as stack:
        if len(sys.argv) == 3 and sys.argv[1] == "--bind":
            code = Path(sys.argv[2])
            binding = {"path": str(code), "ids": directories(code, stack)}
            with BINDING.open("x", encoding="utf-8") as file:
                json.dump(binding, file)
            return 0
        binding = json.loads(BINDING.read_text(encoding="utf-8"))
        code = Path(binding["path"])
        if directories(code, stack) != binding["ids"]:
            raise RuntimeError("Изменились каталоги исходников REMA. Проверьте права и привязку.")
        return launch(code)


if __name__ == "__main__":
    sys.exit(run())
