"""Временные папки и синтетические данные, без рабочих фотографий и площадок."""
from datetime import datetime
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
import time
import unittest
from unittest.mock import patch

from PIL import Image

from rema_parser import (archive_audit,archive_storage,collection_resources,market_health,
                         property_insights,recovery,runner,verified_backup)
from rema_parser.collection_progress import write_json_atomic
from rema_parser.media_store import publish_file
from rema_parser.records import TOMSK_TIMEZONE


class ReliabilityTests(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.enterContext(patch.dict(os.environ,REMA_BACKUP_DIR="",LOCALAPPDATA=str(self.home/"profile"),
                                      REMA_LOG_DIR="logs",REMA_DAILY_BACKUP="1"))
        self.logs = self.home/"logs"
        self.catalog = self.logs/"market/media-audit.json"
        self.media = self.home/"media"

    def test_denied_existing_directory_falls_back_to_profile_without_outside_changes(self):
        first = self.home/"backup/daily"
        first.mkdir(parents=True)
        second = self.home/"config/daily-backups"
        second.mkdir(parents=True)
        original = Path.rename
        def restricted(path,to):
            if to.parent in (first,second):
                raise PermissionError(13,"denied")
            return original(path,to)
        with patch.object(Path,"rename",restricted):
            folder = verified_backup.service_directory(self.home)
            self.assertEqual(folder.parent,self.home/"profile")
            self.assertFalse(any(folder.iterdir()))
            self.assertFalse(any(first.iterdir()))
            self.assertFalse(any(second.iterdir()))
        now = datetime.now(TOMSK_TIMEZONE)
        file = folder/f"rema_{now:%Y-%m-%d}.dump"
        file.write_bytes(b"sample")
        write_json_atomic(file.with_suffix(".verified.json"),
            dict(size=6,mtime=file.stat().st_mtime_ns,listings=1,prices=1,day=now.date().isoformat()))
        self.assertEqual(market_health._backup(self.home,now,())[0],"ok")

    def test_explicit_folder_never_falls_back(self):
        with patch.dict(os.environ,REMA_BACKUP_DIR=str(self.home/"named")), \
                patch.object(verified_backup,"_probe_directory",side_effect=PermissionError) as probe:
            with self.assertRaises(PermissionError):
                verified_backup.service_directory(self.home)
            probe.assert_called_once_with(self.home/"named")

    def test_service_private_fallback_separate_from_shared_log_directory(self):
        state = self.home/"logs/desktop"
        state.mkdir(parents=True)
        shared = self.home/"shared"
        with patch.dict(os.environ,LOCALAPPDATA="",REMA_SERVICE_ROOT=str(self.home),REMA_LOG_DIR=str(shared)), \
                patch.object(verified_backup,"_probe_directory",side_effect=[PermissionError(),None]):
            self.assertEqual(verified_backup.service_directory(self.home),state/"daily-backups")
        self.assertFalse(shared.exists())

    def test_corrupt_backup_marker_rechecked(self):
        now = datetime.now(TOMSK_TIMEZONE)
        name = self.home/f"rema_{now:%Y-%m-%d}.dump"
        name.write_bytes(b"dump")
        write_json_atomic(name.with_suffix(".verified.json"), dict(size=4,mtime=name.stat().st_mtime_ns))
        with patch.object(verified_backup,"pg_bin",return_value=self.home), \
                patch.object(verified_backup,"_database_size",return_value=0), \
                patch.object(verified_backup,"verify",return_value=dict(listings=2,prices=4)) as verify, \
                patch.object(verified_backup,"_run") as run:
            verified_backup.daily({},self.home,now=now)
            self.assertEqual(verified_backup.daily({},self.home,now=now)["prices"],4)
            self.assertEqual(verify.call_count,1)
            run.assert_not_called()

    def test_crashed_repeat_returns_after_lease_and_respects_pause_and_lock(self):
        record = self.logs/"ru09-recovery.json"
        write_json_atomic(record,dict(due=1,attempt=2))
        with patch.object(time,"time",return_value=1000):
            first = recovery.take_due(self.home,{"ru09":1})
            self.assertFalse(recovery.pending(self.home))
            deadline = 1000+recovery.LEASE_SECONDS
            self.assertEqual(recovery.pending(self.home,include_reserved=True),{"ru09":deadline})
            self.assertIsNone(recovery.take_due(self.home,{"ru09":1}))
            write_json_atomic(self.logs/"ru09-pause.json",dict(until=deadline+200))
        with patch.object(time,"time",return_value=deadline):
            self.assertEqual(recovery.pending(self.home),{"ru09":deadline+200})
            self.assertIsNone(recovery.take_due(self.home,{"ru09":1}))
        with patch.object(time,"time",return_value=deadline+201):
            with runner.reserve_sources(self.logs,["ru09"]):
                self.assertIsNone(recovery.take_due(self.home,{"ru09":1}))
            second = recovery.take_due(self.home,recovery.pending(self.home))
            self.assertNotEqual(first["id"],second["id"])
            self.assertEqual(json.loads(record.read_text())["attempt"],2)
            recovery.record_result(self.home,"ru09")
            self.assertFalse(recovery.pending(self.home,include_reserved=True))

    def test_constrained_resource_allocation(self):
        low = collection_resources.choose(8,3,8,1000)
        self.assertTrue(low.defer_ai)
        self.assertEqual((low.threads,low.browsers,low.background),(1,1,0))
        mid = collection_resources.choose(8,3,8,3500)
        self.assertEqual((mid.threads,mid.browsers),(2,2))
        rich = collection_resources.choose(2,1,16,13000)
        self.assertEqual((rich.threads,rich.browsers),(2,1))
        self.assertGreater(rich.background,mid.background)

    def test_service_dispatch_adapts_without_raising_site_concurrency(self):
        from rema_parser import cli
        args = cli.parse_args(["--service","--no-geocode"])
        args.log = str(self.logs/"cycle.log")
        observed = []
        def collect(source,opts,*_):
            observed.append((source,opts.threads,opts.media_workers))
            return 0
        def enrich(config,limit,**flags):
            self.assertEqual(len(observed),len(args.sources))
            self.assertEqual(limit,1)
            return 0
        with patch.object(cli,"PROJECT_ROOT",self.home), patch.object(cli,"_collect",side_effect=collect), \
                patch.object(cli,"_enrich_descriptions",side_effect=enrich) as worker, \
                patch.object(cli,"_deduplicate",return_value=0), \
                patch.object(collection_resources,"free_memory_mib",return_value=512), \
                patch.object(archive_audit,"prefetch") as audit:
            self.assertEqual(cli._main(args),0)
            worker.assert_called_once()
            audit.assert_not_called()
        self.assertTrue(all((threads,media)==(1,1) for _,threads,media in observed))
        self.assertTrue((self.logs/"market/resource-plan.json").is_file())

    def test_reason_only_and_reset_on_write(self):
        directory = self.logs/"market"
        market_health.record_updates(directory,"cian",3,"проверка доступа <private>",{})
        market_health.record_updates(directory,"cian",3,"проверка доступа <private>",{})
        page = market_health.render(None,directory,root=self.home)
        self.assertIn("циклов без записи 2",page)
        self.assertIn("подтверждение входа",page)
        self.assertNotIn("private",(directory/"cian-updates.json").read_text())
        market_health.record_updates(directory,"cian",0,"",dict(updated=3,inserted=1))
        page = market_health.render(None,directory,root=self.home)
        self.assertIn("записано 4",page)
        self.assertNotIn("циклов без записи",page)

    def test_cache_excludes_raw_description_invalidates_on_fields_and_does_not_share_mutations(self):
        class Cursor:
            def execute(self,*args):
                pass
            def __iter__(self):
                return iter([dict(id_supply=i,description_text="Есть отопление. PRIVATE",renovation=None)
                             for i in [1,2]])
        rows = [dict(id=i,area=100,title="PRIVATE") for i in [1,2]]
        with patch.object(property_insights,"_describe",wraps=property_insights._describe) as describe:
            property_insights.attach(Cursor(),rows,cache_dir=self.home)
            self.assertEqual(describe.call_count,1)
            rows[0]["_observations"]["gates"].append(("фото",True))
            self.assertNotIn("gates",rows[1]["_observations"])
            self.assertNotIn("PRIVATE",(self.home/"description-signals.json").read_text())
            property_insights.attach(Cursor(),rows,cache_dir=self.home)
            self.assertEqual(describe.call_count,1)
            rows[0]["area"] = 110
            property_insights.attach(Cursor(),rows,cache_dir=self.home)
            self.assertEqual(describe.call_count,2)

    def photos(self):
        pair = [self.media/f"ru09/{num}/{num}/photo-01.webp" for num in (11,12)]
        for path in pair:
            path.parent.mkdir(parents=True)
            Image.new("RGB",(150,100),"navy").save(path)
        return pair

    def test_prefetch_skips_redecode_and_checks_pending_stamps(self):
        one,two = self.photos()
        with patch.object(archive_audit,"image_info",wraps=archive_audit.image_info) as analyze:
            first = archive_audit.inventory(self.media,self.catalog,limit=1)
            self.assertEqual(first["pending"],1)
            cancelled = Event()
            cancelled.set()
            self.assertEqual(archive_audit.prefetch(self.media,self.catalog,10,cancelled),0)
            self.assertEqual(archive_audit.prefetch(self.media,self.catalog,10,Event()),1)
            self.assertEqual(archive_audit.inventory(self.media,self.catalog)["inspected"],0)
            self.assertEqual(analyze.call_count,1)
            wait = self.media/first["waiting"][0]
            wait.write_bytes(b"broken")
            self.assertEqual(archive_audit.inventory(self.media,self.catalog)["broken"],first["waiting"])

    def test_identical_files_only_atomic_preview_and_gallery_replacement(self):
        one,two = self.photos()
        audit = archive_audit.inventory(self.media,self.catalog)
        self.assertEqual(archive_storage.compact(self.media,audit)["count"],1)
        self.assertFalse(one.samefile(two))
        original = one.read_bytes()
        # Windows AppContainer и некоторые файловые системы запрещают ссылки.
        probe = two.with_name(".test-link")
        try:
            probe.hardlink_to(one)
        except PermissionError:
            report = archive_storage.compact(self.media,audit,apply=True)
            self.assertEqual((report["count"],report["errors"]),(0,1))
            self.assertFalse(one.samefile(two))
            self.assertEqual((one.read_bytes(),two.read_bytes()),(original,original))
            return
        probe.unlink()
        result = archive_storage.compact(self.media,audit,apply=True)
        self.assertEqual(result["count"],1)
        self.assertTrue(one.samefile(two))
        self.assertEqual(archive_storage.compact(self.media,audit,apply=True)["count"],0)
        self.assertEqual(archive_audit.inventory(self.media,self.catalog)["duplicate_bytes"],0)
        # Архив обновляет имя атомарно, второй объект остаётся прежним.
        new = self.home/"new.webp"
        Image.new("RGB",(150,100),"green").save(new)
        publish_file(new,one)
        self.assertNotEqual(one.read_bytes(),original)
        self.assertEqual(two.read_bytes(),original)
        self.assertEqual(archive_storage.compact(self.media,audit,apply=True)["count"],0)

    def test_no_backup_history_path_or_tampered_index(self):
        one,two = self.photos()
        audit = archive_audit.inventory(self.media,self.catalog)
        for rel in ("../photo-01.webp","ru09/11/11/history/photo-01.webp","avito/12/../photo-01.webp",
                    "ru09/15/12/photo-01.webp","ru09/11/11/screenshot.png"):
            self.assertIsNone(archive_storage._photo(self.media,rel))
        for value in audit["index"].values():
            value[2] = "unverified"
        self.assertEqual(archive_storage.compact(self.media,audit,apply=True)["count"],0)
        self.assertFalse(one.samefile(two))
