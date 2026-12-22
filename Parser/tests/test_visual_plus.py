"""Автономные проверки OCR, интерьеров, заключений и смыслового поиска."""
import json
from pathlib import Path
import unittest
from unittest.mock import MagicMock, patch

from rema_parser import property_insights, vision, visual_evidence


def model_output():
    return dict(
        ocr=[dict(photo=1,confidence=96,text="Склад 49,2 м2"),
             dict(photo=1,confidence=87,text="Этаж 2"),
             dict(photo=1,confidence=95,text="Общая площадь 125 кв.м"),
             dict(photo=1,confidence=92,text="PRIVATE 123"),
             dict(photo=1,confidence=75,text="Длина 55 м"),
             dict(photo=4,confidence=90,text="Склад")],
        interiors=[dict(photo=2,confidence=90,value="склад"),
                   dict(photo=3,confidence=96,value="склад")])


class VisualEvidenceTests(unittest.TestCase):
    def test_only_safe_labels_with_valid_units(self):
        for text, expected in (("Ширина ворот: 3,5 м","Ширина ворот 3,5 м"),
                               ("Мощность 120кВт","Мощность 120 кВт"),
                               ("ХОЛЛ","Холл"),("Этаж: -1","Этаж -1"),("7 этаж","Этаж 7"),
                               ("49.55 м²","49,55 м²")):
            self.assertEqual(visual_evidence.safe_ocr(text),expected)
        for text in ("Этаж 2023","Склад 15 м","0 м²","Вход\nСклад","120-150 м²","Склад № 02",
                     "Мощность 1e4 кВт","Площадь 12.222 м²","Площадь 12","склад +7 999 111 22 33",
                     "Склад, Ленина 10","Вход <script>","Площадь 79 999 м²","mail@example.org",
                     "Общая площадь: 12,2.1 м²","12-34-56","Этаж +1",False,[]):
            self.assertIsNone(visual_evidence.safe_ocr(text),text)

    def test_inference_ocr_schema_remapping_and_cache(self):
        answer = {"done":True,"message":{"content":json.dumps(model_output())}}
        with patch.object(vision,"_post",return_value=answer) as local:
            results = vision._infer(None,"local","model",{2:"first",5:"second",9:"third"})
        schema = local.call_args.args[2]["format"]["properties"]
        self.assertIn("ocr",schema)
        self.assertEqual(schema["interiors"]["maxItems"],3)
        self.assertEqual([x["photo"] for x in results["interiors"]],[5,9])
        self.assertEqual([x["text"] for x in results["ocr"]],["Склад 49,2 м²","Этаж 2","Общая площадь 125 м²"])
        self.assertNotIn("PRIVATE",json.dumps(results))
        cur = MagicMock()
        cur.fetchone.return_value = {"installed":True}
        files = [[2,100,10],[5,100,15],[9,100,25]]
        cur.__iter__.return_value = [dict(id_supply=1,model="example",fingerprint=[vision.VERSION,files],
                                         features=results)]
        row = dict(id=1,site="Ру09",ext="123",type="Офис",area=100)
        vision.attach(cur,[row])
        self.assertEqual(row["vision"]["features"],{})
        self.assertEqual(row["vision"]["ocr"],results["ocr"])
        self.assertEqual(row["vision"]["interiors"],results["interiors"])
        audit = {"index":{f"ru09/23/123/photo-{i:02}.webp":[s,t] for i,s,t in files}}
        before = row.copy()
        vision.validate([row],audit)
        property_insights.enrich([row],{},None)
        self.assertEqual(row["area"],100)
        self.assertEqual(row["type"],"Офис")
        conflicts = row["insights"]["conflicts"]
        self.assertEqual(conflicts,row["insights"]["photo_issues"])
        self.assertIn("5, 9",conflicts[0])
        self.assertIn("125 м²",conflicts[1])
        audit["index"]["ru09/23/123/photo-09.webp"][1] = 45
        vision.validate([before],audit)
        self.assertNotIn("vision",before)

    def test_ambiguous_frames_and_untrusted_output_do_not_create_claims(self):
        def frame(n,label,score=95):
            return dict(photo=n,value=label,confidence=score)
        for values in ([frame(1,"офис"),frame(1,"склад")],[frame(9,"офис")],
                       [frame(True,"офис")],[frame(1,"unknown")],[frame(1,"офис",84)],
                       [frame(1,"офис",False)],[frame(1,"склад",101)]):
            self.assertEqual(visual_evidence.extract(dict(interiors=values),[2,5]),{})
        for values in ([frame(1,"склад")],[frame(1,"склад"),frame(2,"склад",89)],
                       [frame(1,"посторонний сюжет",94)],
                       [frame(1,"склад"),frame(1,"склад")]):
            self.assertEqual(visual_evidence.issues(dict(type="Офис",vision=dict(interiors=values))),[])
        for values in ([frame(1,"офис"),frame(2,"офис")], [frame(1,"склад"),frame(2,"склад")]):
            self.assertEqual(visual_evidence.issues(dict(type="Склад",vision=dict(interiors=values))),[])
        row = dict(vision=dict(interiors=[frame(3,"посторонний сюжет")]))
        self.assertIn("Фото № 3",visual_evidence.issues(row)[0])

    def test_shared_gallery_distant_known_addresses_and_recalculation(self):
        common = dict(active=True,region="Томская",town="Томск",street="Новая",lat=56.5,lon=84.95)
        left = dict(common,id=1,house="1",similar=[2])
        right = dict(common,id=2,house="2",similar=[1])
        rows = [left,right]
        property_insights.enrich(rows,{},None)
        self.assertNotIn("insights",left)
        right["lat"] = 56.6
        for _ in range(2):
            property_insights.enrich(rows,{},None)
            for row in rows:
                self.assertEqual(len(row["insights"]["photo_issues"]),1)
                self.assertEqual(row["insights"]["photo_issues"],row["insights"]["conflicts"])
        right["geo_issue"] = "Нужно уточнить"
        property_insights.enrich(rows,{},None)
        self.assertNotIn("insights",left)
        self.assertNotIn("insights",right)
        right.pop("geo_issue")
        left["grp"] = right["grp"] = 1
        property_insights.enrich(rows,{},None)
        self.assertNotIn("insights",left)

    def test_brief_keeps_limitations_and_avoids_raw_content(self):
        row = dict(type="Офис",active=True,op="rent",area=200,unit=600,period="year",price=1440000,
                   estimate=dict(mid=100000,ids=list(range(6))),title="PRIVATE",description="PRIVATE",
                   insights=dict(pros=["Парковка"],cons=["Требуется ремонт"]))
        rows = [row,dict(row,stale=True),dict(row,period=None),dict(row,price_issue="PRIVATE"),
                dict(row,active=False),dict(row,insights=dict(conflicts=["Фото № 3 не похоже на офис"]))]
        property_insights.summarize(rows)
        self.assertIn("120 000 ₽ в месяц",row["brief"])
        self.assertIn("20% выше медианы",row["brief"])
        self.assertIn("Требуется ремонт",row["brief"])
        self.assertIn("актуальность",rows[1]["brief"])
        self.assertIn("Период",rows[2]["brief"])
        self.assertIn("сверить цену",rows[3]["brief"])
        self.assertIn("Снято",rows[4]["brief"])
        self.assertIn("Фото № 3",rows[5]["brief"])
        for r in rows:
            self.assertNotIn("PRIVATE",r["brief"])
        for r in rows[1:5]:
            self.assertNotIn("медианы",r["brief"])


