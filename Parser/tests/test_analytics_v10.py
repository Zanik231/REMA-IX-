"""Аналитика по завершённым наблюдениям. Примеры не зависят от внешних площадок."""
from datetime import timedelta
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from rema_parser import drop_forecast, exposure, investment, market_analysis, valuation
from tests.test_investment import NOW, listing

DAY = timedelta(days=1)


class PairedIndexTests(unittest.TestCase):
    def compare(self, previous, current, *, bad=False):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            trends = root / "trends.json"
            market_analysis.daily_series(previous, NOW-DAY, trends)
            stamp = (NOW-DAY).date().isoformat()
            payload = json.dumps(dict(rows=previous,date=stamp))
            (root/(stamp+".html")).write_text("const data="+("oops" if bad else payload)+";",encoding="utf-8")
            series = market_analysis.daily_series(current,NOW,trends)
            return valuation.indices(series,NOW.date())["Коммерческая"]["sale"]["day"]

    def test_median_can_fall_while_no_common_offer_changes(self):
        same = [listing(i) for i in range(1,7)]
        result = self.compare(same, same+[listing(i,unit=20) for i in range(7,25)])
        self.assertEqual(result["change"],-80)
        self.assertEqual(result["paired"]["count"],6)
        self.assertEqual(result["paired"]["coverage"],25)
        self.assertEqual(result["paired"]["change"],0)

    def test_missing_legacy_purpose_and_changed_terms(self):
        old = [listing(i) for i in range(1,13)]
        current = [listing(i,unit=104) for i in range(1,13)]
        for row, changes in zip(current,[dict(basis="total"),dict(area=130),dict(ext="99"),
                                        dict(type="Офис"),dict(stale=True),dict(grp=8),dict(hours=170)]):
            row.update(changes)
        result = self.compare(old,current)
        self.assertEqual(result["paired"]["count"],5)
        self.assertEqual(result["paired"]["change"],4)
        current[-1]["price_issue"]="не подтверждена"
        self.assertIsNone(self.compare(old,current)["paired"]["change"])
        self.assertNotIn("paired",self.compare(old,current,bad=True))

    def test_median_of_returns_not_ratio_of_medians(self):
        before = [listing(i,unit=n) for i,n in enumerate([10,20,30,40,50],1)]
        after = [listing(i,unit=n) for i,n in enumerate([10,20,120,40,50],1)]
        v = self.compare(before,after)
        self.assertEqual(v["paired"]["change"],0)
        self.assertAlmostEqual(v["change"],33.33)

    def test_duplicated_group_gets_one_vote(self):
        rows = [listing(i,grp=2 if i==1 else i) for i in range(1,9)]
        self.assertEqual(self.compare(rows,rows)["paired"]["count"],7)


class ConflictTests(unittest.TestCase):
    def test_opposing_signals_do_not_earn_deal_tag(self):
        r = listing(reference=130, tags=["deal"], unit=100, area=100,
                    estimate=dict(mid=9700,premium=10,bargain=[10,20]))
        investment.enrich([r])
        self.assertEqual(r["valuation_conflict"],dict(near=9700,broad=13000,asking=10000))
        self.assertNotIn("deal",r["tags"])
        self.assertNotIn("bargain",r["estimate"])
        r.update(reference=110)
        investment.enrich([r])
        self.assertNotIn("valuation_conflict",r)
        self.assertNotIn("valuation_conflict",r["tags"])

    def test_both_cheap_and_both_expensive_do_not_conflict(self):
        for unit in (70,180):
            r=listing(reference=125,unit=unit)
            investment.enrich([r])
            self.assertNotIn("valuation_conflict",r)


