"""Инвентаризация без изменения или удаления файлов архива."""
from collections import defaultdict, Counter
from hashlib import sha256
from pathlib import Path
import json
import os
import shutil
import stat

from .collection_progress import write_json_atomic
from .media_store import SOURCES

PICTURES = {".webp", ".png", ".jpg", ".jpeg", ".avif"}
SITES = {"Ру09": "ru09", "Циан": "cian", "Авито": "avito"}


def digest_file(path):
    digest = sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 256), b""):
            digest.update(chunk)
    return digest.hexdigest()


def image_info(path, digest=None):
    from PIL import Image, ImageOps
    with Image.open(path) as pic:
        if pic.width * pic.height > 50_000_000:
            raise ValueError("size")
        pic.verify()
    with Image.open(path) as pic:
        pic.load()
        small = ImageOps.exif_transpose(pic).convert("L").resize((9, 8), Image.Resampling.LANCZOS)
        pixels = list(small.tobytes())
        bits = sum(1 << (y*8+x) for y in range(8) for x in range(8)
                   if pixels[y*9+x] > pixels[y*9+x+1])
    # Однотонные заставки и пустые изображения ненадёжны для поиска объектов.
    useful = 9 <= bits.bit_count() <= 55 and max(pixels)-min(pixels) > 24
    return [digest or digest_file(path), bits if useful else None]


def _plain(info):
    return not (stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 1024)


def prefetch(root, path, limit, stop):
    """Обработать очередь прошлого цикла без полного обхода во время сбора."""
    root, path = Path(root), Path(path)
    if limit<=0 or not path.is_file():
        return 0
    try:
        data = json.loads(path.read_bytes())
        if (not isinstance(data,dict) or data.get("root")!=str(root)
                or not isinstance(data.get("waiting"),list)):
            return 0
        if not stop.is_set():
            try:
                from . import photo_matches
                queue = path.with_name("photo-queue.json")
                if queue.is_file():
                    tasks = json.loads(queue.read_bytes())
                    if tasks.get("version")==photo_matches.VERSION and isinstance(tasks.get("paths"),list):
                        data["signature_queue"] = tasks["paths"]
                photo_matches.prefetch(root,data,path.parent,limit,stop)
            except Exception as error:
                print(f"[Фото] Фоновый расчёт отложен ({type(error).__name__}).")
        prepared = {}
        decoded = {v[2]:v[3] for v in data.get("index",{}).values()
                   if isinstance(v,list) and len(v)==4 and isinstance(v[2],str)}
        canonical = root.resolve()
        errors = 0
        for rel in data["waiting"]:
            if stop.is_set() or len(prepared)+errors>=limit:
                break
            if not isinstance(rel,str) or not rel or ":" in rel or "\\" in rel:
                continue
            p = canonical/rel
            try:
                if (p.suffix.lower() not in PICTURES or not p.is_relative_to(canonical)
                        or ".." in p.parts or p.resolve()!=p):
                    continue
                before = p.lstat()
                if not stat.S_ISREG(before.st_mode) or not _plain(before):
                    continue
                stamp = [before.st_size,before.st_mtime_ns]
                digest = digest_file(p)
                if digest not in decoded:
                    decoded[digest] = image_info(p,digest)[1]
                after = p.lstat()
                if _plain(after) and [after.st_size,after.st_mtime_ns]==stamp:
                    prepared[rel] = stamp + [digest,decoded[digest]]
            except Exception:
                # Проблемный файл ещё раз проверит обычная инвентаризация.
                errors += 1
        write_json_atomic(path.with_name("media-prefetch.json"),
                          dict(root=str(root),index=prepared,errors=errors))
        print(f"[Архив] Проверено в фоне {len(prepared)}, ошибок {errors}.")
        return len(prepared)
    except (OSError,ValueError,TypeError,AttributeError,RecursionError):
        print("[Архив] Фоновая проверка недоступна, остаётся штатная инвентаризация.")
        return 0


