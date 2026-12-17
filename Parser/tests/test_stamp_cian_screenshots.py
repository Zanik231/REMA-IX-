import importlib.util
import json
from pathlib import Path
import tempfile
import unittest

from PIL import Image

spec = importlib.util.spec_from_file_location('stamp_cian_screenshots',
    Path(__file__).resolve().parents[1] / 'scripts' / 'stamp_cian_screenshots.py')
stamp = importlib.util.module_from_spec(spec)
spec.loader.exec_module(stamp)


class StampCianScreenshotsTests(unittest.TestCase):
    def test_capture_date_uses_tomsk_and_requires_timezone(self):
        self.assertEqual(stamp.capture_label('2026-12-31T20:05:00Z'),
            'Снимок сохранён: 01.01.2027, 03:05 (Томск, UTC+7)')
        for value in (None, '', '2026-11-29', '2026-11-29T10:00:00'):
            with self.subTest(value=value), self.assertRaises(ValueError):
                stamp.capture_label(value)

    def test_manifest_paths_cannot_escape_listing_or_point_to_photos(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            for value in ('../../screenshot.png', 'photo-01.png', 'screenshot.txt'):
                with self.subTest(value=value), self.assertRaises(ValueError):
                    stamp.screenshot_path(folder, value)

    def make_listing(self, root):
        folder = root / 'media' / 'cian' / '23' / '123'
        (folder / 'history').mkdir(parents=True)
        for name in ('screenshot.png', 'history/screenshot-old.png', 'history/screenshot-current.png'):
            Image.new('RGB', (640, 480), (20, 80, 160)).save(folder / name)
        manifest = dict(captured_at='2026-11-30T14:00:00Z',
            current_snapshot='history/screenshot-current.png',
            screenshots=[
                dict(file='history/screenshot-old.png', captured_at='2025-01-01T00:00:00Z'),
                dict(file='history/screenshot-current.png', captured_at='2026-11-29T14:24:55Z'),
            ])
        (folder / 'manifest.json').write_text(json.dumps(manifest), encoding='utf-8')
        return folder, manifest

    def test_backup_original_pixels_and_repeat_run(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            folder, _ = self.make_listing(root)
            original_bytes = (folder / 'screenshot.png').read_bytes()
            manifest_bytes = (folder / 'manifest.json').read_bytes()
            report = stamp.run(root / 'media', root / 'backup', apply=True)
            self.assertEqual(report['counts'], {'stamped': 3})
            self.assertEqual((root / 'backup' / 'cian' / '23' / '123' / 'screenshot.png').read_bytes(), original_bytes)
            self.assertEqual((folder / 'manifest.json').read_bytes(), manifest_bytes)
            for name, label in (
                    ('screenshot.png', '29.11.2026, 21:24'),
                    ('history/screenshot-current.png', '29.11.2026, 21:24'),
                    ('history/screenshot-old.png', '01.01.2025, 07:00')):
                with Image.open(folder / name) as image:
                    self.assertIn(label, image.info[stamp.STAMP_KEY])
                    self.assertEqual(image.width, 640)
                    self.assertGreater(image.height, 480)
                    self.assertEqual(image.crop((0, image.height - 480, 640, image.height)).tobytes(),
                        Image.new('RGB', (640, 480), (20, 80, 160)).tobytes())
            stamped_bytes = (folder / 'screenshot.png').read_bytes()
            repeated = stamp.run(root / 'media', root / 'second-backup', apply=True)
            self.assertEqual(repeated['counts'], {'already_stamped': 3})
            self.assertEqual((folder / 'screenshot.png').read_bytes(), stamped_bytes)

    def test_dry_run_does_not_change_files_or_create_backup(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            folder, _ = self.make_listing(root)
            before = {str(p): p.read_bytes() for p in folder.rglob('*') if p.is_file()}
            report = stamp.run(root / 'media', root / 'backup')
            self.assertEqual(report['counts'], {'planned': 3})
            self.assertFalse((root / 'backup').exists())
            self.assertEqual(before, {str(p): p.read_bytes() for p in folder.rglob('*') if p.is_file()})

    def test_missing_dates_are_not_replaced_by_file_mtime(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            folder, manifest = self.make_listing(root)
            manifest['screenshots'][0]['captured_at'] = None
            (folder / 'manifest.json').write_text(json.dumps(manifest), encoding='utf-8')
            before = (folder / 'history' / 'screenshot-old.png').read_bytes()
            report = stamp.run(root / 'media', root / 'backup', apply=True)
            self.assertEqual(report['counts'], {'missing_date': 1, 'stamped': 2})
            self.assertEqual((folder / 'history' / 'screenshot-old.png').read_bytes(), before)

    def test_parser_print_history_and_current_are_already_stamped(self):
        for format_name in ('cian-print-v2', 'cian-print-v3'):
            with self.subTest(format_name=format_name), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                folder, manifest = self.make_listing(root)
                manifest['screenshot_format'] = format_name
                manifest['screenshots'][0]['format'] = format_name
                (folder / 'manifest.json').write_text(json.dumps(manifest), encoding='utf-8')
                report = stamp.run(root / 'media', root / 'backup', apply=True)
                self.assertEqual(report['counts'], {'already_stamped': 3})

    def test_previous_screenshot_versions_from_old_archives(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            folder, manifest = self.make_listing(root)
            renamed = 'history/previous-screenshot-price-20261129.png'
            (folder / 'history' / 'screenshot-old.png').rename(folder / renamed)
            manifest['screenshots'][0]['file'] = renamed
            (folder / 'manifest.json').write_text(json.dumps(manifest), encoding='utf-8')
            report = stamp.run(root / 'media', root / 'backup', apply=True)
            self.assertEqual(report['counts'], {'stamped': 3})
            with Image.open(folder / renamed) as image:
                self.assertIn('01.01.2025, 07:00', image.info[stamp.STAMP_KEY])


if __name__ == '__main__':
    unittest.main()
