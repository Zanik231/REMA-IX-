import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from rema_parser.cian_photos import photo_record
from rema_parser import media


class CianPhotoBackfillTests(unittest.TestCase):
    def test_source_url_stays_card_url_and_only_own_photos_are_used(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'sale_commercial_123.html'
            offers = [dict(offer=dict(id=999, category='officeSale', totalArea=999,
                                     photos=[dict(fullUrl='https://images.cdn-cian.ru/wrong.jpg')])),
                      dict(offer=dict(id=123, category='officeSale', totalArea=75,
                                     photos=[dict(fullUrl='https://images.cdn-cian.ru/one.jpg')]))]
            path.write_text('<link rel="canonical" href="https://tomsk.cian.ru/sale/commercial/123/">'
                            '<script type="application/json">' + json.dumps(offers) + '</script>', encoding='utf-8')
            record = photo_record(path)
            self.assertEqual(record['url'], 'https://tomsk.cian.ru/sale/commercial/123/')
            self.assertEqual(record['cian_photo_urls'], ['https://images.cdn-cian.ru/one.jpg'])

    def test_offline_photos_preserve_existing_screenshot_and_manifest(self):
        from PIL import Image
        payload = io.BytesIO()
        Image.new('RGB', (32, 32), 'red').save(payload, format='JPEG')
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            folder = root / 'cian' / '23' / '123'
            folder.mkdir(parents=True)
            (folder / 'screenshot.png').write_bytes(b'original-screenshot')
            (folder / 'manifest.json').write_text(json.dumps(dict(source_date='Обновлено: вчера',
                                                                 current_snapshot='history/old.png')), encoding='utf-8')
            record = dict(external_id='123', url='https://tomsk.cian.ru/sale/commercial/123/',
                          cian_photo_urls=['https://images.cdn-cian.ru/one.jpg'], _photo_urls_source='saved_html')
            with patch.object(media, '_download', side_effect=lambda *args: io.BytesIO(payload.getvalue())) as fetch:
                self.assertTrue(media.capture_cian_photos(None, root, record))
                self.assertFalse(media.capture_cian_photos(None, root, record))
                self.assertEqual(fetch.call_count, 1)
            data = json.loads((folder / 'manifest.json').read_text(encoding='utf-8'))
            self.assertEqual(data['source_date'], 'Обновлено: вчера')
            self.assertEqual(data['current_snapshot'], 'history/old.png')
            self.assertEqual(data['photo_urls_source'], 'saved_html')
            self.assertEqual((folder / 'screenshot.png').read_bytes(), b'original-screenshot')
