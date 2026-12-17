import json
from pathlib import Path
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from app.services import media
from app.services.listings import normalize_row


class MediaArchiveTests(unittest.TestCase):
    def test_listing_links_use_correct_source(self):
        for label, key in [('Ру09', 'ru09'), ('Циан', 'cian'), ('Авито', 'avito')]:
            row = normalize_row(dict(id=1, externalId='123', source=label))
            self.assertEqual(row['archivedScreenshotUrl'], f'/api/listing-screenshot?id=123&source={key}')

    def test_all_sources_use_canonical_screenshot_and_local_photos(self):
        with tempfile.TemporaryDirectory() as directory:
            with patch.object(media, 'settings', SimpleNamespace(media_dir=directory)):
                for source in ('ru09', 'cian', 'avito'):
                    folder = Path(directory) / source / '23' / '123'
                    folder.mkdir(parents=True)
                    image = folder / 'screenshot.png'
                    image.write_bytes(source.encode())
                    (folder / 'photo-01.webp').write_bytes(b'photo')
                    (folder / 'manifest.json').write_text(json.dumps({'photos': [{'file': 'photo-01.webp', 'url': 'https://example.test/remote'}]}), encoding='utf-8')
                    self.assertEqual(media.find_screenshot('123', source), image)
                    self.assertEqual(media.read_screenshot('123', source), source.encode())
                    self.assertEqual(media._manifest_photos('123', source), [f'/media/{source}/23/123/photo-01.webp'])

    def test_old_flat_image_still_readable_and_traversal_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            with patch.object(media, 'settings', SimpleNamespace(media_dir=directory)):
                folder = Path(directory) / 'ru09' / '23'
                folder.mkdir(parents=True)
                image = folder / '123.png'
                image.write_bytes(b'legacy')
                self.assertEqual(media.find_screenshot('123'), image)
                self.assertIsNone(media.find_screenshot('../123'))
                self.assertIsNone(media.find_screenshot('123', '../ru09'))
