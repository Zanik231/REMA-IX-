"""Добавить исходную дату съёмки на PNG Циана; без --apply только проверка."""
import argparse
from collections import Counter
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import shutil
from tempfile import mkstemp

from PIL import Image, ImageDraw, ImageFont, PngImagePlugin

PROJECT_ROOT = Path(__file__).resolve().parents[1]
TOMSK = timezone(timedelta(hours=7))
STAMP_KEY = 'rema_capture_date_stamp'


def capture_label(value):
    if not isinstance(value, str):
        raise ValueError('нет исходного captured_at')
    moment = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if moment.utcoffset() is None:
        raise ValueError('captured_at без часового пояса')
    return 'Снимок сохранён: ' + moment.astimezone(TOMSK).strftime('%d.%m.%Y, %H:%M') + ' (Томск, UTC+7)'


def screenshot_path(folder, relative):
    if not isinstance(relative, str) or not relative:
        raise ValueError('нет пути скриншота')
    path = (folder / relative).resolve()
    if (not path.is_relative_to(folder.resolve()) or path.suffix.lower() != '.png'
            or not path.name.startswith(('screenshot', 'previous-screenshot', 'legacy-screenshot'))):
        raise ValueError('небезопасный путь скриншота: ' + relative)
    return path


def screenshot_dates(folder, manifest):
    entries = manifest.get('screenshots') or []
    dates = {}
    for entry in entries:
        if not isinstance(entry, dict):
            raise ValueError('некорректная запись screenshots')
        path = screenshot_path(folder, entry.get('file'))
        value = entry.get('captured_at')
        if path in dates and dates[path] != value:
            raise ValueError('противоречивые даты для ' + path.name)
        dates[path] = value
    # Текущий PNG — копия current_snapshot. У исторических версий свои даты.
    current = screenshot_path(folder, 'screenshot.png')
    snapshot = manifest.get('current_snapshot')
    if snapshot:
        original = screenshot_path(folder, snapshot)
        dates[current] = dates.get(original, manifest.get('captured_at'))
    else:
        dates.setdefault(current, manifest.get('captured_at'))
    return dates