class ExposureTests(unittest.TestCase):
    def test_overlap_pause_duplicate_removal_and_return(self):
        first=exposure.intervals(NOW,NOW+10*DAY,[(NOW+DAY,"removed"),(NOW+2*DAY,"removed"),
                                                 (NOW+4*DAY,"returned"),(NOW+9*DAY,"removed")])
        total=exposure.elapsed([*first,(NOW+8*DAY,NOW+13*DAY)])
        self.assertEqual(total["days"],10)
        self.assertEqual(total["pause"],3)
        self.assertEqual(total["intervals"],2)

    def test_archive_across_midnight_after_failed_report_and_no_duplicate(self):
        with TemporaryDirectory() as root:
            path=Path(root)/"f.json"
            r=listing(duration={"days":3})
            investment.evaluate_forecasts([r],NOW,path)
            events={"1":[(NOW+timedelta(hours=5,minutes=55),"removed")]}
            for _ in range(2):
                result=investment.evaluate_forecasts([],NOW+timedelta(hours=6,minutes=10),path,
                                                     removals=events)
                self.assertEqual(result["duration"],dict(count=1,error=3,coverage=None))
                self.assertEqual(result["durations"],0)
                self.assertEqual(result["pending"],0)
            self.assertEqual(json.loads(path.read_text())["scores"][0][0],NOW.date().isoformat())

    def test_legacy_prediction_with_only_the_day_and_last_removal(self):
        record = {"date": NOW.date().isoformat()}
        events = [(NOW+timedelta(hours=5), "removed")]
        self.assertEqual(exposure.first_event(events,record,NOW+DAY),(NOW.date(),"removed"))
        events.append((NOW+timedelta(hours=5,minutes=30), "returned"))
        self.assertIsNone(exposure.first_event(events,record,NOW+DAY))

    def test_recorded_removal_before_return_and_structural_break(self):
        with TemporaryDirectory() as root:
            path=Path(root)/"f.json"
            rows=[listing(i,duration={"days":12}) for i in range(1,3)]
            investment.evaluate_forecasts(rows,NOW,path)
            events={"1":[(NOW+3*DAY,"removed"),(NOW+5*DAY,"returned")],
                    "2":[(NOW+DAY,"reset"),(NOW+4*DAY,"removed")]}
            result=investment.evaluate_forecasts([],NOW+8*DAY,path,removals=events)
            self.assertEqual(result["duration"],dict(count=1,error=9,coverage=None))

    def test_snapshot_merges_predecessor_and_uses_earliest_confirmed_removal(self):
        class Cursor:
            calls = 0

            def execute(self, query, params):
                self.calls += 1
                if self.calls == 1:
                    self.result = [dict(id_supply=1,started=NOW-8*DAY,date_last=NOW,is_active=True,
                                        delisted_at=None,verification_status="found"),
                                   dict(id_supply=2,started=NOW-15*DAY,date_last=NOW-4*DAY,is_active=False,
                                        delisted_at=NOW-10*DAY,verification_status="removed_confirmed")]
                else:
                    self.result = [dict(id_supply=2,changed_at=NOW-9*DAY,transition="removed"),
                                   dict(id_supply=1,changed_at=NOW-5*DAY,transition="removed"),
                                   dict(id_supply=1,changed_at=NOW-3*DAY,transition="returned")]

            def __iter__(self):
                return iter(self.result)

        row = listing(days=8)
        events = exposure.attach(Cursor(), [row], {"changes": True}, NOW, {1:[2]})
        self.assertEqual(events["2"], [(NOW-10*DAY, "removed")])
        self.assertEqual(row["market_age"]["pause"], 4)
        self.assertEqual(row["market_age"]["editions"], 2)
        self.assertEqual(row["market_age"]["intervals"], 3)
        self.assertEqual(row["days"], 11)
        self.assertEqual(row["calendar_age"], 8)

    def test_repost_not_used_for_uninterrupted_duration(self):
        r=listing(market_age={"editions":2})
        self.assertTrue(valuation._interrupted(r))


