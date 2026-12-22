"""Интеграционные тесты статического отчёта. Никаких запросов к сервисам."""
from base64 import b64decode, b64encode
from io import BytesIO
from pathlib import Path
import tempfile
import unittest
from xml.etree import ElementTree
from zipfile import ZipFile

from PIL import Image
from playwright.sync_api import sync_playwright
from tests.test_market_explorer import example


class WorkspaceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        engine=sync_playwright().start()
        cls.addClassCleanup(engine.stop)
        cls.browser=engine.chromium.launch(headless=True)
        cls.addClassCleanup(cls.browser.close)
        cls.html=example()

    def setUp(self):
        self.page=page=self.browser.new_page(offline=True)
        self.addCleanup(page.close)
        page.set_default_timeout(4000)
        self.errors=[]
        page.on("pageerror",lambda e:self.errors.append(str(e)))
        page.route("**/*",lambda r:r.fulfill(status=200,content_type="text/html; charset=utf-8",body=self.html)
                   if r.request.url=="https://report.invalid/" else r.abort())
        page.goto("https://report.invalid/")

    def tearDown(self):
        self.assertEqual(self.errors,[])

    def test_scenario_with_budget_and_net_income(self):
        p=self.page
        p.evaluate("""()=>{const r=data.rows[0];r.liquidity={score:70,days:20,count:10};
           r.tags.push('new');r.price_path={start:10000000,last:10000000,since:'01.12.2026',percent:0,ext:'1',
           rebound:{before:10000000,peak:11500000,days:7,net:0}};updateLeaders()}""")
        p.click("#opportunities summary")
        self.assertEqual(p.locator("#leaders button").count(),1)
        p.fill("#invest-repair","500000")
        p.fill("#invest-capital","10499999")
        self.assertEqual(p.locator("#leaders button").count(),0)
        p.fill("#invest-capital","10500000")
        p.fill("#invest-cost","10000")
        p.fill("#invest-tax","10")
        p.fill("#invest-vacant","2")
        result=p.evaluate("opportunity(data.rows[0])")
        self.assertEqual(result["net"],1005000)
        self.assertAlmostEqual(result["yieldNet"],1005000*100/10500000)
        self.assertLessEqual(result["score"],100)
        p.click("#leaders button")
        self.assertIn("После повышения",p.inner_text("#detail"))
        p.click("#closeDialog")
        p.fill("#invest-vacant","13")
        self.assertIsNone(p.evaluate("opportunity(data.rows[0])"))
        p.click("#forecasts")
        self.assertIn("30–33",p.inner_text("#detail"))

    def test_map_polygon_and_geojson(self):
        p=self.page
        p.select_option("#op","rent")
        p.evaluate("()=>{selectPoint(rows[0],true);window.scrollTo(0,0)}")
        p.click("#polygon")
        for x,y in [(0.23,0.2),(0.81,0.2),(0.80,0.85),(0.24,0.84)]:
            p.evaluate("([x,y])=>addVertex(canvas.clientWidth*x,canvas.clientHeight*y)",[x,y])
        p.click("#finishPoly")
        self.assertEqual(p.evaluate("rows.map(r=>r.id)"),[2,3,4])
        p.on("dialog",lambda d:d.accept("Район"))
        p.click("#saveFilter")
        p.click("#clearPoly")
        self.assertEqual(p.evaluate("rows.length"),4)
        p.reload()
        p.select_option("#saved","0")
        self.assertEqual(p.evaluate("rows.length"),3)
        p.set_input_files("#fileMap",dict(name="map.geojson",mimeType="application/geo+json",buffer=(
          '{"type":"FeatureCollection","features":['
          '{"type":"Feature","properties":{"name":"Сквер","leisure":"park"},'
          '"geometry":{"type":"Point","coordinates":[84.97,56.46]}},'
          '{"type":"Feature","properties":{"highway":"secondary","name":"Улица"},'
          '"geometry":{"type":"LineString","coordinates":[[84.97,56.46],[84.99,56.47]]}}]}').encode()))
        p.wait_for_function("layers.length===2")
        p.evaluate("selectPoint(rows[0])")
        self.assertIn("Сквер",p.inner_text("#around"))
        self.assertIn("0 м",p.inner_text("#around"))
        p.click("#clearLayer")
        self.assertEqual(p.evaluate("layers.length"),0)
        p.click("#reset")
        self.assertEqual(p.input_value("#polygonValue"),"")

    def test_journal_suggestions_and_label_only(self):
        p=self.page
        p.evaluate("""()=>{const r=raw.get(1);r.tags.push('check');
          r.suggestions={kind:{value:'Офис',reason:'По заголовку',ids:[2]}};
          r.revision='test';r.decision=0;applyPersonal(data.rows[0]);refresh()}""")
        p.click("#items button.offer")
        p.fill("#memo","<b>Личное</b>")
        p.select_option("#negotiations","Переговоры")
        p.get_by_text("Сохранить заметку",exact=True).click()
        p.get_by_text("Подставить для проверки",exact=True).click()
        self.assertEqual(p.input_value("#fix-review_kind"),"Офис")
        p.get_by_text("Сохранить исправления",exact=True).click()
        self.assertEqual(p.evaluate("pendingReviews()[0].values"),{"review_kind":"Офис"})
        self.assertTrue(p.evaluate("data.rows[0].tags.includes('check')"))
        p.reload()
        p.click("#diary")
        self.assertIn("<b>Личное</b>",p.inner_text("#detail"))
        self.assertEqual(p.locator("#detail script").count(),0)
        self.assertIn("Переговоры",p.inner_text("#detail"))

    def test_xlsx_with_photo_hyperlink_and_no_notes_or_formulas(self):
        p=self.page
        buf=BytesIO()
        Image.new("RGB",(120,90),"teal").save(buf,format="WEBP")
        payload=b64encode(buf.getvalue()).decode()
        file=p.evaluate("""async payload=>{
            const r=data.rows[0];r.url='https://www.avito.ru/tomsk/item_123?x=1&n=2';
            r.address='=HYPERLINK("test")';prefs.journal[uid(r)]={text:"PRIVATE"};
            const image=new Blob([Uint8Array.from(atob(payload),c=>c.charCodeAt(0))],{type:'image/webp'});
            const book=await buildWorkbook([r],async()=>image);
            return btoa(String.fromCharCode(...new Uint8Array(await book.file.arrayBuffer())))
        }""",payload)
        with ZipFile(BytesIO(b64decode(file))) as z:
            self.assertIsNone(z.testzip())
            self.assertIn("xl/media/image1.jpg",z.namelist())
            with Image.open(BytesIO(z.read("xl/media/image1.jpg"))) as im:
                self.assertEqual(im.size,(180,120))
            for path in z.namelist():
                if path.endswith((".xml",".rels")):
                    xml=z.read(path)
                    ElementTree.fromstring(xml)
                    self.assertNotIn(b"PRIVATE",xml)
            sheet=ElementTree.fromstring(z.read("xl/worksheets/sheet1.xml"))
            self.assertEqual(sheet.findall(".//{*}f"),[])
            self.assertEqual(sheet.find(".//{*}c[@r='G2']/{*}v").text,"10000000")
            self.assertIsNotNone(sheet.find(".//{*}hyperlink"))
        with tempfile.TemporaryDirectory() as tmp:
            p.click("#xlsx")
            with p.expect_download() as save:
                p.get_by_text("Без фотографий",exact=True).click()
            file=Path(tmp)/"offers.xlsx"
            save.value.save_as(file)
            with ZipFile(file) as z:
                self.assertNotIn("xl/media/image1.jpg",z.namelist())
