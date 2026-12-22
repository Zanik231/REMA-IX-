import json
import unittest
from unittest.mock import Mock

from rema_parser.description_ai import _read_facts, _apply_land_and_rooms, checked_fact
from rema_parser.quality import cadastral_number, land_use, normalize_fields
from rema_parser.records import coordinate_pair, normalize_listing, RU09_SOURCE
from rema_parser.standards import compatible_floors, deal_name, finish_material, room_name, SALE
from rema_parser.records import area_unit_code, area_to_m2


class QualityTests(unittest.TestCase):
    def test_area_must_fit_the_database_after_unit_conversion_and_rounding(self):
        for area, unit in ((0.001, "м²"), (1e308, "га"), (1_000_000, "га"),
                           (float("inf"), "сотка"), (1, []), (1, "неизвестно")):
            with self.subTest(area=area, unit=unit):
                self.assertIsNone(area_to_m2(area, unit))
        self.assertEqual(area_to_m2(0.0001, "га"), 1)

    def test_dictionary_standardization(self):
        self.assertEqual(area_unit_code("га"),"hectare")
        self.assertEqual(area_to_m2(0.01,"га"),100)
        self.assertEqual(deal_name("Свободная продажа","sale"),SALE)
        self.assertIsNone(deal_name("Субаренда","sale"))
        self.assertIsNone(deal_name(SALE,"rent"))
        self.assertEqual(room_name("приемная"),"Приёмная")
        self.assertIsNone(room_name("30 кв.м"))
        self.assertEqual(finish_material("бетонные полы"),"Бетонный пол")
        self.assertIsNone(finish_material("кондиционер"))
        self.assertEqual(land_use("И.Ж.С."),"ИЖС")
        self.assertIsNone(land_use("доставка суши"))

    def test_no_inferred_floor_conflicts(self):
        for values,known in [({"floor":3},{"floors_total":1}),({"floors_total":2},{"floor":3}),
                             ({"floor":2,"floors_total":1},{})]:
            compatible_floors(values,known)
            self.assertEqual(values,{})
        valid={"floor":2}
        compatible_floors(valid,{"floors_total":3})
        self.assertEqual(valid,{"floor":2})

    def test_bad_values_are_not_replayed(self):
        for key, value in (("building_year",8211),("ceiling_height_m",0),("power_kw",2147483647),
                           ("floor_load_t_m2",150),("power_kw",380),("building_year",2021)):
            self.assertIsNone(checked_fact(key,value,"Напряжение 380 В, нагрузка до 150 кВт. Ремонт 2021 г."))
        self.assertEqual(checked_fact("power_kw",150,"Нагрузка до 150 кВт"),150)
        self.assertEqual(checked_fact("building_year",2001,"Построено в 2001 году"),2001)

    def test_load_units(self):
        for text, value in (("нагрузка на пол 500 кг/м²",0.5),("Нагрузка 2,5 т/м2",2.5)):
            self.assertEqual(checked_fact("floor_load_t_m2",value,text), value)
        self.assertIsNone(checked_fact("floor_load_t_m2",500,"нагрузка 500 кг/м²"))

    def test_grouped_measurements_require_the_entire_number(self):
        for text, field, expected, wrong in (
            ("Нагрузка на пол 1 500 кг/м²", "floor_load_t_m2", 1.5, 0.5),
            ("Нагрузка на пол, 1\u202f250 кг на кв.м", "floor_load_t_m2", 1.25, 0.25),
            ("Мощность 1\xa0500,0 кВт.", "power_kw", 1500, 500),
        ):
            with self.subTest(text=text):
                self.assertEqual(checked_fact(field, expected, text), expected)
                self.assertIsNone(checked_fact(field, wrong, text))
        for text in ("Нагрузка на пол 1 50 кг/м²", "Нагрузка на пол 50 кг/м20",
                     "Нагрузка на пол 50 кг/м²/ч"):
            self.assertIsNone(checked_fact("floor_load_t_m2", 0.05, text), text)

    def test_generated_facts(self):
        fields={"building_year":{"s":1,"v":2030}, "power_kw":{"s":1,"v":150},
                "floor_load_t_m2":{"s":1,"v":150}, "land_vri":{"s":2,"v":"доставка суши"}}
        payload={"message":{"content":json.dumps(fields)}}
        self.assertEqual(_read_facts(payload,["Нагрузка до 150 кВт","доставка суши"],list(fields)),{"power_kw":150})

    def test_geometry(self):
        record=normalize_listing({"source":RU09_SOURCE,"latitude":"0","longitude":"0.0"})
        self.assertEqual((record["latitude"],record["longitude"]), (None,None))
        self.assertEqual(coordinate_pair(0,20), (0,20))
        self.assertEqual(coordinate_pair(56,85), (56,85))
        self.assertEqual(normalize_fields(dict(building_year=2019,ceiling_height_m=0,power_kw=0)),
                         dict(building_year=2019,ceiling_height_m=None,power_kw=None))

    def test_reference_values(self):
        self.assertEqual(land_use(" Для ИЖС. "),"ИЖС")
        self.assertEqual(land_use("для ведения садоводства",from_text=True),"садоводство")
        self.assertIsNone(land_use("100 КВт",from_text=True))
        self.assertIsNone(land_use("70:14:0300090:1362"))
        self.assertEqual(cadastral_number("70: 14: 0300090: 1362 — документы"),"70:14:0300090:1362")
        self.assertIsNone(cadastral_number("70:14:0300090:12 и 70:14:0300090:13"))

    def test_oversized_room(self):
        cursor=Mock()
        self.assertEqual(_apply_land_and_rooms(cursor,Mock(),{"area_m2":18},
            {"rooms":[{"area":35,"name":"кабинет","floor":1}]},{}),{})
        cursor.execute.assert_not_called()
