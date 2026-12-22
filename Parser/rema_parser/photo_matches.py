"""Кандидаты в дубли по двум разным фотографиям. Оригиналы и группы не изменяются."""
from base64 import b64decode, b64encode
from collections import Counter, defaultdict
from itertools import combinations
import json
from pathlib import Path
import stat
from struct import iter_unpack, pack

from .archive_audit import SITES
from .collection_progress import write_json_atomic
from .media_store import listing_folder

VERSION = 1
# Каждая граница окна в долях кадра. Поддерживаем и несимметричное кадрирование.
EDGES = ((0,0), (.05,.05), (.1,.1), (.15,.15), (.2,.2),
         (0,.1), (.1,0), (0,.2), (.2,0), (.1,.2), (.2,.1))
BOXES = [(64*l, 64*t, 64*(1-r), 64*(1-b)) for l,r in EDGES for t,b in EDGES]
MAX_DISTANCE = 18  # из 128 бит двух направлений градиента
MAX_OCCURRENCES = 10
MAX_BUCKET = 48


def _gradient(pixels):
    if max(pixels)-min(pixels) < 32:
        return None
    h = v = 0
    for y in range(0,72,9):
        for i in range(y,y+8):
            h = h*2 + (pixels[i] > pixels[i+1]+2)
            v = v*2 + (pixels[i] > pixels[i+9]+2)
    if not (9 <= h.bit_count() <= 55 and 9 <= v.bit_count() <= 55):
        return None
    return h, v


def _signatures(path, stamp):
    """Уменьшаем один раз. В кэше храним биты перепадов яркости, без пикселей и путей."""
    from PIL import Image, ImageOps

    meta = path.lstat()
    if (not stat.S_ISREG(meta.st_mode) or getattr(meta, "st_file_attributes", 0) & 1024
            or [meta.st_size, meta.st_mtime_ns] != stamp or not 0 < meta.st_size <= 20*1024**2
            or path.resolve() != path):
        return None
    try:
        with Image.open(path) as raw:
            if raw.format != "WEBP" or raw.width * raw.height > 25_000_000 or min(raw.size)<80:
                return b""
            frame = ImageOps.exif_transpose(raw).convert("L").resize((64,64), Image.Resampling.BILINEAR)
    except Image.DecompressionBombError:
        return b""
    meta = path.lstat()
    if [meta.st_size, meta.st_mtime_ns] != stamp:
        return None
    packed = bytearray()
    for box in BOXES:
        bits = _gradient(frame.resize((9,9), Image.Resampling.BILINEAR, box=box).tobytes())
        if bits is not None:
            packed.extend(pack("<QQ",*bits))
        elif not packed:  # Однотонный исходный кадр не сравниваем даже фрагментами.
            return b""
    return bytes(packed)


def _cached(path):
    try:
        cache = json.loads(path.read_text(encoding="utf-8"))
        if cache.get("version") == VERSION and isinstance(cache.get("entries"),dict):
            return cache["entries"]
    except (OSError,ValueError,TypeError,AttributeError,RecursionError):
        pass
    return {}


def _decode(value):
    if isinstance(value,str) and len(value)<=len(BOXES)*24:
        try:
            blob = b64decode(value,validate=True)
            if len(blob)%16 == 0 and len(blob)<=16*len(BOXES):
                return blob
        except ValueError:
            pass
    return None


