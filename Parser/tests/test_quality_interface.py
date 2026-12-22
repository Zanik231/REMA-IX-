import unittest

from playwright.sync_api import sync_playwright
from tests.test_market_explorer import example


class QualityInterface(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        engine=sync_playwright().start()
        cls.addClassCleanup(engine.stop)
        cls.browser=engine.chromium.launch(headless=True)
        cls.addClassCleanup(cls.browser.close)
        cls.html=example()

    def setUp(self):
        page=self.page=self.browser.new_page(offline=True)
        self.addCleanup(page.close)
        self.errors=[]
        page.on("pageerror",lambda e:self.errors.append(str(e)))
        page.set_default_timeout(3000)
        page.route("**/*",lambda route:route.fulfill(status=200,content_type="text/html; charset=utf-8",body=self.html)
                   if route.request.url=="https://report.invalid/" else route.abort())
        page.goto("https://report.invalid/")
        page.evaluate("""()=>{
          const r=raw.get(1);
          r.suggestions={kind:{method:'title',value:'Офис',reason:'По заголовку',ids:[]}};
          r.revision='test';r.decision=0;applyPersonal(data.rows[0]);refresh();
          data.quality.coverage=[{group:'Ру09/rent/Коммерческая',label:'период аренды',valid:10,count:100,percent:10,minimum:80}]
        }""")

    def tearDown(self):
        self.assertEqual(self.errors,[])

    def test_decisions_are_distinct_and_can_be_undone(self):
        p=self.page
        p.click("#items button.offer")
        p.get_by_text("Отклонить подсказку",exact=True).click()
        self.assertEqual(p.evaluate("pendingReviews().length"),0)
        self.assertEqual(p.evaluate("methodStats().get('kind/title').rejected"),1)
        p.get_by_text("Отменить отказ",exact=True).click()
        p.get_by_text("Подставить для проверки",exact=True).click()
        p.get_by_text("Сохранить исправления",exact=True).click()
        self.assertEqual(p.evaluate("methodStats().get('kind/title').confirmed"),1)
        p.click("#items button.offer")
        p.select_option("#fix-review_kind","Склад")
        p.get_by_text("Сохранить исправления",exact=True).click()
        self.assertEqual(p.evaluate("methodStats().get('kind/title')"),dict(confirmed=0,changed=1,rejected=0,shown=1))
        p.click("#qualityDashboard")
        self.assertIn("период аренды",p.inner_text("#detail"))
        self.assertIn("исправлено 1",p.inner_text("#methodStats"))
        p.click("#closeDialog")
        p.click("#items button.offer")
        p.get_by_text("Отменить решение",exact=True).click()
        self.assertEqual(p.evaluate("prefs.feedback.length"),0)

    def test_threshold_uses_checked_examples_and_is_local(self):
        p=self.page
        p.evaluate("""()=>{prefs.feedback=Array.from({length:10},(_,i)=>({id:String(i),
             group:'kind/title',state:i<7?'confirmed':'changed'}));persist()}""")
        p.click("#items button.offer")
        self.assertIn("Мало подтверждений",p.inner_text("#detail"))
        self.assertEqual(p.get_by_text("Подставить для проверки",exact=True).count(),0)
        p.click("#closeDialog")
        p.click("#qualityDashboard")
        p.select_option("#suggestionMinimum","60")
        p.click("#closeDialog")
        p.click("#items button.offer")
        self.assertEqual(p.get_by_text("Подставить для проверки",exact=True).count(),1)
        p.reload()
        self.assertEqual(p.evaluate("confidenceMinimum()"),60)
        self.assertEqual(p.evaluate("methodStats().get('kind/title').changed"),3)