class SemanticSearchTests(unittest.TestCase):
    def test_offline_vectors_topics_context_and_constraints(self):
        from playwright.sync_api import sync_playwright
        root = Path(__file__).resolve().parents[1]/"rema_parser"
        explorer = (root/"market_explorer.js").read_text(encoding="utf-8")
        query = explorer[explorer.index("const normalize="):explorer.index("function inferSegment()")]
        script = (root/"semantic_search.js").read_text(encoding="utf-8")
        rows = [dict(id=1,type="Офис",title="Офис",unit=1100,address="Томск, Новая 42"),
                dict(id=2,type="Офис",title="Площадь для переговоров",unit=1700,address="Северск, Новая 43"),
                dict(id=3,type="Склад",title="Хранение",unit=900,insights=dict(signals=dict(heating=True))),
                dict(id=4,type="Склад",title="Склад",unit=700),
                dict(id=5,type="Склад",title="Склад",unit=1800,insights=dict(signals=dict(heating=False))),
                dict(id=6,type="Нежилое",title="Фасовка",unit=700),
                *[dict(id=j,type="Нежилое",title="Фасовка пастеризация",unit=300) for j in (7,8,9)],
                dict(id=10,type="Торговля",title="Продажи",unit=750)]
        for row in rows:
            row.update(ext=str(row["id"]),active=True,op="rent",category="Коммерческая",area=100,
                       town="Томск" if row["id"]==1 else "Северск")
        rows[0]["insights"]=dict(finish="Чистовая отделка")
        rows[1]["insights"]=dict(finish="Без отделки")
        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=True)
            try:
                view = browser.new_page(offline=True)
                view.set_content('<input id="search"><input id="matchMode" value="semantic">'
                                 '<select id="sort"><option value="recent">Recent</option></select>')
                view.add_script_tag(content="""
                    const $=id=>document.getElementById(id);
                    const categories={commercial:'Коммерческая',land:'Земля'};
                    const val=v=>v, fmt=v=>v, limits={}, total=r=>r.area*r.unit;
                    const data={rows:"""+json.dumps(rows)+"};\n"+query+"\n"+script)
                def ids(text):
                    return view.evaluate("""text=>{
                        $('search').value=text;
                        const rows=data.rows.filter(r=>semanticMatch(r,text));
                        searchSort(rows);return rows.map(r=>r.id)
                    }""",text)
                self.assertEqual(ids("переговоров"),[2,1])
                self.assertIn(1,ids("встречи с клиентами до 150 тыс в месяц"))
                self.assertNotIn(2,ids("встречи с клиентами до 150 тыс в месяц"))
                self.assertEqual(ids("Новая 42"),[1])
                self.assertEqual(ids("переговоры в Томске"),[1])
                self.assertEqual(ids("без отделки"),[2])
                self.assertEqual(ids("логистика с отоплением"),[3])
                self.assertEqual(ids("логистика без отопления"),[5])
                self.assertEqual(ids("логистика с отоплением до 70 тыс в месяц"),[])
                self.assertIn(6,ids("пастеризация"))
                self.assertNotIn(1,ids("пастеризация"))
                self.assertEqual(ids("абракадабра"),[])
            finally:
                browser.close()