def prefetch(root, audit, directory, limit, stop):
    """Фоновый этап читает только проверенные фото из локального архива."""
    from .archive_audit import digest_file
    root = Path(root).resolve()
    directory = Path(directory)
    cache = _cached(directory/"photo-signatures.json")
    path = directory/"photo-prefetch.json"
    previous = _cached(path)
    entries = {}
    todo = {}
    # На первом запуске нет очереди. Начинаем с самых новых файлов архива.
    priority = {name:i for i,name in enumerate(audit.get("signature_queue", ())) if isinstance(name,str)}
    names = {f"photo-{i:02}.webp" for i in range(1,11)}
    for rel,info in audit.get("index",{}).items():
        if not isinstance(info,list) or len(info)!=4 or not isinstance(info[2],str):
            continue
        parts = rel.split("/")
        if len(parts)!=4 or parts[3] not in names:
            continue
        try:
            if listing_folder(root,parts[0],parts[2])/parts[3] != root/rel:
                continue
        except ValueError:
            continue
        if "signature_queue" in audit and rel not in priority:
            continue
        digest = info[2]
        if _decode(cache.get(digest)) is not None:
            continue
        if _decode(previous.get(digest)) is not None:
            entries[digest] = previous[digest]
            continue
        if type(info[1]) is int:
            item = (priority.get(rel,0),-info[1],rel,info)
            todo[digest] = min(todo.get(digest,item),item)
    processed = errors = 0
    for _,_,rel,info in sorted(todo.values()):
        if stop.is_set() or processed+errors>=limit:
            break
        try:
            file = root/rel
            meta = file.lstat()
            if (not stat.S_ISREG(meta.st_mode) or getattr(meta, "st_file_attributes", 0) & 1024
                    or file.resolve()!=file or not 0<meta.st_size<=20*1024**2
                    or info[:2]!=[meta.st_size,meta.st_mtime_ns] or digest_file(file)!=info[2]):
                errors += 1
                continue
            blob = _signatures(file,info[:2])
            if blob is None:
                errors += 1
                continue
            entries[info[2]] = b64encode(blob).decode("ascii")
            processed += 1
        except (OSError,ValueError,RuntimeError,SyntaxError,EOFError,OverflowError):
            errors += 1
    if entries!=previous:
        write_json_atomic(path,dict(version=VERSION,entries=entries))
    print(f"[Фото] Фоновых отпечатков {processed}, ошибок {errors}.")
    return processed


def _photos(rows, audit, directory, limit):
    root = Path(audit["root"]).resolve()
    cache_path = directory/"photo-signatures.json"
    previous = _cached(cache_path)
    batch = _cached(directory/"photo-prefetch.json")
    waiting = {}
    entries, blobs, photos = {}, {}, {}
    inspected = pending = errors = 0
    for row in sorted(rows,key=lambda r:"new" not in r.get("tags",())):
        site = SITES.get(row.get("site"))
        if not site or not row.get("active"):
            continue
        try:
            folder = listing_folder(root, site, row.get("ext"))
        except ValueError:
            continue
        for number in range(1,11):
            path = folder / f"photo-{number:02}.webp"
            info = audit["index"].get(path.relative_to(root).as_posix())
            if not isinstance(info,list) or len(info)!=4 or not isinstance(info[2],str):
                continue
            digest = info[2]
            if digest not in blobs:
                value = previous.get(digest)
                blob = _decode(value)
                if blob is None and digest in batch:
                    value = batch[digest]
                    blob = _decode(value)
                if blob is None:
                    if limit and inspected >= limit:
                        waiting.setdefault(digest,path.relative_to(root).as_posix())
                        pending += 1
                        continue
                    inspected += 1
                    try:
                        blob = _signatures(path,info[:2])
                    except (OSError,ValueError,RuntimeError,SyntaxError,EOFError,OverflowError):
                        blob = None
                    if blob is None:
                        errors += 1
                        continue
                    value = b64encode(blob).decode("ascii")
                entries[digest] = value
                blobs[digest] = blob
            if blobs[digest]:
                photos[row["id"], number] = blobs[digest]
    if entries != previous:
        try:
            write_json_atomic(cache_path,dict(version=VERSION,entries=entries))
        except OSError:
            errors += 1
    try:
        write_json_atomic(directory/"photo-queue.json",dict(version=VERSION,paths=list(waiting.values())))
    except OSError:
        errors += 1
    return photos,dict(inspected=inspected, pending=pending, errors=errors)


def _bits(blob):
    for h,v in iter_unpack("<QQ",blob):
        yield (h << 64) | v


def _index_keys(bits):
    # При сравнении разных масок достаточно одного совпавшего фрагмента
    # для выдвижения кандидата. Затем проверяются сразу все 128 бит.
    for i in range(8):
        chunk = bits & 65535
        if 2 <= chunk.bit_count() <= 14:
            yield (i<<16) | chunk
        bits >>= 16


def _compatible(a,b):
    if a.get("grp") and a["grp"]==b.get("grp"):
        return False
    if a.get("town") and b.get("town") and a["town"] != b["town"]:
        return False
    if a.get("area") and b.get("area") and max(a["area"],b["area"]) > 1.25*min(a["area"],b["area"]):
        return False
    return True


