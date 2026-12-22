"""Досъёмка фото по локальным манифестам, без HTTP и Chromium."""
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from rema_parser import avito, cli, media, photo_queue, ru09
from rema_parser.cian_network import NetworkPause
from rema_parser.media_store import listing_folder, read_manifest, write_manifest
from tests.test_gallery_resume import picture


class PhotoQueueTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.archive = self.root / "media"
        self.enterContext(patch.object(cli, "PROJECT_ROOT", self.root))
        self.enterContext(patch.object(avito, "PROJECT_ROOT", self.root))
        self.enterContext(patch.dict(os.environ, {"REMA_LOG_DIR": str(self.root / "logs")}))
        self.urls = {
            "avito": ("https://www.avito.ru/tomsk/office_123", "https://10.img.avito.st/image/123/2"),
            "cian": ("https://tomsk.cian.ru/rent/commercial/123/", "https://images.cdn-cian.ru/2.jpg"),
            "ru09": (ru09.RU09_DETAIL_URL.format(id="123"), ru09.RU09_HOST + "/img/tomsk/realty/123/2.jpg"),
        }

    def prepare(self, source, name="photo-02.webp"):
        folder = listing_folder(self.archive, source, "123")
        listing, url = self.urls[source]
        write_manifest(folder, source, "123", url=listing, expected_photos=2, photos_complete=False,
                       photos=[dict(file="photo-01.webp", url=url+"a")],
                       photo_errors=[dict(file=name, url=url, reason="timeout")])
        (folder / "photo-01.webp").write_bytes(b"first")
        (folder / "screenshot.png").write_bytes(b"source")
        return folder

    def test_scans_and_repairs_only_missing_slots_on_all_sources(self):
        folders = [self.prepare(source) for source in self.urls]
        args = cli.parse_args(["--retry-photos"])
        with patch.object(cli, "_collect") as collect, patch.object(cli, "DbWriter") as db, \
                patch.object(media, "_download", side_effect=lambda *a: picture("red")) as download:
            self.assertEqual(cli._run_once(args), 0)
            self.assertEqual(cli._run_once(args), 0)
            self.assertEqual(download.call_count, 3)
            db.assert_not_called()
            collect.assert_not_called()
        for folder in folders:
            self.assertEqual((folder / "photo-01.webp").read_bytes(), b"first")
            self.assertEqual((folder / "screenshot.png").read_bytes(), b"source")
            self.assertTrue((folder / "photo-02.webp").is_file())
            self.assertTrue(read_manifest(folder)["photos_complete"])
            self.assertEqual(read_manifest(folder)["photo_errors"], [])

    def test_missing_archived_file_repaired_even_without_recorded_error(self):
        folder = self.prepare("cian")
        _, url = self.urls["cian"]
        write_manifest(folder, "cian", "123", photo_errors=[], photos_complete=True,
                       photos=[dict(file="photo-01.webp", url=url+"a"), dict(file="photo-02.webp", url=url)])
        with patch.object(media, "_download", return_value=picture("red")) as get:
            self.assertEqual(photo_queue.retry_photos(self.archive, self.root, "cian", 10, scan=True), 0)
            get.assert_called_once()
            self.assertEqual(get.call_args.args[1], url)
        self.assertTrue((folder / "photo-02.webp").is_file())
        self.assertTrue(read_manifest(folder)["photos_complete"])

    def test_first_photo_interrupted_keeps_all_urls_for_later(self):
        page, url = self.urls["cian"]
        row = dict(url=page, external_id="123", cian_photo_urls=[url, url+"3"])
        with patch.object(media, "_download", side_effect=NetworkPause("Minecraft", planned=True)):
            with self.assertRaises(NetworkPause):
                media.capture_cian_photos(None, self.archive, row)
        folder = listing_folder(self.archive, "cian", "123")
        self.assertEqual(len(read_manifest(folder)["photo_errors"]), 2)
        self.assertTrue((self.archive / ".photo-queue/cian/123.json").is_file())

    def test_parallel_ru09_capture_observes_pause_before_next_download(self):
        listing, url = self.urls["ru09"]
        row = dict(url=listing, external_id="123", _ru09_gallery=[url, url+"3"])
        archive = media.MediaArchive(self.archive, None, None, ())
        def first(*_):
            photo_queue.pause(self.archive, "ru09", 7200)
            photo_queue.pause(self.archive, "ru09", 900)
            return picture("red")
        with patch.object(media, "_download", side_effect=first) as get:
            archive._capture_files(row, self.root, None, verify_price=False)
            get.assert_called_once()
        self.assertGreater(photo_queue.remaining(self.archive, "ru09"), 7000)
        self.assertEqual(len(read_manifest(self.root)["photo_errors"]), 1)

    def test_live_rate_limit_stops_gallery_and_queue(self):
        page, url = self.urls["avito"]
        row = dict(url=page, external_id="123", avito_photo_urls=[url, url+"3"])
        with patch.object(media, "_download", side_effect=media.PhotoAccessError(429, 7200)) as get:
            for _ in range(2):
                with self.assertRaises(media.MediaError):
                    media.capture_avito_photos(None, self.archive, row)
            self.assertEqual(photo_queue.retry_photos(self.archive, self.root, "avito", 10), 0)
            get.assert_called_once()
        folder = listing_folder(self.archive, "avito", "123")
        self.assertEqual(len(read_manifest(folder)["photo_errors"]), 2)

    def test_live_error_enqueues_and_retry_survives_restart(self):
        page, url = self.urls["avito"]
        row = dict(url=page, external_id="123", avito_photo_urls=[url])
        with patch.object(media, "_download", side_effect=media.MediaError("timeout")):
            with self.assertRaises(media.MediaError):
                media.capture_avito_photos(None, self.archive, row)
        path = self.archive / ".photo-queue/avito/123.json"
        self.assertTrue(path.is_file())
        with patch.object(media, "_download", side_effect=media.PhotoAccessError(429, 3600)) as get:
            self.assertEqual(photo_queue.retry_photos(self.archive, self.root, "avito", 10), 6)
            self.assertEqual(photo_queue.retry_photos(self.archive, self.root, "avito", 10), 0)
            self.assertEqual(get.call_count, 1)
        job = json.loads(path.read_text())
        self.assertEqual(job["attempts"], 1)
        with patch.object(photo_queue.time, "time", return_value=job["due"] + 1), \
                patch.object(media, "_download", return_value=picture("green")):
            self.assertEqual(photo_queue.retry_photos(self.archive, self.root, "avito", 10), 0)
        self.assertFalse(path.exists())

    def test_guards_prevent_download_and_keep_queue(self):
        for source in ("cian", "avito"):
            self.prepare(source)
            target = "rema_parser.photo_queue.check_retry_after" if source == "cian" else "rema_parser.avito._check_browser_pause"
            with patch(target, side_effect=NetworkPause("Пауза", planned=True)), patch.object(media, "_download") as get:
                self.assertEqual(photo_queue.retry_photos(self.archive, self.root, source, 10, scan=True), 0)
                self.assertTrue((self.archive / ".photo-queue" / source / "123.json").is_file())
                get.assert_not_called()

    def test_invalid_filename_url_or_foreign_id_never_downloaded(self):
        for source, (page, _) in self.urls.items():
            folder = self.prepare(source, name="../photo-02.webp")
            with patch.object(media, "_download") as get:
                self.assertEqual(photo_queue.retry_photos(self.archive, self.root, source, 10, scan=True), 6)
                for bad in (dict(url=page.replace("123", "888")),
                            dict(photo_errors=[dict(file="photo-02.webp", url="https://example.test/1.jpg")])):
                    self.prepare(source)
                    write_manifest(folder, source, "123", **bad)
                    with self.assertRaises(ValueError):
                        photo_queue._repair(None, folder, source, "123")
                get.assert_not_called()

    def test_expired_link_does_not_block_the_rest_of_the_gallery(self):
        folder = self.prepare("cian")
        _, url = self.urls["cian"]
        missing = read_manifest(folder)["photo_errors"]
        missing.append(dict(file="photo-03.webp", url=url+"3"))
        write_manifest(folder, "cian", "123", photo_errors=missing, expected_photos=3)
        with patch.object(media, "_download", side_effect=[media.MediaError("HTTP 404"), picture("blue")]):
            self.assertEqual(photo_queue.retry_photos(self.archive, self.root, "cian", 10, scan=True), 6)
        manifest = read_manifest(folder)
        self.assertEqual(manifest["photo_errors"], missing[:1])
        self.assertFalse(manifest["photos_complete"])
        self.assertTrue((folder / "photo-03.webp").is_file())
        self.assertTrue((self.archive / ".photo-queue/cian/123.json").is_file())

    def test_gallery_changed_during_retry_is_not_overwritten(self):
        folder = self.prepare("cian")
        def change(*_):
            write_manifest(folder, "cian", "123", photo_errors=[], photos_complete=True)
            return picture("blue")
        with patch.object(media, "_download", side_effect=change):
            self.assertEqual(photo_queue.retry_photos(self.archive, self.root, "cian", 10, scan=True), 6)
        self.assertFalse((folder / "photo-02.webp").exists())
        self.assertTrue(read_manifest(folder)["photos_complete"])
