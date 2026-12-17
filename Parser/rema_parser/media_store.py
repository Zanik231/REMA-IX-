"""Единый формат архива медиа, без браузера и доступа к БД."""
import hashlib
import json
import os
from pathlib import Path
import shutil
from datetime import datetime, timezone
from tempfile import TemporaryDirectory, mkstemp

from .records import now_dt, publication_timestamp

SOURCES = ('ru09', 'cian', 'avito')
SCHEMA_VERSION = 2


def listing_folder(root, source, identifier):
    identifier = str(identifier)
    if source not in SOURCES or not (identifier.isascii() and identifier.isdecimal() and len(identifier) <= 100):
        raise ValueError('Некорректная площадка или ID медиа.')
    return Path(root) / source / identifier[-2:].zfill(2) / identifier


def read_manifest(folder):
    try:
        value = json.loads((folder / 'manifest.json').read_text(encoding='utf-8'))
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def write_manifest(folder, source, identifier, **updates):
    folder.mkdir(parents=True, exist_ok=True)
    data = read_manifest(folder)
    for key in ('url', 'captured_at', 'screenshot_format', 'current_snapshot', 'source_date'):
        data.setdefault(key, None)
    data.setdefault('photos', [])
    data.setdefault('photos_complete', bool(data['photos']))
    data.setdefault('screenshots', [])
    data.update(schema_version=SCHEMA_VERSION, source=source, external_id=str(identifier))
    data.update(updates)
    data['screenshot'] = 'screenshot.png' if (folder / 'screenshot.png').is_file() else None
    # A TemporaryDirectory is private on Windows. Moving a file out of it
    # retains that private DACL and prevents the website's SMB reader from
    # opening the manifest. Create the atomic replacement in the listing
    # folder itself so it inherits the same access as the published images.
    fd, name = mkstemp(prefix='.manifest-', suffix='.json', dir=folder)
    path = Path(name)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as stream:
            stream.write(json.dumps(data, ensure_ascii=False, indent=2, default=str) + '\n')
        if os.name != 'nt':
            path.chmod(0o644)
        path.replace(folder / 'manifest.json')
    finally:
        path.unlink(missing_ok=True)
    return data


def file_digest(path):
    digest = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(block)
    return digest.hexdigest()


def preserve_file(source, history, name=None, *, move=False):
    """Никогда не перезаписывать прежний файл с отличающимися байтами."""
    history.mkdir(parents=True, exist_ok=True)
    target = history / (name or source.name)
    if target.exists():
        if file_digest(source) != file_digest(target):
            target = history / (target.stem + '-' + file_digest(source)[:16] + target.suffix)
        elif move and source.resolve() != target.resolve():
            source.unlink()
            return target
    if source.resolve() != target.resolve():
        if move:
            source.replace(target)
        elif not target.exists():
            shutil.copy2(source, target)
    return target


def publish_file(source, target):
    # A private temporary directory gives its children a protected Windows
    # DACL; moving them out would prevent the web server from reading them.
    descriptor, temporary_name = mkstemp(prefix='.current-', suffix=target.suffix, dir=target.parent)
    os.close(descriptor)
    current = Path(temporary_name)
    try:
        shutil.copy2(source, current)
        current.replace(target)
    finally:
        current.unlink(missing_ok=True)


def publish_current(folder, snapshot):
    publish_file(snapshot, folder / 'screenshot.png')


def store_screenshot(folder, image, name, source, record, *, format_name, price_version=None, source_date=None,
                     authenticated=None):
    folder.mkdir(parents=True, exist_ok=True)
    history = folder / 'history'
    history.mkdir(exist_ok=True)
    data = read_manifest(folder)
    current = folder / 'screenshot.png'
    if current.is_file() and not data.get('current_snapshot'):
        preserve_file(current, history, 'legacy-screenshot.png')
    if name == 'screenshot.png':
        name = 'screenshot-capture-' + now_dt().strftime('%Y%m%d%H%M%S%f') + '.png'
    if (history / name).exists():
        path = Path(name)
        name = path.stem + '-capture-' + now_dt().strftime('%Y%m%d%H%M%S%f') + path.suffix
    snapshot = history / name
    # Copy into history so the new file inherits history's permissions rather
    # than retaining the private staging directory's Windows DACL.
    shutil.copy2(image, snapshot)
    image.unlink()
    publish_current(folder, snapshot)
    relative = snapshot.relative_to(folder).as_posix()
    entry = dict(file=relative, captured_at=now_dt().isoformat(), format=format_name,
                 price=record.get('price'), price_basis=record.get('price_basis'), rent_period=record.get('rent_period'),
                 operation_kind=record.get('operation_kind'), source_price_per_m2=record.get('source_price_per_m2'),
                 source_price_per_m2_rent_period=record.get('source_price_per_m2_rent_period'))
    if source_date is None and source == 'ru09':
        published = publication_timestamp(record.get('date_published'))
        if published:
            source_date = published.date().isoformat()
    if source_date:
        entry['source_date'] = source_date
    if authenticated is not None:
        entry['authenticated'] = authenticated
    if price_version is not None:
        entry.update(price_recorded_at=price_version[0].isoformat(), price_history_id=price_version[1])
    entries = data.get('screenshots') or []
    entries.append(entry)
    return write_manifest(folder, source, record['external_id'], url=record['url'],
                          captured_at=entry['captured_at'], screenshot_format=format_name,
                          current_snapshot=relative, screenshots=entries, source_date=source_date,
                          authenticated=authenticated)


