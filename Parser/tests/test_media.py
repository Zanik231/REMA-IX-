import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import Mock, patch

from rema_parser import browser_window, media, ru09


class MediaTests(unittest.TestCase):
    def test_browser_screenshot_tracks_each_price_version_and_retries(self):
        for source in ("avito", "cian"):
            with self.subTest(source=source), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                record = dict(external_id="123", url="https://example.test/card/123", price=100)
                page = Mock(url=record["url"])
                def save(**options):
                    Path(options["path"]).write_bytes(str(record["price"]).encode())
                page.screenshot.side_effect = save
                observed = datetime(2026, 11, 26, tzinfo=timezone.utc)
                def capture(version):
                    return media.capture_browser_listing(page, root, source, record, (observed, version))
                self.assertTrue(capture(1))
                self.assertFalse(capture(1))
                record["price"] = 80
                page.screenshot.side_effect = OSError("disk busy")
                with self.assertRaises(media.MediaError):
                    capture(2)
                page.screenshot.side_effect = save
                self.assertTrue(capture(2))
                record["price"] = 100
                self.assertTrue(capture(3))
                self.assertEqual([p.read_bytes() for p in sorted(root.rglob("*.png"))],
                                 [b"100", b"80", b"100"])

    def test_native_toolbar_is_cropped_before_the_viewport(self):
        from PIL import Image, ImageDraw

        window = Image.new("RGB", (800, 600), "white")
        draw = ImageDraw.Draw(window)
        draw.rectangle((16, 88, 47, 95), fill=(239, 19, 183))
        draw.rectangle((48, 88, 79, 95), fill=(33, 218, 89))
        self.assertEqual(browser_window._viewport_boundary(window), 88)
        self.assertIsNone(browser_window._viewport_boundary(window.crop((0, 0, 800, 88))))

    def test_toolbar_marker_allows_color_changes_and_a_blended_edge(self):
        from PIL import Image, ImageDraw

        window = Image.new("RGB", (800, 280), "white")
        draw = ImageDraw.Draw(window)
        draw.rectangle((19, 93, 52, 104), fill=(231, 27, 177))
        draw.rectangle((53, 93, 55, 104), fill=(130, 115, 140))
        draw.rectangle((56, 93, 91, 104), fill=(42, 208, 99))
        with browser_window._crop_toolbar(window) as toolbar:
            self.assertEqual(toolbar.size, (800, 93))

    def test_print_screenshot_keeps_native_toolbar_and_full_card(self):
        from PIL import Image

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "screenshot.png"
            toolbar = Image.new("RGB", (900, 80), (40, 80, 160))
            card = Image.new("RGB", (900, 2100), (120, 180, 60))
            media._save_print_screenshot(card, toolbar, path)
            with Image.open(path) as image:
                self.assertEqual(image.mode, "RGB")
                self.assertLessEqual(image.width, 2480)
                self.assertLessEqual(image.height, 3508)
                self.assertEqual(image.getpixel((0, 0)), (40, 80, 160))
                self.assertEqual(image.getpixel((0, image.height - 1)), (120, 180, 60))
                self.assertAlmostEqual(image.info["dpi"][0], 300, delta=0.1)
                self.assertAlmostEqual(image.info["dpi"][1], 300, delta=0.1)

    def test_screenshot_backfill_replaces_legacy_viewport_in_bundle(self):
        from PIL import Image

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            archive = media.MediaArchive(root, None, None, ())
            record = ru09.new_record("5221668")
            path = root / "ru09" / "68" / "5221668" / "screenshot.png"
            path.parent.mkdir(parents=True)
            Image.new("RGB", (1024, 768)).save(path)

            def save_full_card(_, target):
                Image.new("RGB", (1500, 2100)).save(target, dpi=(300, 300))

            with patch.object(archive, "_load_card"), patch.object(
                    media, "_save_screenshot", side_effect=save_full_card):
                self.assertTrue(archive.capture_screenshot(record))
                self.assertFalse(archive.capture_screenshot(record))
            with Image.open(path) as image:
                self.assertEqual(image.size, (1500, 2100))

    def test_screenshot_backfill_reuses_complete_archive_and_resumes(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            archive = media.MediaArchive(root, None, None, ())
            done, pending = ru09.new_record("5221668"), ru09.new_record("5221669")
            existing = root / "ru09" / "68" / "5221668"
            existing.mkdir(parents=True)
            (existing / "screenshot.png").write_bytes(b"existing")
            with patch.object(archive, "_load_card") as load, patch.object(
                    media, "_save_screenshot", side_effect=lambda _, path: path.write_bytes(b"new")):
                self.assertFalse(archive.capture_screenshot(done))
                self.assertTrue(archive.capture_screenshot(pending))
                self.assertFalse(archive.capture_screenshot(pending))
            load.assert_called_once_with(pending, verify_price=False)
            self.assertEqual((root / "ru09" / "69" / "5221669.png").read_bytes(), b"new")

    def test_gallery_uses_first_ten_unique_originals_for_current_listing(self):
        record = ru09.new_record("5221668")
        prefix = "/img/tomsk/realty/5/22/5221668/"
        sources = ["https://example.org" + prefix + "thumb_wrong.png",
                   prefix.replace("5221668", "5221669") + "thumb_wrong.png",
                   prefix + "thumb_0.png"]
        sources.extend(prefix + f"thumb_{index}.png" for index in range(12))
        markup = "".join(f'<div class="realty_detail_photo_div"><img src="{src}"></div>'
                         for src in sources)
        html = (f'<img src="{prefix}thumb_outside.png">'
                f'<div id="realty_gallery_images">{markup}</div>')
        self.assertEqual(media._photo_urls(html, record["url"], record["external_id"]),
                         [ru09.RU09_HOST + prefix + f"{index}.png" for index in range(10)])

    def test_failed_capture_leaves_no_bundle_and_complete_capture_is_reused(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            archive = media.MediaArchive(root, None, None, ())
            record = ru09.new_record("5221668")
            parent = root / "ru09" / "68"

            def write_files(_record, staging, _screenshot, *, verify_price):
                (staging / "manifest.json").write_text("{}", encoding="utf-8")

            def fail_after_writing(record, staging, screenshot, *, verify_price):
                write_files(record, staging, screenshot, verify_price=verify_price)
                raise OSError("test failure")

            with patch.object(archive, "_capture_files", side_effect=fail_after_writing):
                with self.assertRaises(media.MediaError):
                    archive.capture(record)
            self.assertEqual(list(parent.iterdir()), [])

            with patch.object(archive, "_capture_files", side_effect=write_files) as capture:
                self.assertTrue(archive.capture(record))
                self.assertFalse(archive.capture(record))
                capture.assert_called_once()
            self.assertTrue((parent / "5221668" / "manifest.json").is_file())

    def test_price_screenshots_preserve_legacy_and_retry_missing_versions(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            archive = media.MediaArchive(root, None, None, ())
            record = ru09.new_record("5221668")
            folder = root / "ru09" / "68" / "5221668"
            folder.mkdir(parents=True)
            (folder / "manifest.json").write_text("{}", encoding="utf-8")
            original = folder / "screenshot.png"
            original.write_bytes(b"legacy")
            recorded_at = datetime(2026, 11, 23, tzinfo=timezone.utc)
            first = (recorded_at, 1)
            changed = (recorded_at, 2)
            reverted = (recorded_at, 3)

            def write(_, path):
                path.write_bytes(b"new")

            with patch.object(archive, "_load_card"), patch.object(
                    media, "_save_screenshot", side_effect=OSError("capture failed")) as save:
                with self.assertRaises(media.MediaError):
                    archive.capture(record, price_version=first)
                self.assertEqual(list(folder.glob("screenshot-price-*.png")), [])
                save.side_effect = write
                self.assertTrue(archive.capture(record, price_version=first))
                self.assertFalse(archive.capture(record, price_version=first))
                self.assertTrue(archive.capture(record, price_version=changed))
                self.assertTrue(archive.capture(record, price_version=reverted))

            self.assertEqual(original.read_bytes(), b"legacy")
            self.assertEqual(len(list(folder.glob("screenshot-price-*.png"))), 3)
            self.assertIsNone(media._screenshot_to_capture(folder))

    def test_capture_rejects_price_that_changed_before_browser_loaded_card(self):
        with tempfile.TemporaryDirectory() as directory:
            record = ru09.new_record("5221668", "rent")
            record.update(price=1200, price_basis="per_sqm", rent_period="year")
            ru09.finalize(record)
            page = Mock(url=record["url"])
            page.goto.return_value = Mock(ok=True, status=200)
            archive = media.MediaArchive(Path(directory), page, None, ())
            detail = {"page_state": "ok", "price": 1250, "price_basis": "per_sqm", "rent_period": "year"}
            recorded_at = datetime(2026, 11, 23, tzinfo=timezone.utc)

            with patch.object(ru09, "parse_detail_html", return_value=detail), patch.object(
                    media, "_save_screenshot") as save:
                with self.assertRaises(media.MediaError):
                    archive.capture(record, price_version=(recorded_at, 1))
                save.assert_not_called()
            self.assertEqual(list(Path(directory).rglob("*.png")), [])
