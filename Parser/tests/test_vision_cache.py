"""Никаких обращений к Ollama. Для интеграционных тестов нужна изолированная БД."""
import base64
from io import BytesIO
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import MagicMock, Mock, patch

from PIL import Image

from rema_parser import archive_audit, description_ai as ai, vision
from rema_parser.media_store import listing_folder
from tests import test_parser as helpers


def reply(values):
    return {"done": True, "message": {"content": json.dumps(values)}}


def image_file(root, number=1, ext="123"):
    folder = listing_folder(root, "ru09", ext)
    folder.mkdir(parents=True, exist_ok=True)
    file = folder / f"photo-{number:02}.webp"
    Image.new("RGB", (850,640), "orange").save(file, format="WEBP")
    return file


class VisionTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()

    def test_no_model_skips_all_work_and_remote_urls_are_rejected(self):
        with patch.dict(os.environ, REMA_VISION_MODEL=""), patch.object(vision, "_process") as worker:
            self.assertEqual(vision.process({}, self.root), 0)
            worker.assert_not_called()
        for url in ("http://10.0.0.2", "https://provider.test", "http://localhost@provider.test",
                    "http://127.0.0.1:11434/proxy", "http://user@localhost"):
            with patch.dict(os.environ, REMA_VISION_URL=url), self.assertRaises(ValueError):
                vision._endpoint("local")
        with patch.dict(os.environ, REMA_VISION_URL="http://localhost:12400"):
            self.assertEqual(vision._endpoint("local"), "http://127.0.0.1:12400")
            with self.assertRaises(ValueError):
                vision._endpoint("example:cloud")

    def test_local_api_never_follows_redirects_or_uses_remote_model(self):
        session = Mock()
        response = session.post.return_value
        response.status_code = 302
        with self.assertRaises(ValueError):
            vision._check_model(session, "http://127.0.0.1", "model")
        self.assertFalse(session.post.call_args.kwargs["allow_redirects"])
        response.status_code = 200
        for info in ({"capabilities": ["vision"], "remote_host":"external"}, {"capabilities":["completion"]}):
            response.json.return_value = info
            with self.assertRaises(ValueError):
                vision._check_model(session, "http://127.0.0.1", "model")

    def test_only_media_photos_are_encoded_and_numbers_are_preserved(self):
        path = image_file(self.root, 3)
        (path.parent / "screenshot.png").write_bytes(path.read_bytes())
        (path.parent / "photo-01.webp").write_bytes(b"corrupt")
        self.assertFalse(vision._photo_set(self.root,"Ру09","../123"))
        files = vision._photo_set(self.root,"Ру09","123")
        images = vision._images(self.root,"Ру09","123",files)
        self.assertEqual(list(images),[3])
        with Image.open(BytesIO(base64.b64decode(images[3]))) as pic:
            self.assertEqual(pic.format,"JPEG")
            self.assertLessEqual(max(pic.size),832)
        payload = reply({"shop_windows": {"value":True,"confidence":90,"photo":1},
                         "finish": {"value":"чистовая","confidence":80,"photo":2},
                         "gates": {"value":"yes","confidence":87,"photo":1},
                         "separate_entrance": {"value":False,"confidence":20,"photo":1},
                         "name":{"value":"PRIVATE","confidence":98,"photo":1}})
        with patch.object(vision,"_post",return_value=payload) as query:
            result = vision._infer(None, "local","model", images)
        self.assertEqual(result, {"shop_windows":{"value":True,"confidence":90,"photo":3}})
        self.assertNotIn(str(path),json.dumps(query.call_args.args[2]))

    def test_incomplete_response_not_saved(self):
        with patch.object(vision, "_post", return_value={"done":False}), self.assertRaises(ValueError):
            vision._infer(None,"local","model",{1:"abc"})

    def test_cache_isolation(self):
        params = ["local","m1","Офис. Мощность 12 кВт.",["floor","power_kw"]]
        key = ai._cache_key(*params)
        self.assertEqual(key,ai._cache_key(*params[:3],["power_kw","floor"]))
        for index, value in enumerate(["other","m2","Офис. Мощность 15 кВт.",["floor"]]):
            copy = params.copy()
            copy[index]=value
            self.assertNotEqual(key,ai._cache_key(*copy))
        with patch.object(ai,"CACHE_VERSION",99):
            self.assertNotEqual(key,ai._cache_key(*params))
        with patch.dict(os.environ, REMA_OLLAMA_REVISION="other-build"):
            self.assertNotEqual(key,ai._cache_key(*params))

    def test_partial_or_failed_recheck_not_cached(self):
        cursor = MagicMock()
        with patch.object(ai, "extract_with_recheck", return_value=({"floor": 2}, ValueError("partial"))):
            with self.assertRaises(ValueError):
                ai._cached_extraction(cursor,None,"local","model","Офис.",["floor"],60)
        self.assertEqual(cursor.execute.call_count,1)
        self.assertTrue(cursor.execute.call_args.args[0].startswith("SELECT"))