def normalize_listing(root, source, identifier, *, loose=(), backup=None):
    """Перенести прежние варианты в history; старые байты и даты сохраняются."""
    root = Path(root).resolve()
    folder = listing_folder(root, source, identifier)
    folder.mkdir(parents=True, exist_ok=True)
    files = [*folder.iterdir(), *loose]
    for path in files:
        if path.is_symlink() or not path.resolve().is_relative_to(root):
            raise ValueError('Медиа за пределами корня архива не перемещаются.')
    data = read_manifest(folder)
    legacy = [p for p in files if p.is_file() and (p.suffix.lower() == '.png' or p.name.endswith('.print-date.txt'))]
    if data.get('schema_version') == SCHEMA_VERSION and not loose and all(p.name == 'screenshot.png' for p in legacy):
        return False
    if backup and (folder / 'manifest.json').is_file():
        target = Path(backup) / source / str(identifier) / 'manifest.json'
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(folder / 'manifest.json', target)
    history = folder / 'history'
    history.mkdir(exist_ok=True)
    for path in legacy:
        if not path.is_file():
            continue
        if path.name == 'screenshot.png' and path.parent == folder:
            preserve_file(path, history, 'legacy-screenshot.png')
        else:
            target = preserve_file(path, history, path.name, move=True)
            if path.suffix.lower() == '.png':
                sidecar = path.with_name(path.name + '.print-date.txt')
                if sidecar.is_file():
                    preserve_file(sidecar, history, target.name + '.print-date.txt', move=True)
    entries = []
    old_entries = {entry.get('file'): entry for entry in data.get('screenshots', []) if isinstance(entry, dict)}
    candidates = []
    for path in history.glob('*.png'):
        if not path.stat().st_size:
            continue
        relative = path.relative_to(folder).as_posix()
        entry = dict(old_entries.get(relative) or {})
        entry.update(file=relative)
        entry.setdefault('captured_at', datetime.fromtimestamp(path.stat().st_mtime, timezone.utc).isoformat())
        entry.setdefault('format', 'legacy')
        date_file = path.with_name(path.name + '.print-date.txt')
        if date_file.is_file():
            entry.update(format='cian-print', source_date=date_file.read_text(encoding='utf-8').strip())
        tokens = path.stem.split('-')
        if len(tokens) >= 4 and tokens[:2] == ['screenshot', 'price'] and tokens[2].isdigit() and len(tokens[2]) == 20:
            try:
                entry['price_recorded_at'] = datetime.strptime(tokens[2], '%Y%m%d%H%M%S%f').replace(tzinfo=timezone.utc).isoformat()
                if tokens[3].isdigit():
                    entry['price_history_id'] = int(tokens[3])
            except ValueError:
                pass
        entries.append(entry)
        if not path.name.startswith('previous-') and 'gallery-color' not in path.name:
            candidates.append((path.stat().st_mtime_ns, path, entry))
    updates = dict(screenshots=entries, photos_complete=('photos' in data and isinstance(data.get('photos'), list)))
    if candidates:
        _, current, entry = max(candidates, key=lambda item: (item[0], item[1].name))
        publish_current(folder, current)
        updates.update(current_snapshot=entry['file'], screenshot_format=entry['format'], source_date=entry.get('source_date'),
                       captured_at=entry['captured_at'])
    photos = []
    old_photos = {p.get('file'): p for p in data.get('photos', []) if isinstance(p, dict)}
    for path in sorted(folder.glob('photo-*.webp'))[:10]:
        item = dict(old_photos.get(path.name) or {})
        item['file'] = path.name
        item.setdefault('url', None)
        photos.append(item)
    updates['photos'] = photos
    write_manifest(folder, source, identifier, **updates)
    return True


def archive_listings(root):
    """Распознать только известные схемы, не обходить history и временные папки."""
    result = {}
    root = Path(root)
    for source in SOURCES:
        base = root / source
        if not base.is_dir():
            continue
        for shard in base.iterdir():
            if not shard.is_dir() or not shard.name.isascii() or not shard.name.isdecimal() or len(shard.name) != 2:
                continue
            for path in shard.iterdir():
                if path.is_dir() and path.name.isascii() and path.name.isdecimal():
                    if path.parent.name != path.name[-2:].zfill(2):
                        raise ValueError(f'Неверный раздел ID: {path}')
                    result.setdefault((source, path.name), [])
                elif path.is_file() and path.suffix.lower() == '.png':
                    identifier = path.stem.removesuffix('-live')
                    if identifier.isascii() and identifier.isdecimal():
                        result.setdefault((source, identifier), []).append(path)
    return result
