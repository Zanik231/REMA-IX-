"""Подписанные характеристики в карточках трёх площадок, без запросов к сайтам."""
from pathlib import Path
import unittest
from unittest.mock import patch

from rema_parser import avito, cian, cian_public, ru09
from rema_parser.records import building_measurements
from tests.test_avito import URL, html
from tests.test_cian import card, fact, offer


class BuildingMeasurementsTests(unittest.TestCase):
    def test_same_units_in_html_and_json(self):
        labels = {
            "Высота потолков, м": "3,25",
            "Мощность электросети": "15 кВт",
            "Нагрузка на пол": "1\u202f500 кг / м<sup>2</sup>",
        }
        expected = {"ceiling_height_m": 3.25, "power_kw": 15, "floor_load_t_m2": 1.5}
        avito_card = ('<h1 itemprop="name">Офис, 60 м²</h1><ul data-marker="item-view/item-params">'
                      + "".join(f"<li>{k}: {v}</li>" for k, v in labels.items()) + "</ul>")
        facts = "".join(fact(k, v) for k, v in labels.items())
        data = offer(fullUrl="https://tomsk.cian.ru/rent/commercial/123/",
                     factoids=[{"title": k, "value": v.replace("м<sup>2</sup>", "кв. м")}
                               for k, v in labels.items()])
        rows = [avito._detail(avito_card, "sale", URL),
                cian_public.detail(card(offer(), facts), "rent"), cian._record(data, "rent")]
        body = (Path(__file__).parent / "fixtures/ru09_detail.html").read_text(encoding="utf-8")
        extra = "".join(f'<tr class="realty_detail_attr"><th>{k}</th><td>{v}</td></tr>'
                        for k, v in labels.items())
        for engine in (ru09.etree, None):
            with patch.object(ru09, "etree", engine):
                rows.append(ru09._read_card(ru09.new_record("123"), body.replace(
                    "</body>", f"<table>{extra}</table></body>")))
        for row in rows:
            with self.subTest(source=row["source"]):
                self.assertEqual({key: row.get(key) for key in expected}, expected)

    def test_avito_does_not_store_voltage_energy_or_range_as_power(self):
        for value in ("380 В", "15 кВт·ч", "15 кВт/м²", "15–25 кВт", "15,5 кВт", "15", "0 кВт",
                      "1 50 кВт", "15,00000000000000001 кВт"):
            with self.subTest(value=value):
                body = html().replace("15 кВт", value).replace("3,2 м", "3–4 м")
                row = avito._detail(body, "sale", URL)
                self.assertIsNone(row.get("power_kw"))
                self.assertIsNone(row.get("ceiling_height_m"))

    def test_invalid_or_conflicting_labels_leave_valid_json_values_intact(self):
        item = offer(ceilingHeight=3.5, electricityPower=25)
        for labels in (fact("Мощность, кВт", "380 В") + fact("Высота потолков", "0 м"),
                       fact("Мощность", "15 кВт") + fact("Выделенная мощность", "20 кВт"),
                       fact("Мощность, кВт", "2147483648") + fact("Высота потолков", "100 м")):
            with self.subTest(facts=labels):
                row = cian_public.detail(card(item, facts=labels), "rent")
                self.assertEqual((row["ceiling_height_m"], row["power_kw"]), (3.5, 25))

    def test_load_must_be_per_square_meter_and_fit_storage(self):
        for label, value in (("Нагрузка на пол", "500 кг на м²"), ("Нагрузка на пол, кг/м2", "500"),
                             ("Допустимая нагрузка на пол", "0,5 т/кв. м")):
            self.assertEqual(building_measurements({label: value}), {"floor_load_t_m2": 0.5})
        for value in ("кг/м²", "500 кг", "500 кВт", "2 т/м³", "1 кг/м²", "1000 т/м²", "2 т/м² и более"):
            self.assertEqual(building_measurements({"Нагрузка на пол": value}), {}, value)
        self.assertEqual(building_measurements({"Нагрузка на пол, т/м²": "500 кг/м²"}), {})
