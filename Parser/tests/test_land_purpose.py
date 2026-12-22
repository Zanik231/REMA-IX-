"""Назначение земли. Проверки без сайта и БД."""
import unittest

from rema_parser import avito, records
from rema_parser.land_purpose import purpose


def card(title, attrs=""):
    text = f'<h1 itemprop="name">{title}</h1><ul data-marker="item-view/item-params">{attrs}</ul>'
    return avito._detail(text, "sale", "https://www.avito.ru/tomsk/zemelnye_uchastki/uchastok_123", kind="land")


class LandPurposeTests(unittest.TestCase):
    def test_title_only_avito(self):
        for suffix, expected in (("ИЖС", "ИЖС"), ("лпх", "ЛПХ"), ("СНТ, ДНП", "СНТ / ДНП"),
                                 ("промназначения", "Промышленное"), ("СНТ / ДНП", "СНТ / ДНП")):
            with self.subTest(suffix=suffix):
                title = f"Участок 12,5 сот. ({suffix})"
                row = card(title)
                self.assertEqual(row["area_m2"], 1250)
                self.assertEqual(row["land_vri"], expected)
                self.assertEqual(row["object_type"], "Земельный участок")
                self.assertIsNone(row["object_type_raw"])
                self.assertEqual(row["_land_vri_source"], "title")
                self.assertEqual(purpose({"category":"Земля","type":"Не указано","title":title}),expected)

    def test_nested_avito_label(self):
        row = card("Участок 6 сот. (личное подсобное хозяйство (лпх))")
        self.assertEqual(row["area_m2"],600)
        self.assertEqual(purpose(row),"ЛПХ")

    def test_category_not_equal_to_permitted_use(self):
        row = card("Участок 4 га (ИЖС)", "<li>Категория земель: Земли населённых пунктов</li>")
        self.assertEqual(row["object_type"],"Земли населённых пунктов")
        self.assertEqual(row["land_vri"],"ИЖС")
        self.assertEqual(purpose(row),"ИЖС")
        self.assertIsNone(purpose(dict(category="Земля",type="Земли населённых пунктов")))
        self.assertIsNone(purpose(dict(category="Земля",type="Производство")))

    def test_conflict_requires_review(self):
        row = card("Участок 1 га (ИЖС)", "<li>ВРИ: ЛПХ</li>")
        self.assertTrue(row["_land_vri_conflict"])
        self.assertEqual(row["land_vri"],"ЛПХ")
        self.assertIsNone(purpose(row))
        self.assertIsNone(purpose(dict(category="Земля",type="ИЖС",land_vri="ЛПХ")))
        self.assertIsNone(purpose(dict(category="Земля",description="ВРИ: ИЖС\nСтатус участка: ЛПХ")))

    def test_typed_values_preserve_specifics(self):
        row = card("Участок 1 га (СНТ, ДНП)", "<li>Разрешённое использование: СНТ</li>")
        self.assertEqual(row["land_vri"],"СНТ")
        self.assertEqual(row["_land_vri_source"],"parameters")
        self.assertEqual(purpose(row),"СНТ / ДНП")
        row = card("Участок 1 га", "<li>ВРИ: для размещения базы отдыха</li>")
        self.assertEqual(row["land_vri"],"Для размещения базы отдыха")
        self.assertIsNone(purpose(row))

    def test_ru09_and_cian(self):
        for raw, group in (("Под с/х деятельность","Сельскохозяйственное"),
                           ("Коммерческий участок","Коммерческое"),("Мичуринский участок","СНТ / ДНП")):
            self.assertEqual(purpose(dict(category="Земля",type=raw)),group)
        data = records.normalize_listing(dict(object_view="Земля",object_type_raw="Земельный участок",
                                              description="ВРИ: для индивидуального жилищного строительства."))
        self.assertEqual(data["land_vri"],"ИЖС")
        self.assertEqual(data["_land_vri_source"],"description")
        self.assertEqual(purpose(dict(category="Земля",type="Земли сельхозназначения",land_vri="Для ЛПХ")),"ЛПХ")

    def test_no_guessing_from_advertising_or_neighbours(self):
        for text in ("Возможно перевести в ИЖС", "Земельный участок в СНТ Вишня", "ВРИ: не ИЖС",
                     "ИЖС, ЛПХ на выбор", "По соседству ЛПХ", "Участок 1 га (не ИЖС)"):
            self.assertIsNone(purpose(dict(category="Земля",title=text,description=text)),text)
        self.assertIsNone(purpose(dict(category="Коммерческая",title="Участок (ИЖС)",land_vri="ИЖС")))