def get_font(size, font_path=None):
    candidates = [font_path] if font_path else [
        str(Path(os.environ.get('WINDIR', 'C:/Windows')) / 'Fonts' / 'arial.ttf'),
        'DejaVuSans.ttf', '/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf',
    ]
    for candidate in candidates:
        try:
            return ImageFont.truetype(candidate, size=size)
        except OSError:
            continue
    raise ValueError('не найден шрифт с кириллицей; укажите --font путь/к/шрифту.ttf')


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def stamp_file(path, label, backup, *, apply=False, font_path=None):
    with Image.open(path) as original:
        if original.format != 'PNG':
            raise ValueError('ожидался PNG')
        if original.info.get(STAMP_KEY):
            return 'already_stamped'
        if not apply:
            return 'planned'
        original.load()
        font_size = max(16, min(26, original.width // 55))
        font = get_font(font_size, font_path)
        padding = 16
        available = original.width - 2 * padding
        if available < 80:
            raise ValueError('слишком узкое изображение')
        probe = ImageDraw.Draw(original)
        lines = []
        line = ''
        for word in label.split():
            candidate = (line + ' ' + word).strip()
            if line and probe.textlength(candidate, font=font) > available:
                lines.append(line)
                line = word
            else:
                line = candidate
        if line:
            lines.append(line)
        line_height = sum(font.getmetrics()) + 5
        header_height = 2 * padding + len(lines) * line_height
        output = Image.new('RGB', (original.width, original.height + header_height), 'white')
        if original.mode in ('RGBA', 'LA') or 'transparency' in original.info:
            content = original.convert('RGBA')
            output.paste(content, (0, header_height), content)
        else:
            output.paste(original.convert('RGB'), (0, header_height))
        draw = ImageDraw.Draw(output)
        for index, text in enumerate(lines):
            draw.text((padding, padding + index * line_height), text, fill='black', font=font)
        draw.line((0, header_height - 1, original.width, header_height - 1), fill='#b0b0b0')
        metadata = PngImagePlugin.PngInfo()
        for key, value in original.text.items():
            if key != STAMP_KEY:
                metadata.add_itxt(key, value)
        metadata.add_itxt(STAMP_KEY, label)
        save_options = dict(pnginfo=metadata)
        for key in ('dpi', 'icc_profile'):
            if original.info.get(key):
                save_options[key] = original.info[key]
        original_digest = digest(path)
    backup.parent.mkdir(parents=True, exist_ok=True)
    if backup.exists():
        if digest(backup) != original_digest:
            raise ValueError('резервная копия уже существует с другим содержимым')
    else:
        shutil.copy2(path, backup)
    if digest(backup) != original_digest:
        raise OSError('не удалось проверить резервную копию')
    # TemporaryDirectory uses mode 0700, which also creates a protected DACL
    # on recent Windows Python versions. Renaming a PNG out of it retains
    # those restrictions. Create the staging file directly beside the target
    # so it inherits the listing folder's access permissions.
    descriptor, staging_name = mkstemp(prefix='.date-stamp-', suffix='.png', dir=path.parent)
    os.close(descriptor)
    staging = Path(staging_name)
    try:
        output.save(staging, format='PNG', **save_options)
        with Image.open(staging) as check:
            check.verify()
        if digest(path) != original_digest:
            raise OSError('скриншот изменился во время обработки; остановите сборщик и повторите')
        staging.replace(path)
    finally:
        staging.unlink(missing_ok=True)
    return 'stamped'


def run(media_root, backup_root, *, apply=False, font_path=None):
    media_root = Path(media_root).resolve()
    cian = media_root / 'cian'
    if not cian.is_dir():
        raise ValueError('не найдена папка ' + str(cian))
    report = dict(apply=apply, started_at=datetime.now(timezone.utc).isoformat(), counts={}, files=[], errors=[])
    counts = Counter()
    manifests = sorted(cian.glob('*/*/manifest.json'))
    if not manifests:
        raise ValueError('не найдены manifest.json в ' + str(cian))
    for number, manifest_path in enumerate(manifests, 1):
        try:
            manifest = json.loads(manifest_path.read_text(encoding='utf-8-sig'))
            dates = screenshot_dates(manifest_path.parent, manifest)
            stamped_versions = {
                screenshot_path(manifest_path.parent, entry.get('file'))
                for entry in (manifest.get('screenshots') or [])
                if entry.get('format') in ('cian-print-v2', 'cian-print-v3')
            }
            if manifest.get('screenshot_format') in ('cian-print-v2', 'cian-print-v3'):
                stamped_versions.add(screenshot_path(manifest_path.parent, 'screenshot.png'))
                if manifest.get('current_snapshot'):
                    stamped_versions.add(screenshot_path(manifest_path.parent, manifest['current_snapshot']))
            for path, value in dates.items():
                relative = path.relative_to(media_root)
                if not path.is_file():
                    counts['missing_file'] += 1
                    continue
                if path in stamped_versions:
                    counts['already_stamped'] += 1
                    continue
                try:
                    label = capture_label(value)
                except (ValueError, TypeError) as error:
                    counts['missing_date'] += 1
                    report['files'].append(dict(file=str(relative), status='missing_date', reason=str(error)))
                    continue
                try:
                    result = stamp_file(path, label, Path(backup_root) / relative, apply=apply, font_path=font_path)
                    counts[result] += 1
                    report['files'].append(dict(file=str(relative), status=result, label=label))
                except (OSError, ValueError) as error:
                    counts['errors'] += 1
                    report['errors'].append(dict(file=str(relative), error=str(error)))
        except (OSError, ValueError, TypeError, AttributeError) as error:
            counts['errors'] += 1
            report['errors'].append(dict(file=str(manifest_path), error=str(error)))
        if number % 25 == 0 or number == len(manifests):
            print(f'Объявлений: {number}/{len(manifests)}; {dict(counts)}', flush=True)
            if apply:
                Path(backup_root).mkdir(parents=True, exist_ok=True)
                report['counts'] = dict(counts)
                (Path(backup_root) / 'report.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    report['counts'] = dict(counts)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--apply', action='store_true', help='изменить PNG, предварительно сохранив оригиналы')
    parser.add_argument('--media-root', type=Path, default=PROJECT_ROOT / 'media')
    parser.add_argument('--font', help='TTF-шрифт с кириллицей, по умолчанию Arial из Windows')
    args = parser.parse_args()
    backup = PROJECT_ROOT / 'backup' / ('cian-screenshot-dates-' + datetime.now().strftime('%Y%m%d_%H%M%S_%f'))
    print('Режим:', 'ЗАПИСЬ с резервными копиями' if args.apply else 'ПРОВЕРКА без изменений', flush=True)
    try:
        report = run(args.media_root, backup, apply=args.apply, font_path=args.font)
    except (OSError, ValueError) as error:
        print('Ошибка:', error, flush=True)
        return 1
    print('Итого:', report['counts'], flush=True)
    if args.apply:
        print('Оригиналы и отчёт:', backup, flush=True)
    else:
        print('Для записи запустите с --apply. Файлы сейчас не изменены.', flush=True)
    for error in report['errors'][:10]:
        print(error['file'], ':', error['error'], flush=True)
    return 1 if report['errors'] else 0


if __name__ == '__main__':
    raise SystemExit(main())
