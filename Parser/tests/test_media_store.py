import json
import os
from pathlib import Path
import tempfile
import unittest
from datetime import datetime, timezone

from rema_parser import media, ru09
from rema_parser.media_store import archive_listings, listing_folder, normalize_listing, read_manifest, store_screenshot, write_manifest
from unittest.mock import patch


class MediaStoreTests(unittest.TestCase):
    def test_manifest_replacement_keeps_inherited_windows_access(self):
        import os
        import subprocess
        from rema_parser.media_store import write_manifest
        with tempfile.TemporaryDirectory() as directory:
            folder=listing_folder(Path(directory),'cian','123')
            write_manifest(folder,'cian','123',authenticated=True)
            write_manifest(folder,'cian','123',authenticated=True)
            manifest=folder/'manifest.json'
            self.assertTrue(read_manifest(folder)['authenticated'])
            if os.name == 'nt':
                env={**os.environ,'REMA_TEST_MANIFEST_PATH':str(manifest)}
                protected=subprocess.check_output(['powershell','-NoProfile','-Command',
                    '(Get-Acl -LiteralPath $env:REMA_TEST_MANIFEST_PATH).AreAccessRulesProtected'],env=env,text=True)
                self.assertEqual(protected.strip(),'False')
    def test_legacy_files_move_inside_listing_and_second_run_is_noop(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / 'media'
            folder = listing_folder(root, 'ru09', '123')
            folder.mkdir(parents=True)
            (folder / 'screenshot.png').write_bytes(b'old')
            (folder / 'photo-01.webp').write_bytes(b'photo')
            (folder / 'manifest.json').write_text(json.dumps({'photos': [{'file': 'photo-01.webp', 'url': 'https://example.test/p.jpg'}]}), encoding='utf-8')
            loose = folder.parent / '123-live.png'
            loose.write_bytes(b'new')
            os.utime(folder / 'screenshot.png', (1, 1))
            os.utime(loose, (10, 10))
            self.assertEqual(archive_listings(root), {('ru09', '123'): [loose]})
            self.assertTrue(normalize_listing(root, 'ru09', '123', loose=[loose], backup=Path(directory) / 'backup'))
            self.assertFalse(loose.exists())
            self.assertEqual((folder / 'screenshot.png').read_bytes(), b'new')
            self.assertEqual((folder / 'history' / 'legacy-screenshot.png').read_bytes(), b'old')
            manifest = read_manifest(folder)
            self.assertEqual(manifest['schema_version'], 2)
            self.assertEqual(manifest['screenshot'], 'screenshot.png')
            self.assertTrue(manifest['photos_complete'])
            self.assertFalse(normalize_listing(root, 'ru09', '123'))
            self.assertTrue((Path(directory) / 'backup' / 'ru09' / '123' / 'manifest.json').is_file())

    def test_price_version_and_site_date_are_preserved_for_cian(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            folder = listing_folder(root, 'cian', '123')
            folder.mkdir(parents=True)
            name = 'screenshot-price-20261129123308504880-0000000000000004193.png'
            (folder / name).write_bytes(b'print')
            (folder / (name + '.print-date.txt')).write_text('Обновлено: 29 ноя, 18:40', encoding='utf-8')
            normalize_listing(root, 'cian', '123')
            data = read_manifest(folder)
            self.assertEqual(data['source_date'], 'Обновлено: 29 ноя, 18:40')
            self.assertEqual(data['screenshots'][0]['price_history_id'], 4193)
            self.assertFalse((folder / name).exists())
            self.assertEqual((folder / 'history' / name).read_bytes(), b'print')

    def test_refresh_preserves_old_price_image_and_updates_current(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            folder = listing_folder(root, 'ru09', '123')
            folder.mkdir(parents=True)
            record = ru09.new_record('123')
            record['date_published'] = '2026-11-29'
            version = (datetime(2026, 11, 29, tzinfo=timezone.utc), 7)
            name = media._screenshot_name(folder, record, version)
            for content in (b'first', b'refresh'):
                image = root / 'image.png'
                image.write_bytes(content)
                store_screenshot(folder, image, name, 'ru09', record, format_name='ru09-card-v2', price_version=version)
            self.assertEqual((folder / 'screenshot.png').read_bytes(), b'refresh')
            self.assertEqual((folder / 'history' / name).read_bytes(), b'first')
            data = read_manifest(folder)
            self.assertEqual(len(data['screenshots']), 2)
            self.assertEqual(data['source_date'], '2026-11-29')
            self.assertEqual([entry['price_history_id'] for entry in data['screenshots']], [7, 7])

    def test_force_refresh_runs_again_but_normal_capture_reuses_image(self):
        with tempfile.TemporaryDirectory() as directory:
            archive = media.MediaArchive(Path(directory), None, None, ())
            record = ru09.new_record('123')
            def capture(_record, staging, name, *, verify_price):
                (staging / name).write_bytes(b'screenshot')
                (staging / 'manifest.json').write_text('{"photos": []}', encoding='utf-8')
            with patch.object(archive, '_capture_files', side_effect=capture) as render:
                self.assertTrue(archive.capture(record))
                self.assertFalse(archive.capture(record))
                self.assertTrue(archive.capture(record, refresh=True))
                self.assertEqual(render.call_count, 2)

    def test_collision_keeps_site_date_with_original_image(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            folder = listing_folder(root, 'cian', '123')
            folder.mkdir(parents=True)
            version = (datetime(2026, 11, 29, tzinfo=timezone.utc), 7)
            record = dict(external_id='123', url='https://tomsk.cian.ru/sale/commercial/123/')
            name = media._screenshot_name(folder, record, version)
            image = root / 'image.png'
            image.write_bytes(b'new-print')
            store_screenshot(folder, image, name, 'cian', record, format_name='cian-print',
                             price_version=version, source_date='Обновлено: сегодня')
            old = folder / name
            old.write_bytes(b'old-print')
            os.utime(old, (1, 1))
            (folder / (name + '.print-date.txt')).write_text('Обновлено: вчера', encoding='utf-8')
            normalize_listing(root, 'cian', '123')
            self.assertEqual((folder / 'screenshot.png').read_bytes(), b'new-print')
            self.assertEqual(read_manifest(folder)['source_date'], 'Обновлено: сегодня')
            old_entry = next(entry for entry in read_manifest(folder)['screenshots'] if entry.get('source_date') == 'Обновлено: вчера')
            self.assertEqual((folder / old_entry['file']).read_bytes(), b'old-print')

    def test_invalid_identifier_rejected(self):
        with self.assertRaises(ValueError):
            listing_folder(Path('.'), 'ru09', '../123')

    def test_bulk_refresh_resumes_completed_current_price(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            folder = listing_folder(root, 'ru09', '123')
            folder.mkdir(parents=True)
            image = root / 'image.png'
            image.write_bytes(b'complete')
            record = ru09.new_record('123')
            version = (datetime(2026, 11, 29, tzinfo=timezone.utc), 7)
            store_screenshot(folder, image, media._screenshot_name(folder, record, version), 'ru09', record,
                             format_name='ru09-card-v2', price_version=version)
            write_manifest(folder, 'ru09', '123', photos_complete=True)
            with patch.object(media, 'open_archive') as context:
                self.assertEqual(media.refresh_many(root, [(record, version)], 1), (0, 1, 0))
                context.return_value.__enter__.return_value.capture.assert_not_called()

    def test_refresh_flag_can_disable_configured_background_qwen(self):
        from rema_parser.cli import parse_args
        with patch('sys.argv', ['parser', '--source', 'ru09', '--media', '--refresh-media', '--no-enrich-descriptions']), \
                patch.dict('os.environ', {'REMA_ENRICH_DURING_COLLECT': '1'}):
            args = parse_args()
            self.assertFalse(args.enrich_descriptions)
            self.assertTrue(args.refresh_media)