def _different(a,b):
    first, second = next(_bits(a)), next(_bits(b))
    return (all((bits^second).bit_count()>24 for bits in _bits(a))
            and all((bits^first).bit_count()>24 for bits in _bits(b)))


def _pairs(group, rows):
    """Ограниченный инвертированный индекс полных кадров вместо полного перебора галерей."""
    counts = Counter(next(_bits(blob)) for blob in group.values())
    index = defaultdict(list)
    for (identifier,num),blob in group.items():
        full = next(_bits(blob))
        if counts[full] > MAX_OCCURRENCES:
            continue
        for key in _index_keys(full):
            if len(index[key])<=MAX_BUCKET:
                index[key].append((full,identifier,num))
    matches = defaultdict(dict)
    for (identifier,num),blob in group.items():
        if counts[next(_bits(blob))] > MAX_OCCURRENCES:
            continue
        for bits in _bits(blob):
            for key in _index_keys(bits):
                bucket = index.get(key)
                if not bucket or len(bucket)>MAX_BUCKET:
                    continue
                for target,other,second in bucket:
                    if identifier == other:
                        continue
                    distance = (bits^target).bit_count()
                    if distance>MAX_DISTANCE or not _compatible(rows[identifier],rows[other]):
                        continue
                    pair = (identifier,other) if identifier<other else (other,identifier)
                    nums = (num,second) if identifier<other else (second,num)
                    evidence = matches[pair]
                    evidence[nums] = min(distance,evidence.get(nums,MAX_DISTANCE))
    for (left,right), distances in matches.items():
        # Не допускаем две копии одного снимка ни с одной стороны.
        for (a,b), (c,d) in combinations(sorted(distances,key=distances.get),2):
            if (a!=c and b!=d and _different(group[left,a],group[left,c])
                    and _different(group[right,b],group[right,d])):
                yield left,right,[[a,b],[c,d]]
                break


def enrich(rows,audit,directory,*,limit=1200,segments=None):
    # Повторный расчёт на том же снимке не оставляет ссылок на исчезнувшие пары.
    for row in rows:
        previous = {match["id"] for match in row.pop("photo_matches",())}
        if previous:
            kept = [item for item in row.pop("similar",()) if item not in previous]
            if kept:
                row["similar"] = kept
    try:
        photos, stats = _photos(rows,audit,directory,limit)
    except (OSError,ValueError,RuntimeError) as error:
        print(f"[Фото] Проверка совпадений недоступна ({type(error).__name__}).")
        return dict(inspected=0,pending=0,errors=1,pairs=0)
    by_id = {row["id"]:row for row in rows}
    groups = defaultdict(dict)
    for key,blob in photos.items():
        row = by_id[key[0]]
        groups[row["op"],row["category"]][key] = blob
    from .analytics_cache import Results, fingerprint
    from hashlib import sha256
    cache = Results(directory,"photo-pairs",1)
    pairs = 0
    for key,group in groups.items():
        # Фильтр частых кадров и переполненные корзины зависят от всего сегмента.
        # При изменении любого входа пересчитываем сегмент целиком.
        revision = fingerprint(sorted((i,n,sha256(blob).hexdigest(),by_id[i].get("grp"),
                                       by_id[i].get("town"),by_id[i].get("area"))
                                      for (i,n),blob in group.items()))
        matches = cache.lookup(key,revision)
        if matches is None:
            matches = list(_pairs(dict(sorted(group.items())),by_id))
            cache.put(key,revision,matches)
        for left,right,evidence in matches:
            pairs += 1
            for src,dst,nums in ((left,right,evidence),(right,left,[[b,a] for a,b in evidence])):
                row = by_id[src]
                if dst not in row.setdefault("similar",[]):
                    row["similar"].append(dst)
                row.setdefault("photo_matches",[]).append(dict(id=dst,photos=nums))
    print(f"[Фото] Новых отпечатков {stats['inspected']}, ждут {stats['pending']}, "
          f"ошибок {stats['errors']}, пар по двум снимкам {pairs}.")
    summary = cache.commit()
    if segments is not None:
        segments.update(summary)
    return dict(stats,pairs=pairs)
