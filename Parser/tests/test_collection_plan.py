"""Приоритеты очереди, подтверждение изменений и оценка времени без сети и БД."""
from datetime import datetime
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from rema_parser import avito, cian_public, collection_plan, ru09
from rema_parser.collection_plan import Plan, Signals
from rema_parser.collection_progress import ServiceProgress, collection_sections
from rema_parser.records import VIEW_COMMERCIAL, VIEW_LAND


def options(**values):
    return SimpleNamespace(**dict(dict(
        sources=["ru09", "cian", "avito"], full=True, operation="both", property_type="both",
        media_dir=None, ids=None, pages=None, limit=None, no_removal_check=False,
        no_details=False, threads=1), **values))


class PlanTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.config = dict(database="example", user="operator", password="do-not-persist")
        self.metrics = self.root/"quality-monitor.json"

    def state(self):
        return json.loads((self.root/"collection-plan.json").read_text(encoding="utf-8"))

    def test_largest_unverified_count_first_stable_ties_and_bad_metrics(self):
        data = {"Авито/rent/Земля": dict(count=100, fresh=30),
                "Циан/rent/Коммерческая": dict(count=20, fresh=0),
                "Ру09/sale/Земля": dict(count=40, fresh=50),
                "Ру09/rent/Земля": dict(count=500, fresh=-1),
                "Ру09/rent/Коммерческая": dict(count="1000", fresh=0)}
        self.metrics.write_text(json.dumps({"metrics":data}), encoding="utf-8")
        args = options()
        plan = args.collection_plan = Plan(self.root,args,self.config)
        self.assertEqual(plan.order,["avito","ru09","cian"])
        self.assertEqual(plan.urgency("ru09"),20)
        self.assertEqual(args.sources,["ru09","cian","avito"])
        plan.begin("avito")
        self.assertEqual(self.state()["steps"]["avito"]["stale"],70)
        progress = ServiceProgress(self.root/"resume.json","avito","scope")
        sections = list(collection_sections(args,progress))
        self.assertEqual(sections[0],("land","rent"))
        self.assertEqual(len(set(sections)),4)
        progress.next_section = "commercial/rent"
        resumed = collection_sections(args,progress)
        self.assertEqual(next(resumed),("commercial","rent"))
        self.assertEqual(progress.following_section,"land/sale")
        self.assertEqual(set(resumed),set(sections)-{("commercial","rent")})

    def test_progress_forecast_and_partial_run_do_not_learn_blocked_source(self):
        args = options(sources=["ru09"])
        clock = Mock(return_value=100)
        with patch.object(collection_plan,"time",SimpleNamespace(monotonic=clock)):
            plan = Plan(self.root,args,self.config)
            self.assertIsNone(self.state()["estimated_finish"])
            plan.begin("ru09")
            clock.return_value=118
            plan.progress(dict(object_view=VIEW_COMMERCIAL,operation_kind="rent"))
            running = self.state()["steps"]["ru09"]
            self.assertEqual((running["processed"],running["section"]),(1,[VIEW_COMMERCIAL,"rent"]))
            clock.return_value=140
            plan.end("ru09",True)
            clock.return_value=150
            plan.finish()
            self.assertEqual(self.state()["status"],"complete")
            again = Plan(self.root,args,self.config)
            state = self.state()
            eta = datetime.fromisoformat(state["estimated_finish"])
            self.assertEqual((eta-datetime.fromisoformat(state["updated"])).total_seconds(),50)
            again.begin("ru09")
            clock.return_value=160
            again.end("ru09",False,"пауза")
            self.assertIsNone(self.state()["estimated_finish"])
            again.finish()
            self.assertEqual((self.state()["status"],self.state()["blocked"]),("partial",["ru09"]))
            self.assertEqual(again.samples("ru09"),[40])
            self.assertNotIn(self.config["password"],again.history_path.read_text(encoding="utf-8"))
            Plan(self.root,args,dict(self.config,database="other"))
            self.assertIsNone(self.state()["estimated_finish"])

    def test_recent_median_history_only_and_corrupt_state(self):
        self.metrics.write_text("bad json", encoding="utf-8")
        (self.root/"collection-history.json").write_text("null",encoding="utf-8")
        plan=Plan(self.root,options(),self.config)
        self.assertEqual(plan.order,options().sources)
        plan.history["cian"]=[None,True,0,1,2,-1,"3",3,4,5,6,9999999]
        self.assertEqual(plan.samples("cian"),[2,3,4,5,6])
        plan.learn("cian",7.01)
        self.assertEqual(plan.history["cian"],[3,4,5,6,7.01])
        plan.finish()
        self.assertEqual(self.state()["status"],"partial")


class CatalogSignalsTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.path = self.root/"signals.json"

    def test_query_params_ignored_and_only_confirmed_observations_persist(self):
        def observe(signal, identifier, amount, query):
            signal.observe(identifier,"commercial",f"https://example.test/office?{query}",
                           amount,[None,f"https://example.test/photo?{query}"])
        first = Signals(self.path,"scope")
        observe(first,"1","Офис    1000 ₽","secret")
        first.confirm("1")
        observe(first,"2","Склад 1500 ₽","secret")
        first.finish()
        saved=self.path.read_text(encoding="utf-8")
        self.assertNotIn("secret",saved)
        self.assertNotIn("example.test",saved)
        self.assertNotIn("Офис",saved)
        second = Signals(self.path,"scope")
        self.assertEqual(set(second.before),{"1"})
        observe(second,"1","Офис 1000 ₽","rotated")
        self.assertFalse(second.changed)
        observe(second,"1","Офис 2000 ₽","rotated")
        self.assertEqual(second.changed,{"1"})
        second.finish()
        third = Signals(self.path,"scope")
        self.assertEqual(third.before,second.before)
        observe(third,"1","Офис 2000 ₽","rotated")
        third.confirm("1")
        third.finish()
        self.assertEqual(Signals(self.path,"scope").before,third.current)
        self.assertFalse(Signals(self.path,"other").before)

    def test_avito_and_cian_order_new_changed_then_stable(self):
        # Имитируем две выдачи. Перестановка действует внутри одной страницы.
        url = "https://www.avito.ru/tomsk/kommercheskaya_nedvizhimost"
        def avito_page(entries,signals):
            html = "".join(f'<div data-marker="item"><a data-marker="item-title" href="{url}/office_{i}">'
                           f'Офис</a><span data-marker="item-price">{value} ₽</span></div>' for i,value in entries)
            return list(avito._live_cards(Mock(return_value=(html,url)),url,1,active=active,signals=signals))

        def cian_page(entries,signals):
            html = "".join(f'<div data-name="CardComponent"><a href="/sale/commercial/{i}/">'
                           f'Офис {value} ₽</a></div>' for i,value in entries)
            return list(cian_public._search_cards(Mock(return_value=(html,cian_public.BASE)),
                        1,"sale","commercial",None,active=active,signals=signals))

        active = {"101","102","103"}
        for page in (avito_page,cian_page):
            with self.subTest(page=page.__name__):
                signals = Signals(self.path,page.__name__)
                for key,_ in page([(101,10),(102,20),(103,30)],signals):
                    signals.confirm(key)
                signals.finish()
                latest = Signals(self.path,page.__name__)
                found = page([(103,30),(102,25),(104,40),(101,10)],latest)
                self.assertEqual(latest.changed,{"102"})
                self.assertEqual([i for i,_ in found],["104","102","103","101"])

    def test_avito_changed_price_bypasses_resume_skip_for_that_card_only(self):
        url="https://www.avito.ru/tomsk/kommercheskaya_nedvizhimost"
        def listing(price):
            return "".join(f'<div data-marker="item"><a data-marker="item-title" href="{url}/office_{i}">'
                           f'Офис</a><span data-marker="item-price">{value} ₽</span></div>'
                           for i,value in ((101,1000),(102,price)))
        first=Signals(self.path,"scope")
        for key,_ in avito._live_cards(Mock(return_value=(listing(2000),url)),url,1,signals=first):
            first.confirm(key)
        first.finish()
        args=options(catalog_signals=Signals(self.path,"scope"))
        progress=ServiceProgress(self.root/"resume.json","avito","scope")
        progress.previous={"101":progress.started,"102":progress.started}
        load=Mock(side_effect=[(listing(2500),url),("test",url+"/office_102")])
        with patch.dict(os.environ,REMA_AVITO_SALE_URL=url,REMA_AVITO_SALE_HTML_DIR=""), \
                patch.object(avito,"_detail",return_value={"external_id":"102"}), \
                patch.object(avito.time,"sleep"):
            result=list(avito._records(load,args,"sale",progress=progress))
        self.assertEqual(result,[{"external_id":"102"}])
        self.assertEqual(progress.skipped,{"101"})
        self.assertEqual(load.call_count,2)

    def test_ru09_recent_changed_not_deferred_and_priority_objects_kept(self):
        signals=Signals(self.path,"scope")
        signals.before={"1":"a","2":"b","3":"c","4":"d"}
        args=options(property_type="commercial",operation="rent",catalog_signals=signals)
        args.collection_plan=Plan(self.root,args,{})
        cards={str(i):dict(signal=s) for i,s in enumerate(("a","b","new","d","e"),1)}
        db=Mock()
        db.active_external_ids.return_value={"1","2","3","4"}
        db.known_ids.return_value={k:True for k in db.active_external_ids.return_value}
        db.priority_ids.return_value={"2":True}
        with patch.object(ru09,"crawl_listing",return_value=(cards,True)), \
                patch.object(ru09,"_adaptive_details",return_value=[]) as details:
            list(ru09.collect(args,db,recent={"2","3","4"}))
        self.assertEqual(list(details.call_args.args[0]),["5","3","2","1"])
        self.assertEqual(signals.changed,{"3"})

    def test_ru09_section_order_respects_plan(self):
        args=options(catalog_signals=Signals(self.path,"scope"))
        args.collection_plan=Plan(self.root,args,{})
        args.collection_plan.metrics={"Ру09/sale/Земля":dict(count=20,fresh=0)}
        with patch.object(ru09,"crawl_listing",return_value=({},True)) as crawl, \
                patch.object(ru09,"_adaptive_details",return_value=[]):
            list(ru09.collect(args,None))
        self.assertEqual(crawl.call_count,4)
        self.assertEqual((crawl.call_args_list[0].args[2],crawl.call_args_list[0].kwargs["object_view"]),
                         ("sale",VIEW_LAND))
