"""Расписание, приоритеты, обезличивание и ограничения без сети и БД."""
from contextlib import nullcontext
from datetime import datetime
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from bs4 import BeautifulSoup
from rema_parser import avito, catalog_time, cian_network as network, cian_public, market_health, page_replay, ru09
from rema_parser.collection_plan import Signals
from rema_parser.collection_progress import RecentRu09, ServiceProgress
from rema_parser.records import TOMSK_TIMEZONE
from tests.test_collection_plan import options
from tests.test_price_terms import RU09_CARD, RU09_PRICE


class CollectionTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.folder = self.root / "logs" / "market"
        self.path = self.root / "logs" / "cian-pause.json"

    def test_limit_has_persistent_backoff_without_retry_header(self):
        with patch.object(network.time, "time", return_value=1000) as clock:
            for n, hours in enumerate((2, 4, 8, 12, 12), 1):
                self.assertEqual(network.save_retry_after(self.root, 0, limited=True), hours*3600)
                with self.assertRaisesRegex(network.NetworkPause, "HTTP 429") as error:
                    network.check_retry_after(self.root)
                self.assertTrue(error.exception.planned)
                clock.return_value += hours*3600
                state = network.check_retry_after(self.root)
                pacing = network.CianPacing(state)
                self.assertEqual(state["strikes"], min(4,n))
                self.assertEqual(pacing.interval, (6,8,10,12,12)[n-1])
                self.assertEqual(pacing.batch, (220,175,130,90,90)[n-1])
            clock.return_value += 48*3600
            self.assertEqual(network.CianPacing(state).interval, 0)
            self.assertEqual(network.save_retry_after(self.root, 95000, limited=True), 95000)
            self.assertEqual(network.save_retry_after(self.root, 60), 95000)

    def test_http429_stops_navigating_and_marks_health(self):
        page = Mock()
        page.goto.return_value = SimpleNamespace(status=429,headers={})
        with patch.object(cian_public, "PROJECT_ROOT", self.root):
            with self.assertRaisesRegex(cian_public.CianAccessError, "HTTP 429"):
                cian_public._navigate(page, cian_public.BASE, service=True)
        page.goto.assert_called_once()
        data = json.loads(self.path.read_text())
        self.assertEqual(data["strikes"], 1)
        message = "ограничение частоты (HTTP 429)"
        market_health.record_updates(self.folder, "cian", 3, message, {})
        output = market_health._sources(self.folder, ["Циан · "+message], {}, root=self.root)
        cian = next(item for item in output if item[0]=="Циан")
        self.assertIn("HTTP 429", cian[2])
        self.assertIn("повтор не раньше", cian[3])

    def test_batch_is_partial_and_does_not_load_next_card(self):
        pacing = network.CianPacing({})
        pacing.batch = 1
        args = options(property_type="commercial", operation="sale", service=True)
        links = [(str(i), cian_public.BASE+"sale/commercial/"+str(i)+"/") for i in (121,122)]
        load = Mock(return_value=("html", links[0][1]))
        page = SimpleNamespace(_rema_pacing=pacing)
        progress = ServiceProgress(self.root/"progress.json", "cian", "scope")
        with patch.object(cian_public,"open_browser",return_value=nullcontext((load,page))), \
             patch.object(cian_public,"_live_cards",return_value=links), \
             patch.object(cian_public,"detail",return_value={"external_id":"121"}), \
             patch.object(cian_public.time, "sleep"):
            gen = cian_public.collect_public(args, defer_screenshot=True, progress=progress)
            self.assertEqual(next(gen)["external_id"],"121")
            with self.assertRaisesRegex(network.NetworkPause, "порция") as exc:
                next(gen)
            self.assertTrue(exc.exception.planned)
            load.assert_called_once()

    def test_ru09_half_due_after_a_full_cycle_and_expiry_is_individual(self):
        args = options(ru09_recheck_hours=4, interval_minutes=120)
        signals = {str(i): "unchanged" for i in range(100)}
        with patch("rema_parser.collection_progress.time.time", return_value=1000) as clock:
            first = RecentRu09(self.root, args, {})
            first.saved.update(signals)
            first.signals = signals
            first.finish()
            clock.return_value += 7500
            second = RecentRu09(self.root, args, {})
            second.signals = signals
            skipped = set(second.take())
            second.balance(skipped, 100)
            self.assertEqual(len(skipped), 50)
            second.saved.update(signals.keys()-skipped)
            second.finish()
            clock.return_value += 7500
            third = RecentRu09(self.root, args, {})
            third.signals = signals
            deferred = set(third.take())
            third.balance(deferred, 100)
            self.assertEqual(deferred, signals.keys()-skipped)
            self.assertTrue(all(stamp == 8500 for stamp in third.carried.values()))

    def test_long_window_spreads_checks_across_six_cycles(self):
        args = options(ru09_recheck_hours=12, interval_minutes=120)
        signals = {str(i): "sig" for i in range(60)}
        with patch("rema_parser.collection_progress.time.time", return_value=1000) as clock:
            first = RecentRu09(self.root, args, {})
            first.saved.update(signals)
            first.signals = signals
            first.finish()
            covered = set()
            for step in range(6):
                clock.return_value += 7200
                run = RecentRu09(self.root, args, {})
                run.signals = signals
                skipped = set(run.take())
                run.balance(skipped, 60)
                run.saved.update(signals.keys()-skipped)
                self.assertEqual(len(run.saved),10)
                covered.update(run.saved)
                run.finish()
            self.assertEqual(covered,signals.keys())

    def test_unchanged_id_keeps_original_deadline(self):
        args = options(ru09_recheck_hours=12, interval_minutes=120)
        with patch("rema_parser.collection_progress.time.time", return_value=1000) as clock:
            first = RecentRu09(self.root, args, {})
            first.saved.update(("1","2"))
            first.signals = {"1":"sig"}
            first.finish()
            for step in (1,2,3,4,5):
                clock.return_value = 1000+7200*step
                run = RecentRu09(self.root, args, {})
                run.signals = {"1":"sig"}
                skipped = set(run.take())
                run.balance(skipped, 2)
                self.assertEqual(run.carried, {"1":1000})
                run.finish()
            clock.return_value += 7200
            self.assertFalse(RecentRu09(self.root, args, {}).previous)

    def test_signed_date_only_and_no_spurious_changes(self):
        now = datetime(2026,1,1,9,15,tzinfo=TOMSK_TIMEZONE)
        def date(label):
            html = '<div>10000 ₽ <time>'+label+'</time> 3 дня назад</div>'
            return catalog_time.catalog_info(BeautifulSoup(html, "html.parser").div, now)
        self.assertEqual(date("31 декабря в 23:00"),date("вчера, 23:00"))
        stamp, text = date("5 минут назад")
        self.assertEqual(stamp, int(now.timestamp())-300)
        self.assertEqual(text,"10000 ₽ 3 дня назад")
        self.assertEqual(date("сегодня в 27:00")[0],0)
        self.assertEqual(date("2030-01-01")[0],0)
        self.assertEqual(date("2026-01-01T02:10:00Z")[0],stamp)

    def test_cian_avito_new_first_then_recent_then_changed(self):
        entries = [(121,"сегодня"),(122,"позавчера"),(123,"вчера в 11:15"),(124,"")]
        url = "https://www.avito.ru/tomsk/kommercheskaya_nedvizhimost"
        def cards(site):
            if site == "avito":
                marker = 'data-marker="item"'
                link = 'data-marker="item-title" href="'+url+'/office_'
            else:
                marker = 'data-name="CardComponent"'
                link = 'href="/sale/commercial/'
            return "".join(f'<div {marker}><a {link}{i}/">1200 ₽</a><time>{label}</time></div>'
                           for i,label in entries)
        for site in ("cian","avito"):
            signals = Signals(self.folder/"signals.json", "scope")
            signals.before["121"] = "old"
            if site == "cian":
                result = cian_public._search_cards(Mock(return_value=(cards(site),cian_public.BASE)),1,
                                                   "sale","commercial",None,active={"121"},signals=signals)
            else:
                result = avito._live_cards(Mock(return_value=(cards(site),url)),url,1,active={"121"},signals=signals)
            self.assertEqual([i for i,_ in result],["123","122","124","121"])

    def test_ru09_catalog_dates_only_affect_order(self):
        cards = {"123":{}, "124":{}}
        html = "".join(f'<table class="realty"><tr><td><a href="/realty?subaction=detail&id={i}">15 ₽</a>'
                       f'<time>{date}</time></td></tr></table>' for i,date in ((123,"вчера"),(124,"сегодня")))
        ru09._catalog_signals(html, cards)
        self.assertEqual(cards["123"]["signal"],cards["124"]["signal"])
        self.assertLess(cards["123"]["published"],cards["124"]["published"])
        db = Mock()
        db.active_external_ids.return_value = set()
        args = options(property_type="commercial", operation="rent")
        with patch.object(ru09, "crawl_listing", return_value=(cards,True)), \
             patch.object(ru09,"_adaptive_details", return_value=[]) as details:
            list(ru09.collect(args,db))
        self.assertEqual(list(details.call_args.args[0]),["124","123"])

    def test_distinct_anonymous_controls_and_new_replay_without_code_change(self):
        samples = page_replay.Samples(self.folder, "ru09")
        with patch.object(page_replay, "build_id", return_value="v"):
            self.assertEqual(page_replay.replay(self.folder)["total"],0)
            for i, shape in enumerate(("546/2","546, корп. 7","546, стр. 4")):
                address = "ул. Секретная "+shape
                html = RU09_CARD.replace("Иркутский тракт 12",address)
                if i == 1:
                    html = html.replace(RU09_PRICE,"80000 руб.").replace("</table>",
                        '<tr class="realty_detail_attr"><td>Период оплаты</td><td>ежемесячно</td></tr></table>',1)
                row = ru09._read_card(ru09.new_record("123","rent"),html)
                samples.observe(html,"commercial","rent",row)
            self.assertEqual(samples.errors,0)
            cases = [p.read_text(encoding="utf-8") for p in samples.folder.glob("*.json")]
            self.assertEqual(len(cases),3)
            for hidden in ("Секретная","546","Иркутский","Ленина"):
                self.assertNotIn(hidden,"".join(cases))
            self.assertIn("period:conditions","".join(cases))
            report = page_replay.replay(self.folder)
            self.assertEqual((report["total"],report["regressions"]),(3,0))
            with patch.object(page_replay, "split_address",return_value=(None,None)):
                self.assertEqual(page_replay.replay(self.folder,force=True)["regressions"],3)
