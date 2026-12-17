"""Дозагрузка фотографий Циана из сохранённых карточек без браузера и БД."""
import argparse
from collections import Counter
import json
from pathlib import Path

from bs4 import BeautifulSoup

from . import cian_public
from .media import MediaError, capture_cian_photos, _cian_photo_url
from .media_store import listing_folder, read_manifest
from .records import now_dt, SourceError
from .settings import PROJECT_ROOT


def photo_record(path):
    identifier = path.stem.rsplit('_', 1)[-1]
    if not identifier.isascii() or not identifier.isdecimal():
        raise SourceError('Имя сохранённой карточки не содержит ID.')
    soup = BeautifulSoup(path.read_text(encoding='utf-8-sig'), 'lxml')
    canonical = soup.select_one('link[rel="canonical"][href]')
    if canonical is None:
        raise SourceError('Нет canonical-ссылки карточки.')
    url = cian_public._url(canonical['href'])
    data = cian_public._offer_data(soup, identifier)
    offer = data.get('offer') or cian_public._offer(soup, identifier)
    if not offer:
        raise SourceError('В HTML нет данных самого объявления.')
    raw = offer.get('photos')
    urls = list(dict.fromkeys(photo_url for photo in (raw if isinstance(raw, list) else [])
                             if isinstance(photo, dict) and (photo_url := _cian_photo_url(photo.get('fullUrl')))))[:10]
    return dict(external_id=identifier, url=url, cian_photo_urls=urls, _photo_urls_source='saved_html')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--html-dir', default='logs/cian-pages')
    parser.add_argument('--media-dir', default='media')
    parser.add_argument('--ids', help='только эти ID через запятую')
    parser.add_argument('--limit', type=int, help='максимум объявлений для дозагрузки')
    args = parser.parse_args()
    if args.limit is not None and args.limit < 1:
        parser.error('--limit должен быть положительным')
    root = PROJECT_ROOT / args.media_dir
    requested = {value.strip() for value in args.ids.split(',') if value.strip()} if args.ids else None
    paths = {}
    for path in (PROJECT_ROOT / args.html_dir).glob('*_*.html'):
        identifier = path.stem.rsplit('_', 1)[-1]
        if not identifier.isascii() or not identifier.isdecimal() or requested and identifier not in requested:
            continue
        if identifier not in paths or path.stat().st_mtime > paths[identifier].stat().st_mtime:
            paths[identifier] = path
    if not paths:
        print('Не найдены сохранённые карточки Циана. Сначала выполните сбор Циана или проверьте --html-dir.')
        return 2
    counts, problems, attempted = Counter(), [], 0
    report_path = PROJECT_ROOT / 'logs' / ('cian-photo-backfill_' + now_dt().strftime('%Y%m%d_%H%M%S_%f') + '.json')
    report_path.parent.mkdir(parents=True, exist_ok=True)
    print(f'Сохранённых карточек: {len(paths)}. Готовые фотографии пропускаются. Браузер, БД и Qwen не запускаются.', flush=True)
    try:
        for identifier, path in sorted(paths.items()):
            folder = listing_folder(root, 'cian', identifier)
            if not folder.is_dir():
                counts['not_in_media_archive'] += 1
                continue
            manifest = read_manifest(folder)
            photos = manifest.get('photos') or []
            if manifest.get('photos_complete') and photos and all(
                    isinstance(item, dict) and Path(str(item.get('file', ''))).name == item.get('file') and
                    (folder / item['file']).is_file() and (folder / item['file']).stat().st_size for item in photos):
                counts['already_complete'] += 1
                continue
            if args.limit and attempted >= args.limit:
                break
            attempted += 1
            try:
                record = photo_record(path)
                if not record['cian_photo_urls']:
                    counts['no_photo_urls_in_snapshot'] += 1
                    problems.append(dict(id=identifier, reason='no_photo_urls_in_snapshot'))
                    print(f'[cian/фото] ID {identifier}: в сохранённой карточке нет ссылок на фото.', flush=True)
                    continue
                if capture_cian_photos(None, root, record):
                    counts['downloaded_listings'] += 1
                else:
                    counts['already_complete'] += 1
                counts['photos_available'] += len(read_manifest(folder).get('photos') or [])
                print(f"[cian/фото] ID {identifier}: готово {len(read_manifest(folder).get('photos') or [])}/{len(record['cian_photo_urls'])}; обработано {attempted}.", flush=True)
            except (MediaError, SourceError, OSError, ValueError) as error:
                counts['errors'] += 1
                problems.append(dict(id=identifier, reason=str(error)))
                print(f'[cian/фото] ID {identifier}: {error}', flush=True)
    except KeyboardInterrupt:
        counts['interrupted'] += 1
        print('Дозагрузка остановлена. Готовые фотографии сохранены; повторный запуск продолжит работу.', flush=True)
    finally:
        report_path.write_text(json.dumps(dict(created_at=now_dt().isoformat(), counts=dict(counts), problems=problems),
                                          ensure_ascii=False, indent=2), encoding='utf-8')
        print('Итог:', dict(counts), 'Отчёт:', report_path, flush=True)
    return 130 if counts['interrupted'] else 6 if counts['errors'] else 0


if __name__ == '__main__':
    raise SystemExit(main())
