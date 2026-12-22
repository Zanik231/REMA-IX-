"""Локальный архив галерей без запросов к площадкам."""
import io
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from PIL import Image

from rema_parser import media, ru09
from rema_parser.cian_network import NetworkPause
from rema_parser.media_store import listing_folder, read_manifest, store_screenshot, write_manifest


def picture(color):
    data = io.BytesIO()
    Image.new("RGB", (8, 6), color).save(data, format="PNG")
    data.seek(0)
    return data


class GalleryResumeTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.folder = listing_folder(self.root, "cian", "123")
        self.urls = [f"https://images.cdn-cian.ru/{n}.jpg" for n in range(3)]
        self.record = dict(external_id="123", url="https://tomsk.cian.ru/sale/commercial/123/",
                           cian_photo_urls=self.urls)
        self.page = Mock(url=self.record["url"])

    def capture(self):
        return media.capture_cian_photos(self.page, self.root, self.record)

    def test_network_pause_saves_partial_gallery_and_resumes_with_missing_only(self):
        with patch.object(media, "_download", side_effect=[picture("red"), picture("blue"), NetworkPause("NDIS")]):
            with self.assertRaisesRegex(NetworkPause, "NDIS"):
                self.capture()
        saved = read_manifest(self.folder)
        self.assertFalse(saved["photos_complete"])
        self.assertEqual(saved["expected_photos"], 3)
        self.assertEqual([item["url"] for item in saved["photos"]], self.urls[:2])
        with patch.object(media, "_download", return_value=picture("yellow")) as download:
            self.assertTrue(self.capture())
            self.assertEqual(download.call_count, 1)
            self.assertEqual(download.call_args.args[1], self.urls[2])
        self.assertTrue(read_manifest(self.folder)["photos_complete"])
        with patch.object(media, "write_manifest") as write, patch.object(media.requests, "Session") as session:
            self.assertFalse(self.capture())
            write.assert_not_called()
            session.assert_not_called()

    def test_interrupt_and_incomplete_avito_links_never_mark_gallery_complete(self):
        urls = [f"https://10.img.avito.st/image/1/{n}" for n in range(3)]
        record = dict(external_id="123", url="https://www.avito.ru/tomsk/ofis_123",
                      avito_photo_urls=urls[:2], avito_expected_photos=3)
        folder = listing_folder(self.root, "avito", "123")
        with patch.object(media, "_download", side_effect=[picture("red"), KeyboardInterrupt()]):
            with self.assertRaises(KeyboardInterrupt):
                media.capture_avito_photos(None, self.root, record)
        self.assertEqual(len(read_manifest(folder)["photos"]), 1)
        with patch.object(media, "_download", side_effect=[picture("green"), picture("blue")]) as download:
            with self.assertRaisesRegex(media.MediaError, "2 из 3"):
                media.capture_avito_photos(None, self.root, record)
            self.assertFalse(read_manifest(folder)["photos_complete"])
            record["avito_photo_urls"] = urls
            self.assertTrue(media.capture_avito_photos(None, self.root, record))
            self.assertEqual([call.args[1] for call in download.call_args_list], urls[1:])
        self.assertTrue(read_manifest(folder)["photos_complete"])

    def test_reorder_reuses_files_and_keeps_history_and_screenshot(self):
        with patch.object(media, "_download", side_effect=[picture(c) for c in ("red", "green", "blue")]):
            self.capture()
        originals = [(self.folder / name).read_bytes() for name in media.PHOTO_NAMES[:3]]
        (self.folder / "screenshot.png").write_bytes(b"png")
        write_manifest(self.folder, "cian", "123", current_snapshot="history/price.png")
        self.record["cian_photo_urls"] = self.urls[1:] + self.urls[:1]
        with patch.object(media, "_download") as download:
            self.assertTrue(self.capture())
            download.assert_not_called()
        manifest = read_manifest(self.folder)
        self.assertEqual([item["url"] for item in manifest["photos"]], self.record["cian_photo_urls"])
        self.assertEqual([(self.folder / p["file"]).read_bytes() for p in manifest["photos"]],
                         originals[1:] + originals[:1])
        self.assertEqual((self.folder / "history/previous-photo-01.webp").read_bytes(), originals[0])
        self.assertEqual(manifest["current_snapshot"], "history/price.png")
        self.assertEqual((self.folder / "screenshot.png").read_bytes(), b"png")

    def test_missing_and_empty_files_are_repaired_even_if_index_is_unchanged(self):
        with patch.object(media, "_download", side_effect=[picture("blue") for _ in range(3)]):
            self.capture()
        (self.folder / "photo-01.webp").write_bytes(b"")
        (self.folder / "photo-03.webp").unlink()
        with patch.object(media, "_download", side_effect=[picture("green"), picture("blue")]) as download:
            self.assertTrue(self.capture())
            self.assertEqual([call.args[1] for call in download.call_args_list], self.urls[::2])
        self.assertTrue(read_manifest(self.folder)["photos_complete"])

    def test_invalid_cached_path_or_other_listing_cannot_supply_a_photo(self):
        self.record["cian_photo_urls"] = self.urls[:1]
        self.folder.mkdir(parents=True)
        (self.folder.parent / "other.webp").write_bytes(b"other")
        for identifier, name in (("123", "../other.webp"), ("321", "photo-01.webp")):
            write_manifest(self.folder, "cian", identifier, photos=[dict(file=name, url=self.urls[0])])
            with patch.object(media, "_download", return_value=picture("red")) as download:
                self.assertTrue(self.capture())
                download.assert_called_once()

    def test_moved_browser_page_discarded_before_publication(self):
        def navigate(*args):
            self.page.url = self.record["url"].replace("/123/", "/456/")
            return picture("red")

        with patch.object(media, "_download", side_effect=navigate) as download:
            with self.assertRaisesRegex(media.MediaError, "Страница изменилась"):
                self.capture()
            download.assert_called_once()
        self.assertFalse(list(self.folder.glob("photo-*.webp")))

    def test_manifest_error_does_not_hide_pause(self):
        with patch.object(media, "_download", side_effect=[picture("red"), NetworkPause("Minecraft")]), \
                patch.object(media, "write_manifest", side_effect=PermissionError("locked")):
            with self.assertRaisesRegex(NetworkPause, "Minecraft"):
                self.capture()

    def test_bad_image_does_not_abort_remaining_downloads(self):
        open_image = Image.open
        with patch.object(media, "_download", side_effect=[picture("red"), picture("green"), picture("blue")]), \
                patch.object(Image, "open", side_effect=[Image.DecompressionBombError("too large"),
                             open_image(picture("green")), open_image(picture("blue"))]):
            with self.assertRaisesRegex(media.MediaError, "№ 1"):
                self.capture()
        manifest = read_manifest(self.folder)
        self.assertEqual([p["url"] for p in manifest["photos"]], self.urls[1:])
        self.assertIn("DecompressionBombError", manifest["photo_errors"][0]["reason"])
        self.assertFalse(manifest["photos_complete"])

    def test_interrupted_publication_never_labels_new_bytes_with_previous_url(self):
        self.record["cian_photo_urls"] = self.urls[:1]
        with patch.object(media, "_download", return_value=picture("red")):
            self.capture()
        self.record["cian_photo_urls"] = self.urls[1:2]
        def lock_final_manifest(*args, **kwargs):
            if kwargs["photos_complete"]:
                raise PermissionError("locked")
            return write_manifest(*args, **kwargs)

        with patch.object(media, "_download", return_value=picture("green")), \
                patch.object(media, "write_manifest", side_effect=lock_final_manifest):
            with self.assertRaisesRegex(media.MediaError, "locked"):
                self.capture()
        self.assertFalse(read_manifest(self.folder)["photos_complete"])
        self.assertFalse(read_manifest(self.folder)["photos"])
        self.record["cian_photo_urls"] = self.urls[:1]
        with patch.object(media, "_download", return_value=picture("red")) as download:
            self.assertTrue(self.capture())
            download.assert_called_once()

    def test_ru09_reorders_original_and_thumbnail_without_download(self):
        archive = media.MediaArchive(self.root, None, None, ())
        folder = listing_folder(self.root, "ru09", "123")
        urls = ["https://www.tomsk.ru09.ru/photo1.jpg", "https://www.tomsk.ru09.ru/photo2.jpg"]
        write_manifest(folder, "ru09", "123", photos=[
            dict(file="photo-01.webp", url=urls[0]),
            dict(file="photo-02.webp", url=urls[1].replace("photo", "thumb_photo"),
                 original_url=urls[1], fallback="thumbnail_after_original_404")])
        (folder / "photo-01.webp").write_bytes(b"original")
        (folder / "photo-02.webp").write_bytes(b"thumbnail")
        with patch.object(archive, "_load_card", return_value=""), \
                patch.object(media, "_photo_urls", return_value=urls[::-1]), \
                patch.object(media, "_save_screenshot", side_effect=lambda _, p: p.write_bytes(b"png")), \
                patch.object(media, "_download") as download:
            self.assertTrue(archive.capture(ru09.new_record("123")))
            download.assert_not_called()
        self.assertEqual((folder / "photo-01.webp").read_bytes(), b"thumbnail")
        self.assertEqual((folder / "photo-02.webp").read_bytes(), b"original")
        self.assertEqual(read_manifest(folder)["photos"][0]["original_url"], urls[1])

    def test_ru09_changed_gallery_same_price_keeps_screenshot_and_fetches_one_new_file(self):
        prefix = "/img/tomsk/realty/1/23/123/"
        html = (Path(__file__).parent / "fixtures/ru09_detail.html").read_text(encoding="utf-8")
        gallery = ('<div id="realty_gallery_images"><div class="realty_detail_price">1 руб.</div>'
                   f'<div class="realty_detail_photo_div"><img src="{prefix}thumb_new.jpg"></div>'
                   f'<div class="realty_detail_photo_div"><img src="{prefix}thumb_first.jpg"></div></div>')
        html = html.replace("<body>", "<body>" + gallery)
        record = ru09._read_card(ru09.new_record("123", "rent"), html)
        self.assertEqual(record["price"], 1200)
        with patch.object(ru09, "etree", None):
            fallback = ru09._read_card(ru09.new_record("123", "rent"), html)
        self.assertEqual(record["_ru09_gallery"], fallback["_ru09_gallery"])
        version = record["checked_at"], 7
        folder = listing_folder(self.root, "ru09", "123")
        screen = self.root / "source.png"
        screen.write_bytes(b"same price")
        store_screenshot(folder, screen, media._screenshot_name(folder, record, version), "ru09", record,
                         format_name="ru09-card-v2", price_version=version)
        first = ru09.RU09_HOST + prefix + "first.jpg"
        write_manifest(folder, "ru09", "123", photos_complete=True,
                       photos=[dict(file="photo-01.webp", url=first)])
        (folder / "photo-01.webp").write_bytes(b"first")
        with patch("playwright.sync_api.sync_playwright") as driver, media.open_archive(self.root) as archive, \
                patch.object(media, "_download", return_value=picture("yellow")) as download:
            self.assertTrue(archive.capture(record, price_version=version))
            self.assertFalse(archive.capture(record, price_version=version))
            download.assert_called_once_with(archive.session, ru09.RU09_HOST + prefix + "new.jpg", record["url"])
            driver.assert_not_called()
        self.assertEqual((folder / "photo-02.webp").read_bytes(), b"first")
        self.assertEqual((folder / "screenshot.png").read_bytes(), b"same price")
        self.assertEqual(len(read_manifest(folder)["screenshots"]), 1)

    def test_ru09_does_not_use_foreign_or_unrecognized_gallery_links(self):
        record = ru09.new_record("123")
        record["_ru09_gallery"] = ["https://example.test/img/tomsk/realty/123/foreign.jpg",
                                   "/img/tomsk/realty/456/other.jpg", "/realty?id=0", "https://[bad", ""]
        self.assertEqual(media._record_photo_urls(record), [])
        record["_ru09_gallery"] = ["/img/tomsk/realty/1/23/123/thumb_first.jpg", ""]
        self.assertEqual(media._record_photo_urls(record), [])
