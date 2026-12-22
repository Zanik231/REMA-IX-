"""Ограничения фоновых задач на один цикл. Лимиты площадок не повышаются."""
from dataclasses import dataclass
import os
from pathlib import Path
import time

from .collection_progress import write_json_atomic


def free_memory_mib():
    if os.name == "nt":
        import ctypes
        class Memory(ctypes.Structure):
            _fields_ = [("length",ctypes.c_ulong),("load",ctypes.c_ulong),
                        ("total",ctypes.c_ulonglong),("free",ctypes.c_ulonglong),
                        ("remaining",ctypes.c_ulonglong*5)]
        state = Memory()
        state.length = ctypes.sizeof(state)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(state)):
            return state.free//(1024**2)
    else:
        try:
            available = os.sysconf("SC_AVPHYS_PAGES")*os.sysconf("SC_PAGE_SIZE")
            if available>0:
                return available//(1024**2)
        except (AttributeError,ValueError,OSError):
            pass
    return None


@dataclass(frozen=True)
class Budget:
    threads: int
    browsers: int
    defer_ai: bool
    background: int
    foreground: int


def choose(threads,browsers,cpus,mib):
    # Не увеличиваем ни один из заданных пользователем пределов.
    if cpus<=2 or (mib is not None and mib<2048):
        return Budget(1,1,True,0,180)
    if cpus<=4 or mib is None or mib<4096:
        return Budget(min(threads,2),min(browsers,2),False,600,480)
    return Budget(min(threads,max(2,cpus-2)),min(browsers,max(2,cpus//3)),
                  False,3600 if mib>=8192 else 1800,1200)


def allocate(args,directory):
    cpus = getattr(os,"process_cpu_count",os.cpu_count)() or 1
    mib = free_memory_mib()
    if not hasattr(args,"configured_workers"):
        args.configured_workers = (args.threads,args.media_workers)
    budget = choose(*args.configured_workers,cpus,mib)
    args.threads,args.media_workers = budget.threads,budget.browsers
    phase = "после обхода" if budget.defer_ai else "параллельно"
    print(f"[Ресурсы] Потоков карточек {budget.threads}, пересъёмки {budget.browsers}, "
          f"лимит фонового аудита {budget.background}, режим Qwen {phase}.")
    try:
        write_json_atomic(Path(directory)/"resource-plan.json",
                          dict(updated=int(time.time()),cpus=cpus,free_mib=mib,**vars(budget)))
    except OSError:
        pass
    return budget
