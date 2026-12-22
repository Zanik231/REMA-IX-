"""Проверки без доступа к модели, сайтам и рабочей БД."""
import json
import os
import unittest
from unittest.mock import patch, MagicMock

from rema_parser import property_insights as insights, vision
from tests import test_parser as helpers
from tests.test_vision_cache import reply


def analyse(description, renovation=None, **fields):
    row = dict(id=14, **fields)
    cursor = MagicMock()
    cursor.__iter__.return_value = [dict(id_supply=14,description_text=description,renovation=renovation)]
    insights.attach(cursor,[row])
    insights.enrich([row],{},None)
    return row


class InsightTests(unittest.TestCase):
    def test_explicit_amenities_negation_and_no_raw_fragments(self):
        row = analyse("Отапливаемый склад с воротами. Не предусмотрена парковка. Нет воды и канализации. "
                      "Собственный вход, приточная вентиляция. 89999999999, Иван Петров. SECRET",
                      title="Склад с охраной")
        self.assertEqual(row["insights"]["signals"], dict(heating=True,gates=True,parking=False,water=False,
                         sewer=False,separate_entrance=True,ventilation=True,security=True))
        self.assertIn("Ворота",row["insights"]["pros"])
        self.assertIn("Парковка — нет",row["insights"]["cons"])
        self.assertNotIn("_observations",row)
        for word in ("SECRET","Иван","89999999999"):
            self.assertNotIn(word,json.dumps(row,ensure_ascii=False))

    def test_planned_nearby_and_absent_are_not_equivalent(self):
        self.assertNotIn("insights",analyse("Рядом платная парковка. Предстоит провести отопление. "
                                            "Можно обустроить ворота. Возможен отдельный вход. "
                                            "Электричество по границе. Проект вентиляции. Нужно подключить воду."))
        facts = analyse("Склад не отапливается. Ворот нет. Без отдельного входа. Канализация не работает.")
        self.assertEqual(facts["insights"]["signals"],dict(heating=False,gates=False,separate_entrance=False,sewer=False))
        self.assertNotIn("pros",facts["insights"])

    def test_condition_grade_and_negative_repairs(self):
        values = analyse("Сделан косметический ремонт. Дизайнерская отделка.")["insights"]
        self.assertEqual(values["condition"],"хорошее (описание)")
        self.assertEqual(values["finish"],"улучшенная (описание)")
        values = analyse("Требуется капитальный ремонт. Без отделки.")["insights"]
        self.assertEqual(values["cons"],["Требуется ремонт","Нет чистовой отделки"])
        for text in ("Ремонт не требуется.","Не требует ремонта.","В хорошем состоянии."):
            self.assertNotIn("cons",analyse(text)["insights"])
        self.assertEqual(analyse(None,renovation="косметический ремонт")["insights"]["condition"],
                         "хорошее (характеристики)")

    def test_conflicts_keep_values_private_and_do_not_change_source(self):
        v = dict(features=dict(gates=dict(value=False,confidence=95,photo=2),
                               separate_entrance=dict(value=True,confidence=77,photo=1),
                               grade=dict(value="черновая",confidence=87,photo=3)),
                 plan=dict(photo=4,confidence=88,area_m2=91,floor=2,floors_total=5))
        row = analyse("Ворота. Чистовая отделка. Новый ремонт. Отдельный вход. Мощность: 50 кВт. "
                      "Общая площадь: 98 м². Этаж: 3 из 5.",renovation="требуется ремонт",
                      entrance=False,power=20,area=100,floor=1,floors=5,vision=v)
        self.assertEqual((row["power"],row["floor"],row["area"],row["entrance"]),(20,1,100,False))
        issues = row["insights"]["conflicts"]
        self.assertEqual(len(issues),8)
        text = " ".join(issues)
        for expected in ("фото № 2","фото № 3","плане № 4","Отдельный вход","Ремонт","Мощность"):
            self.assertIn(expected,text)
        for absent in ("фото № 1","Этажность","98"):
            self.assertNotIn(absent,text)
        self.assertNotIn("signals",row["insights"])
        self.assertNotIn("pros",row["insights"])

    def test_skip_ranges_repetitions_and_negated_numbers(self):
        row = analyse("Этаж: 1–3. Общая площадь до 90 м². Мощность 30 кВт. Мощность 40 кВт.",
                      area=200,floor=2,power=50)
        self.assertNotIn("insights",row)
        row = analyse("Без ворот. Есть ворота. Черновая отделка.",renovation="без отделки")
        self.assertEqual(len(row["insights"]["conflicts"]),1)
        self.assertNotIn("signals",row["insights"])

    def test_title_only_and_unchanged_sources(self):
        row = dict(title="Тёплый склад с воротами. Парковка",area=200)
        insights.enrich([row],{},None)
        self.assertEqual(row["insights"]["signals"],dict(heating=True,gates=True,parking=True))
        before = json.dumps(row)
        insights.enrich([row],{},None)
        self.assertEqual(before,json.dumps(row))

    def test_local_vision_schema_and_evidence_thresholds(self):
        values = dict(condition=dict(value="отличное",confidence=88,photo=1),
                      grade=dict(value="улучшенная",confidence=91,photo=2))
        with patch.object(vision,"_post",return_value=reply(values)) as call:
            valid = vision._infer(None,"local","test",{2:"first",5:"second"})
        fields = call.call_args.args[2]["format"]["properties"]
        self.assertIn("отличное",fields["condition"]["properties"]["value"]["enum"])
        self.assertIn("улучшенная",fields["grade"]["properties"]["value"]["enum"])
        row = analyse(None,vision=dict(features=valid))
        self.assertIn("отличное (фото № 2",row["insights"]["condition"])
        self.assertIn("улучшенная (фото № 5",row["insights"]["finish"])
        values["condition"]["value"] = "PRIVATE"
        values["grade"]["confidence"] = 79
        with patch.object(vision,"_post",return_value=reply(values)):
            self.assertEqual({}, vision._infer(None,"local","test",{2:"first",5:"second"}))

    def test_version_two_hidden_only_after_actual_photo_update(self):
        row = dict(site="Ру09", ext="123", vision=dict(features={}), _vision_fingerprint=[2,[[3,256,40]]])
        audit = dict(index={"ru09/23/123/photo-03.webp":[256,40]})
        current = row.copy()
        vision.validate([current],audit)
        self.assertIn("vision",current)
        audit["index"]["ru09/23/123/photo-03.webp"] = [256,42]
        vision.validate([row],audit)
        self.assertNotIn("vision",row)


