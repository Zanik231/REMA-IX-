"""Миграция media к одному формату. Исходные изображения сохраняются в history."""
import argparse
from collections import Counter
import json
from pathlib import Path
import shutil
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from rema_parser.media_store import archive_listings, normalize_listing
from rema_parser.records import now_dt
from rema_parser.settings import PROJECT_ROOT


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--apply', action='store_true')
    args = parser.parse_args()
    root = PROJECT_ROOT / 'media'
    listings = archive_listings(root)
    print('Объявлений:', dict(Counter(source for source, _ in listings)), flush=True)
    print('Отдельных старых файлов:', sum(len(files) for files in listings.values()), flush=True)
    if not args.apply:
        print('Для переноса с сохранением оригиналов: python scripts/normalize_media.py --apply')
        return 0
    if shutil.disk_usage(root).free < 4 * 1024 ** 3:
        raise RuntimeError('Для безопасной миграции необходимо не менее 4 ГиБ свободного места.')
    backup = PROJECT_ROOT / 'backup' / ('media-layout-' + now_dt().strftime('%Y%m%d_%H%M%S_%f'))
    backup.mkdir(parents=True)
    report = dict(started_at=now_dt().isoformat(), completed=False, migrated=[], errors=[])
    output = backup / 'migration.json'
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    for number, ((source, identifier), loose) in enumerate(sorted(listings.items()), 1):
        try:
            if normalize_listing(root, source, identifier, loose=loose, backup=backup):
                report['migrated'].append(dict(source=source, id=identifier, loose=[str(p.relative_to(root)) for p in loose]))
        except (OSError, ValueError) as error:
            report['errors'].append(dict(source=source, id=identifier, error=str(error)))
        if number % 100 == 0:
            output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
            print(f'Проверено {number}/{len(listings)}; приведено к формату {len(report["migrated"])}; ошибок {len(report["errors"])}', flush=True)
    report['completed'] = not report['errors']
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print('Резервные манифесты и отчёт:', output, flush=True)
    return 1 if report['errors'] else 0


if __name__ == '__main__':
    raise SystemExit(main())