def inventory(root, path, limit=1200):
    root, path = Path(root), Path(path)
    if not root.is_dir():
        return {}
    try:
        prior = json.loads(path.read_text(encoding="utf-8"))
        prior = prior["index"] if prior["root"] == str(root) and isinstance(prior["index"], dict) else {}
    except (ValueError, KeyError, TypeError, OSError):
        prior = {}
    try:
        batch = json.loads(path.with_name("media-prefetch.json").read_bytes())
        if batch.get("root")==str(root) and isinstance(batch.get("index"),dict):
            for rel,entry in batch["index"].items():
                prior.setdefault(rel,entry)
    except (OSError,ValueError,TypeError,AttributeError,RecursionError):
        pass
    seen, index, broken, duplicates, unreadable = {}, {}, [], [], []
    # При перемещении и копировании фото повторно не запускаем декодер.
    decoded = {v[2]: v[3] for v in prior.values() if isinstance(v,list) and len(v)==4
               and isinstance(v[2],str) and (v[3] is None or type(v[3]) is int)}
    shared = set()
    waiting = []
    total = inspected = pending = redundant = 0

    def inaccessible(error):
        unreadable.append(type(error).__name__)

    for folder, dirs, names in os.walk(root, onerror=inaccessible, followlinks=False):
        folder = Path(folder)
        for name in dirs[:]:
            try:
                if _plain((folder/name).lstat()):
                    continue
            except OSError as exc:
                inaccessible(exc)
            dirs.remove(name)
        for name in sorted(names):
            p = folder/name
            rel = p.relative_to(root).as_posix()
            try:
                info = p.lstat()
                if not stat.S_ISREG(info.st_mode) or not _plain(info):
                    continue
                identity = (info.st_dev, info.st_ino)
                linked = info.st_nlink > 1 and info.st_ino > 0
                already_counted = linked and identity in shared
                if linked:
                    shared.add(identity)
                if not already_counted:
                    total += info.st_size
                if p.suffix.lower() not in PICTURES:
                    continue
                stamp = [info.st_size, info.st_mtime_ns]
                entry = prior.get(rel)
                if (not isinstance(entry, list) or len(entry) != 4 or entry[:2] != stamp
                        or not (entry[2] is None or isinstance(entry[2],str))
                        or not (entry[3] is None or type(entry[3]) is int)):
                    if limit and inspected >= limit:
                        pending += 1
                        waiting.append(rel)
                        continue
                    inspected += 1
                    try:
                        digest = digest_file(p)
                        if digest not in decoded:
                            decoded[digest] = image_info(p, digest)[1]
                        after = p.lstat()
                        if not _plain(after) or [after.st_size,after.st_mtime_ns] != stamp:
                            pending += 1
                            waiting.append(rel)
                            continue
                        entry = stamp + [digest,decoded[digest]]
                    except (PermissionError,FileNotFoundError) as error:
                        inaccessible(error)
                        continue
                    except (ValueError, SyntaxError, OSError, EOFError, OverflowError):
                        entry = stamp + [None, None]
                    except Exception as error:
                        # В том числе отказ декодера из-за лимита пикселей Pillow.
                        inaccessible(error)
                        continue
                index[rel] = entry
                digest = entry[2]
                if not digest:
                    broken.append(rel)
                elif digest in seen:
                    if not already_counted:
                        duplicates.append([seen[digest], rel])
                        redundant += info.st_size
                else:
                    seen[digest] = rel
            except OSError as error:
                inaccessible(error)
    disk = shutil.disk_usage(root)
    result = dict(root=str(root), size=total, free=disk.free, capacity=disk.total,
                  broken=broken, duplicates=duplicates, duplicate_bytes=redundant,
                  errors=len(unreadable), pending=pending, inspected=inspected, index=index, waiting=waiting)
    write_json_atomic(path, result)
    return result


def enrich(rows, audit):
    """Два разных сходных фото дают кандидата в дубли. Исходные группы не меняются."""
    if not audit:
        return
    by_key = {(SITES.get(r["site"]), r["ext"]): r for r in rows}
    photos, common = defaultdict(dict), Counter()
    from itertools import chain
    names = {f"photo-{i:02}.webp" for i in range(1,11)} | {"screenshot.png"}
    for rel, item in chain(audit["index"].items(), ((k,None) for k in audit.get("waiting",()))):
        parts = rel.split("/")
        if len(parts) != 4 or parts[0] not in SOURCES or not parts[2].isascii() or not parts[2].isdigit():
            continue
        source, shard, ext, name = parts
        r = by_key.get((source,ext))
        if not r or shard != ext[-2:].zfill(2):
            continue
        if item and not item[2]:
            r["damaged"] = r.get("damaged", 0) + 1
            continue
        if name in names:
            r.setdefault("pictures", []).append(rel)
            if item and name.startswith("photo-") and item[3] is not None and r["active"]:
                photos[r["id"]][item[3]] = r
    for gallery in photos.values():
        common.update(gallery.keys())
    # Пять непересекающихся частей гарантируют общую часть при <=4 различных битах.
    buckets = defaultdict(list)
    for identifier, gallery in photos.items():
        matches = defaultdict(set)
        for bits, row in gallery.items():
            if common[bits] > 10:
                continue
            keys = [(i,(bits >> (13*i)) & 8191) for i in range(5)]
            for k in keys:
                for other, code in buckets[k]:
                    if (other != identifier and (code ^ bits).bit_count() <= 4
                            and photos[other][code]["op"] == row["op"]
                            and photos[other][code]["category"] == row["category"]):
                        matches[other].add((bits, code))
                if len(buckets[k]) < 200:
                    buckets[k].append((identifier, bits))
        for other, pairs in matches.items():
            if any((a^c).bit_count()>4 and (b^d).bit_count()>4
                   for a,b in pairs for c,d in pairs):
                left = next(iter(gallery.values()))
                right = next(iter(photos[other].values()))
                left.setdefault("similar", []).append(other)
                right.setdefault("similar", []).append(identifier)


def summary(audit):
    if not audit:
        return {}
    return {k: len(audit[k]) if k in ("duplicates", "broken") else audit[k] for k in
            ("size", "free", "capacity", "duplicates", "broken", "pending", "errors", "duplicate_bytes")}
