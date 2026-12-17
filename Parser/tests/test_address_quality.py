import json
import unittest

from rema_parser.description_ai import _read_facts, missing_fields
from rema_parser.geography import address_review, normalized_address
from rema_parser.records import address_fields, normalize_listing
from rema_parser.materials import wall_material


class AddressQualityTests(unittest.TestCase):
    def test_tomsk_nested_settlement_and_real_ambiguity(self):
        for name, district in (("Апрель", "Кировский"), ("Степановка", "Кировский"),
                               ("Хромовка", "Октябрьский"), ("Родионово", "Советский")):
            row = normalize_listing(address_fields(f"Томская обл., Томск, посёлок {name}, ул. Мира, 35/5"))
            self.assertEqual(row["_address_review"][0], "partial")
            self.assertEqual((row["settlement"], row["microdistrict_or_zone"], row["house_number"],
                              row["district_or_okrug"]), ("г.Томск", "пос. " + name, "35/5", district + " район"))
            self.assertEqual(normalized_address(row)["microdistrict_or_zone"], "пос. " + name)
        for other in ("с. Кафтанчиково", "пос. Иной", "пос. Новый, с. Кафтанчиково"):
            self.assertEqual(address_review(address_fields("Томск, " + other))[0], "ambiguous")

    def test_verified_ru09_card_only(self):
        row = address_fields("село Кафтанчиково/ Барабинка ул. Луговая 19 б")
        row.update(source="Ру09", external_id="5149276")
        self.assertEqual(normalize_listing(row)["settlement"], "с. Кафтанчиково")
        changed = address_fields("село Кафтанчиково/ Барабинка ул. Луговая 20")
        changed.update(source="Ру09", external_id="5149276")
        self.assertEqual(normalize_listing(changed)["_address_review"][0], "ambiguous")

    def test_regions_municipalities_and_road_markers(self):
        cases = [
            ("Новосибирская обл., Коченёвский муниципальный р-н, Р-254 Иртыш, 1392-й километр",
             ("Новосибирская область", "Коченёвский район", None, "Р-254 Иртыш | 1392-й километр")),
            ("Новосибирская обл., Новосибирск, мкр-н Родники",
             ("Новосибирская область", None, "г. Новосибирск", "мкр-н Родники")),
            ("Алтайский край, Павловский р-н, Шаховский сельсовет",
             ("Алтайский край", "Павловский район", None, "Шаховский сельсовет")),
            ("Тюменская обл., Ямало-Ненецкий АО, Пуровский р-н, пгт. Уренгой",
             ("Ямало-Ненецкий автономный округ", "Пуровский район", "пгт. Уренгой", None)),
        ]
        for raw, expected in cases:
            with self.subTest(raw=raw):
                row = normalize_listing(address_fields(raw))
                self.assertEqual(tuple(row.get(k) for k in ("region", "district_or_okrug", "settlement",
                                                            "microdistrict_or_zone")), expected)
                self.assertIsNone(row.get("house_number"))
                self.assertEqual(row["_address_review"][0], "partial")

    def test_okrug_and_garden_are_not_settlements(self):
        row = normalize_listing(address_fields("Томская обл., г.о. Томск, д. Лоскутово, Линейная ул., 1"))
        self.assertEqual((row["region"], row["settlement"], row["street"], row["house_number"]),
                         ("Томская область", "д. Лоскутово", "Линейная", "1"))
        row = normalize_listing(address_fields("Томская обл., г.о. Северск, СНТ Спутник, 2-й квартал, 2-я ул."))
        self.assertIsNone(row["settlement"])
        self.assertEqual((row["street"], row["microdistrict_or_zone"]), ("2-я", "СНТ Спутник | 2-й квартал"))

    def test_two_villages_keep_street_and_house_for_review(self):
        row = normalize_listing(address_fields("село Кафтанчиково/ Барабинка ул. Луговая 19 б"))
        self.assertIsNone(row["settlement"])
        self.assertEqual((row["street"], row["house_number"]), ("Луговая", "19б"))
        self.assertEqual(row["_address_review"][0], "ambiguous")

    def test_house_markers_and_building_suffixes(self):
        for suffix, expected in (("д.11", "11"), ("дом.11", "11"), ("2, стр 11", "2 стр 11"),
                                 ("д. 11А, корп. 2", "11А корп. 2")):
            with self.subTest(suffix=suffix):
                row = normalize_listing(address_fields("Томск, ул. Профсоюзная," + suffix))
                self.assertEqual((row["street"], row["house_number"]), ("Профсоюзная", expected))

    def test_repeated_settlement_with_house_is_not_ambiguous(self):
        for raw, status in (("пос. Светлый, пос. Светлый 17/11", "partial"),
                            ("с. Корнилово / с. Кривошеино", "ambiguous")):
            self.assertEqual(address_review(address_fields(raw))[0], status)

    def test_components_and_separate_house_suffix(self):
        for raw, expected in (
                ("с. Бакчар ул. Ленина д. 59 а", ("с. Бакчар", "Ленина", "59а")),
                ("с Кривошеино ул.Октябрьская", ("с. Кривошеино", "Октябрьская", None)),
                ("г. Томск, ул.Лесная, 18 На карте", ("г.Томск", "Лесная", "18")),
                ("г.Томск, ул.Лесная, 18", ("г.Томск", "Лесная", "18")),
                ("Томск, ул. 13-я, 18", ("г.Томск", "13-я", "18"))):
            with self.subTest(raw=raw):
                row = normalize_listing(address_fields(raw))
                self.assertEqual(tuple(row[k] for k in ("settlement", "street", "house_number")), expected)

    def test_city_territory_and_district(self):
        row = dict(region="Томская область", settlement="Микрон", street="13-я", district_or_okrug="Октябрьский")
        result = normalized_address(row)
        self.assertEqual((result["settlement"], result["microdistrict_or_zone"], result["district_or_okrug"]),
                         ("г.Томск", "СНТ Микрон", "Октябрьский район"))
        self.assertEqual(normalized_address({**row, **result}), result)

    def test_cheremoshniki_are_saved_as_a_zone(self):
        stored = normalized_address(dict(settlement="Черемошники", region="Томская область",
                                         district_or_okrug="Ленинский район", microdistrict_or_zone="ЖК Весна"))
        self.assertEqual(stored["settlement"], "г.Томск")
        self.assertEqual(stored["district_or_okrug"], "Ленинский район")
        self.assertEqual(stored["microdistrict_or_zone"], "ЖК Весна | Черемошники")
        self.assertEqual(normalized_address(stored), stored)
        row = normalize_listing(address_fields("мкр. Черемошники ул. Бердская, 37"))
        self.assertEqual((row["settlement"], row["microdistrict_or_zone"], row["street"], row["house_number"]),
                         ("г.Томск", "Черемошники", "Бердская", "37"))

    def test_landmark_without_confirmed_street(self):
        for raw in ("Садовое товарищество Утро", "Маяк ст", "ж/д станция Копылово", "41 кл"):
            result = normalized_address(dict(street=raw, microdistrict_or_zone="Участок 3"))
            self.assertIsNone(result["street"])
            self.assertEqual(result["microdistrict_or_zone"], "Участок 3 | " + raw)
        self.assertIsNone(normalized_address(dict(street="з/у"))["street"])

    def test_city_names_in_structured_district_are_rejected(self):
        for district in ("Иркутск", "р-н Иркутск", "Иркутский район", "г. Томск", "район Томск"):
            with self.subTest(district=district):
                row = normalize_listing(dict(settlement="Томск", district_or_okrug=district,
                                             street="Мира", house_number="11"))
                self.assertIsNone(row["district_or_okrug"])
        row = normalize_listing(dict(region="Иркутская область", settlement="с. Хомутово",
                                     district_or_okrug="Иркутский район"))
        self.assertEqual(row["district_or_okrug"], "Иркутский район")

    def test_model_cannot_reuse_seller_location_or_repairs(self):
        output = {"district_or_okrug": {"v": "Иркутск", "s": 1}, "wall_material": {"v": "Хороший ремонт", "s": 2}}
        response = {"message": {"content": json.dumps(output)}}
        self.assertEqual(_read_facts(response, ["Сама живу в Иркутске.", "Хороший ремонт."], list(output)), {})
        self.assertIsNone(wall_material("Пластиковые окна"))
        self.assertEqual(wall_material("кирпичные"), "Кирпич")
        self.assertEqual(wall_material("Арболит"), "Арболит")


    def test_parser_skips_ambiguous_values_and_keeps_confirmed_fields(self):
        row = normalize_listing({
            **address_fields("Томск, рядом с большим магазином"),
            "district_or_okrug": "Необычное название",
            "wall_material": "Светлый интерьер",
        })
        self.assertEqual(row["settlement"], "г.Томск")
        self.assertIsNone(row["street"])
        self.assertIsNone(row["district_or_okrug"])
        self.assertIsNone(row["wall_material"])
        self.assertIsNone(address_fields("с. Корнилово, с. Кривошеино")["settlement"])
        self.assertIsNone(wall_material("Светлый интерьер", strict=True))

    def test_description_cannot_supply_location_even_when_it_looks_like_an_address(self):
        row = {"street": {"v": "Ленина", "s": 1}, "wall_material": {"v": "кирпич", "s": 2}}
        response = {"message": {"content": json.dumps(row)}}
        values = _read_facts(response, ["Адрес: ул. Ленина, 4", "Стены: кирпич"], list(row))
        self.assertEqual(values, {"wall_material": "Кирпич"})
        self.assertTrue({"street", "district_or_okrug", "latitude"}.isdisjoint(missing_fields({})))
