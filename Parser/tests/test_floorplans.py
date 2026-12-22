"""Локальные проверки на синтетической схеме. Обращений к модели нет."""
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import MagicMock, patch

from PIL import Image, ImageDraw

from rema_parser import archive_audit, floorplans, vision
from rema_parser.media_store import listing_folder
from tests.test_vision_cache import image_file, reply
from tests import test_parser as helpers


def gallery(root):
    for i in (1, 2, 3):
        image_file(root, i)
    path = listing_folder(root, "ru09", "123")/"photo-09.webp"
    image = Image.new("RGBA", (640, 480), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    draw.rectangle((50, 80, 600, 400), outline="black", width=9)
    draw.line((350, 80, 350, 400), fill="black", width=8)
    image.save(path, format="WEBP", lossless=True)
    return path


def plan(**overrides):
    return dict({"photo": 3, "confidence": 92, "floor": 2, "floors_total": 5,
                 "area_m2": 57.5, "rooms": [{"area_m2": 20, "length_m": 5, "width_m": 4},
                                             {"area_m2": 13.4}]}, **overrides)


class FloorplanTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()

    def test_selects_late_drawing_preserving_image_limit_and_original_number(self):
        path = gallery(self.root)
        path.with_name("photo-11.webp").write_bytes(path.read_bytes())
        files = vision._photo_set(self.root, "Ру09", "123")
        self.assertEqual([x[0] for x in files], [1, 2, 3, 9])
        images = vision._images(self.root, "Ру09", "123", files)
        self.assertEqual(list(images), [1, 2, 9])
        answer = reply({"plan": plan(unknown="secret"),
                        "gates": {"photo": 1, "confidence": 90, "value": True}})
        with patch.object(vision, "_post", return_value=answer) as local:
            data = vision._infer(None, "local", "model", images)
        local.assert_called_once()
        body = local.call_args.args[2]
        self.assertEqual(len(body["messages"][0]["images"]), 3)
        self.assertEqual(body["format"]["properties"]["plan"]["properties"]["photo"]["maximum"], 3)
        self.assertNotIn(str(path), json.dumps(body))
        self.assertEqual(data["plan"], plan(photo=9))
        self.assertEqual(data["gates"]["photo"], 1)

    def test_without_drawing_keeps_the_three_first_valid_photos(self):
        for i in (1, 2, 4, 5, 6, 10):
            image_file(self.root, i)
        files = vision._photo_set(self.root, "Ру09", "123")
        self.assertEqual(list(vision._images(self.root, "Ру09", "123", files)), [1, 2, 4])

    def test_rejects_missing_signature_unknown_index_and_low_confidence(self):
        for value in (None, [], {}, {"photo": 1, "confidence": 90}, plan(confidence=79),
                      plan(confidence=101), plan(photo=0), plan(photo=4), plan(photo=True),
                      plan(photo="1"), plan(confidence=True)):
            self.assertIsNone(floorplans.validated(value, [1, 2, 9]), value)

    def test_filters_numbers_and_never_completes_partial_dimensions(self):
        proposal = plan(area_m2=float("nan"), floor=12, floors_total=5, rooms=[
            {"length_m": 90}, {"area_m2": "55", "width_m": 7}, {"area_m2": True},
            {"area_m2": -7}, {"length_m": float("inf"), "width_m": 2}, {"area_m2": 7.3, "name": "secret"},
            {"length_m": 4, "width_m": 3}, {"length_m": 5, "width_m": 5, "area_m2": 90}])
        valid = floorplans.validated(proposal, [2, 7, 9])
        self.assertEqual(valid, {"photo": 9, "confidence": 92,
                                  "rooms": [{"area_m2": 7.3}, {"length_m": 4, "width_m": 3}, {"area_m2": 90}]})
        for rooms in ([{"area_m2": 50}, {"area_m2": 40}], [{"area_m2": 1}]*21, "bad"):
            self.assertNotIn("rooms", floorplans.validated(plan(rooms=rooms), [1, 2, 9]))

    def test_rendered_plan_is_separate_and_disappears_after_gallery_change(self):
        path = gallery(self.root)
        files = vision._photo_set(self.root, "Ру09", "123")
        cursor = MagicMock()
        cursor.fetchone.return_value = {"installed": True}
        cursor.__iter__.return_value = [dict(id_supply=10, fingerprint=[vision.VERSION, files],
                                             model="test", features={"plan": plan(photo=9)})]
        row = dict(id=10, site="Ру09", ext="123", area=130, floor=8, floors_total=10)
        vision.attach(cursor, [row])
        self.assertEqual(row["vision"]["features"], {})
        self.assertEqual(row["vision"]["plan"]["photo"], 9)
        audit = archive_audit.inventory(self.root, self.root/"audit.json")
        current = row.copy()
        vision.validate([current], audit)
        self.assertIn("vision", current)
        path.unlink()
        vision.validate([row], archive_audit.inventory(self.root, self.root/"audit.json"))
        self.assertNotIn("vision", row)
        self.assertEqual((row["area"], row["floor"], row["floors_total"]), (130, 8, 10))


@unittest.skipUnless(os.getenv("REMA_TEST_DSN"), "Требуется изолированная PostgreSQL")
class FloorplanDBTests(unittest.TestCase):
    setUp = helpers.DatabaseTests.setUp
    tearDown = helpers.DatabaseTests.tearDown
    scalar = helpers.DatabaseTests.scalar

    def test_saved_plan_never_overwrites_known_area_and_invalidates_on_later_photo(self):
        from psycopg2.extras import RealDictCursor
        root = Path(self.enterContext(TemporaryDirectory())).resolve()
        gallery(root)
        self.writer.save(helpers.record("123", area_raw="125", floor=8))
        self.writer.commit()
        config = {"dsn":os.environ["REMA_TEST_DSN"], "options":f"-c search_path={self.schema_name}"}
        with patch.dict(os.environ, REMA_VISION_MODEL="test", REMA_VISION_URL="http://127.0.0.1:11434"), \
                patch.object(vision, "_check_model"), \
                patch.object(vision, "_post", return_value=reply({"plan":plan()})) as chat:
            self.assertEqual(vision.process(config, root), 0)
            self.assertEqual(vision.process(config, root), 0)
            chat.assert_called_once()
            with self.admin.cursor(cursor_factory=RealDictCursor) as cur:
                cur.execute("SELECT id_supply AS id,external_obj_id AS ext,'Ру09' AS site FROM market_supply")
                rows = cur.fetchall()
                vision.attach(cur, rows)
            self.assertEqual(rows[0]["vision"]["plan"], plan(photo=9))
            self.assertEqual(self.scalar("SELECT total_area FROM object_profile"), 125)
            self.assertEqual(self.scalar("SELECT floor_number FROM market_supply"), 8)
            image_file(root, 10)
            self.assertEqual(vision.process(config, root), 0)
            self.assertEqual(chat.call_count, 2)