class DropTests(unittest.TestCase):
    def test_forecast_uses_only_complete_windows_and_excludes_own_and_duplicate(self):
        rows = [listing(i) for i in range(1,32)]+[listing(32,grp=1)]
        state = {}
        for step in range(31):
            for i,r in enumerate(rows):
                if i < 30 and step >= (7,14,30)[i//10]:
                    r["unit"] = 95
            result = drop_forecast.follow(rows,NOW+step*DAY,state,{})
            if step<30:
                self.assertEqual(result["completed"],0)
                self.assertNotIn("drop_chance",rows[0])
        self.assertEqual(result["completed"],31)
        self.assertEqual(rows[30]["drop_chance"],dict(count=30,hits=[10,20,30],percent=[33.3,66.7,100]))
        self.assertEqual(rows[0]["drop_chance"]["hits"],[9,19,29])
        self.assertEqual(rows[0]["drop_chance"],rows[-1]["drop_chance"])
        again=drop_forecast.follow(rows,NOW+30*DAY,state,{})
        self.assertEqual(again,result)

    def test_older_quote_does_not_start_new_window_or_end_existing_too_soon(self):
        state={}
        drop_forecast.follow([listing(stamp=NOW.isoformat())],NOW,state,{})
        rows=[listing(i,stamp=NOW.isoformat(),hours=30) for i in [1,2]]
        drop_forecast.follow(rows,NOW+timedelta(hours=30),state,{})
        self.assertEqual(list(state["windows"]), ["1"])
        for r in rows:
            r["hours"]=37
        drop_forecast.follow(rows,NOW+timedelta(hours=37),state,{})
        self.assertFalse(state["windows"])

    def test_missing_observations_and_identity_changes_restart(self):
        state={}
        rows=[listing(i) for i in range(1,6)]
        drop_forecast.follow(rows,NOW,state,{})
        rows[0]["area"]=110
        rows[1]["period"]="month"
        rows[2]["price_issue"]="цена под вопросом"
        rows[3]["hours"]=100
        drop_forecast.follow(rows,NOW+DAY,state,{})
        self.assertEqual(set(state["windows"]),{"1","2","5"})
        self.assertEqual(state["windows"]["1"]["at"],(NOW+DAY).isoformat())
        self.assertEqual(state["windows"]["5"]["at"],NOW.isoformat())
        for step in range(3,31):
            drop_forecast.follow(rows,NOW+step*DAY,state,{})
        self.assertFalse(state["results"])

    def test_removal_waits_for_maturity_without_survivor_bias(self):
        state={}
        drop_forecast.follow([listing()],NOW,state,{})
        events={"1":[(NOW+DAY,"removed")]}
        drop_forecast.follow([],NOW+2*DAY,state,events)
        self.assertFalse(state["results"])
        drop_forecast.follow([],NOW+30*DAY,state,events)
        self.assertIsNone(state["results"]["1"]["drop"])

    def test_do_not_mix_prior_trajectory_or_sparse_segment(self):
        state={}
        rows=[listing(i) for i in range(1,31)]
        for step in range(31):
            drop_forecast.follow(rows,NOW+step*DAY,state,{})
        self.assertNotIn("drop_chance",rows[0])
        subjects=[listing(50),listing(51,price_path={"percent":1}),listing(52,area=501),
                  listing(53,days=180),listing(54,op="rent",period="month"),listing(55,town="Северск")]
        drop_forecast.follow(subjects,NOW+30*DAY,state,{})
        self.assertIn("drop_chance",subjects[0])
        self.assertFalse(any("drop_chance" in r for r in subjects[1:]))

class BrowserTests(unittest.TestCase):
    def test_daily_pairs_exposure_conflict_and_forecast(self):
        from playwright.sync_api import sync_playwright
        from tests.test_market_explorer import example
        html = example()
        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=True)
            page = browser.new_page(offline=True)
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.route("**/*", lambda route: route.fulfill(status=200,content_type="text/html; charset=utf-8",
                                                            body=html)
                       if route.request.url=="https://report.invalid/" else route.abort())
            try:
                page.goto("https://report.invalid/")
                score, reduced = page.evaluate("""()=>{
                  const r=data.rows[0];
                  data.indices[r.category].sale.day={change:-73.44,date:'2026-12-21',count:10,
                    paired:{count:10,change:0,current:93,coverage:10.8}};
                  drawIndices();
                  r.estimate.mid=12000000;
                  r.liquidity={score:70,days:20,count:10};
                  const score=opportunity(r).score;
                  r.exposure={drops:1,returns:1};
                  r.market_age={start:'01.12.2026',through:'22.12.2026',days:20,pause:1,intervals:2,editions:1};
                  r.peers=22;
                  r.valuation_conflict={asking:10000000,broad:6500000,near:12000000};
                  r.drop_chance={hits:[3,6,9],percent:[10,20,30],count:30};
                  openOffer(r);
                  return [score,opportunity(r).score]
                }""")
                self.assertLess(reduced,score)
                self.assertIn("Те же объекты · 0%",page.inner_text("#indices"))
                self.assertIn("охват 10,8%",page.inner_text("#indices"))
                text=page.inner_text("#detail")
                for label in ("Оценки расходятся","Баллы за цену","перерывы 1 дн.",
                              "Вероятность снижения цены","30 дн. · 9 из 30"):
                    self.assertIn(label,text)
                self.assertEqual(errors,[])
            finally:
                browser.close()