@unittest.skipUnless(os.getenv("REMA_TEST_DSN"), "Требуется изолированная PostgreSQL")
class InsightsDatabaseTests(unittest.TestCase):
    setUp = helpers.DatabaseTests.setUp
    tearDown = helpers.DatabaseTests.tearDown
    scalar = helpers.DatabaseTests.scalar

    def test_attach_readonly_no_description_in_final_rows(self):
        from psycopg2.extras import RealDictCursor
        self.writer.save(helpers.record("323",description="Есть ворота. Парковки нет. PRIVATE."))
        self.writer.commit()
        with self.admin.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute("SELECT id_supply AS id FROM market_supply")
            rows = cur.fetchall()
            insights.attach(cur,rows)
        insights.enrich(rows,{},None)
        self.assertEqual(rows[0]["insights"]["signals"],dict(gates=True,parking=False))
        self.assertNotIn("PRIVATE",json.dumps(rows))
        self.assertIn("PRIVATE",self.scalar("SELECT description_text FROM market_supply"))

    def test_legacy_deals_select_first_by_id(self):
        from psycopg2.extras import RealDictCursor
        self.writer.save(helpers.record("324",finish_state="Требуется ремонт"))
        self.writer.commit()
        with self.admin.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute("ALTER TABLE spec_market_deal DROP CONSTRAINT spec_market_deal_supply_unique")
            cur.execute("""INSERT INTO spec_market_deal (id_supply,id_deal_type,renovation_state)
                        SELECT id_supply,id_deal_type,'в хорошем состоянии' FROM spec_market_deal""")
            cur.execute("SELECT id_supply AS id FROM market_supply")
            rows = cur.fetchall()
            insights.attach(cur,rows)
        insights.enrich(rows,{},None)
        self.assertEqual(rows[0]["insights"]["condition"],"требуется ремонт (характеристики)")