@unittest.skipUnless(os.getenv("REMA_TEST_DSN"), "Требуется изолированная PostgreSQL")
class VisionDBTests(unittest.TestCase):
    setUp = helpers.DatabaseTests.setUp
    tearDown = helpers.DatabaseTests.tearDown
    scalar = helpers.DatabaseTests.scalar

    def config(self):
        return {"dsn":os.environ["REMA_TEST_DSN"], "options":f"-c search_path={self.schema_name}"}

    def test_checked_facts_reused_across_connections_and_site_keeps_priority(self):
        text = "Этаж 2. Мощность 15 кВт."
        with patch.object(ai,"extract_with_recheck",return_value=({"floor":2, "power_kw":15},None)) as infer:
            for i in ("501","502"):
                self.writer.save(helpers.record(i,description=text,floor=1))
                self.writer.commit()
                self.assertEqual(ai.process_queue(self.config()),0)
        self.assertEqual(infer.call_count,1)
        self.assertEqual(self.scalar("SELECT count(*) FROM description_ai_cache"),1)
        self.assertEqual(self.scalar("SELECT count(*) FROM spec_building WHERE power_kwt=15"),2)
        self.assertEqual(self.scalar("SELECT count(*) FROM market_supply WHERE floor_number=1"),2)
        self.assertEqual(self.scalar("SELECT count(*) FROM listing_change WHERE kind='conflict'"),2)

    def test_photo_cache_limit_and_changed_media(self):
        from psycopg2.extras import RealDictCursor
        root = Path(self.enterContext(TemporaryDirectory())).resolve()
        for ext in ("123","124"):
            self.writer.save(helpers.record(ext))
            image_file(root, ext=ext)
        self.writer.commit()
        with patch.dict(os.environ,REMA_VISION_MODEL="local",REMA_VISION_URL="http://127.0.0.1:11434"), \
                patch.object(vision, "_check_model"), \
                patch.object(vision,"_infer",return_value={"gates":{"value":True,"confidence":95,"photo":1}}) as infer:
            self.assertEqual(vision.process(self.config(),root,limit=1),0)
            self.assertEqual(self.scalar("SELECT count(*) FROM listing_vision"),1)
            self.assertEqual(vision.process(self.config(),root,limit=3),0)
            self.assertEqual(vision.process(self.config(),root,limit=3),0)
            self.assertEqual(infer.call_count,2)
            with self.admin.cursor(cursor_factory=RealDictCursor) as cur:
                cur.execute("SELECT id_supply AS id,external_obj_id AS ext,'Ру09' AS site FROM market_supply ORDER BY id_supply")
                rows=cur.fetchall()
                vision.attach(cur,rows)
            self.assertEqual(rows[0]["vision"]["features"]["gates"]["confidence"],95)
            image_file(root,number=2,ext="123")
            audit=archive_audit.inventory(root,root/"manifest.json")
            vision.validate(rows,audit)
            self.assertNotIn("vision",rows[0])
            self.assertIn("vision",rows[1])
            self.assertEqual(vision.process(self.config(),root,limit=1),0)
            self.assertEqual(infer.call_count,3)
