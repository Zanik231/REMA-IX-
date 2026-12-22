"""Безопасность выдачи и карточек ru09 на локальном HTML."""
from datetime import date
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch

from rema_parser import ru09


CARD = (Path(__file__).parent / "fixtures/ru09_detail.html").read_text(encoding="utf-8")
LINK = '<a href="/realty?subaction=detail&amp;id={}">Описание</a>'


def listing(ext_id, *counts):
    return ('<table class="realty"><tr><td>' + LINK.format(ext_id) + '</td></tr></table>'
            + ''.join(f'<span class="realty_stat">(Найдено {count})</span>' for count in counts))


class Ru09RegressionTests(TestCase):
    def test_month_requires_labeled_total_matching_the_price_block(self):
        def period(description, **changes):
            record = ru09.new_record("123", "rent")
            record.update(description=description, price=54000, price_basis="total")
            record.update(changes)
            return ru09.finalize(record).get("rent_period")

        for text in ("Стоимость: 54 000р./мес. + свет", "Оплата за аренду 54 т.р в месяц",
                     "Офис • Арендная плата – 54 тыс. рублей в месяц"):
            self.assertEqual(period(text), "month")
        for text in ("Залог 54000 руб. в месяц", "Стоимость: 55000 ₽ в месяц",
                     "Цена: 54000 ₽/мес. за м²", "Цена: 54000 ₽/мес./м²",
                     "Стоимость: 54000 ₽/м² в месяц", "Арендная плата: 54000 ₽ в год",
                     "Цена: 54000 ₽ в месяц. Также есть тариф в год"):
            self.assertIsNone(period(text), text)
        text = "Арендная плата: 54000 ₽ в месяц"
        self.assertEqual(period(text, rent_period="year"), "year")
        self.assertIsNone(period(text, operation_kind="sale"))
        self.assertIsNone(period(text, price_basis="per_sqm"))
        self.assertIsNone(period(text, price=None))

    def test_formatted_vat_takes_precedence_over_description(self):
        extra = '<tr class="realty_detail_attr"><th>НДС:</th><td>Без <strong>НДС</strong></td></tr>'
        html = CARD.replace("</body>", f"<table>{extra}</table></body>").replace("кв.м", "м<sup>2</sup>")
        for engine in (ru09.etree, None):
            with self.subTest(engine=engine), patch.object(ru09, "etree", engine):
                row = ru09.parse_detail_html(html)
                self.assertIs(row["has_nds"], False)
                self.assertEqual(row["area_unit_raw"], "м2")

    def test_date_tooltip_also_works_in_attribute_row_with_header(self):
        html = CARD.replace('<tr><td>Опубликовано:</td><td class="realty_detail_date">01 ноября 2026',
                            '<tr class="realty_detail_attr"><th>Опубликовано:</th>'
                            '<td class="realty_detail_date" title="31.12.2025">сегодня')
        for engine in (ru09.etree, None):
            with self.subTest(engine=engine), patch.object(ru09, "etree", engine):
                row = ru09.parse_detail_html(html, reference_date=date(2026, 1, 1))
                self.assertEqual(row["date_published"], date(2025, 12, 31))
        self.assertIsNone(ru09.parse_ru_date("1 января 99999999999"))
        self.assertIsNone(ru09.parse_ru_date("сегодня в 00002:30"))

    def test_card_id_is_checked_before_fields_and_removal(self):
        canonical = '<link rel="canonical" href="/realty?subaction=detail&amp;id=123">'
        og = '<meta property="og:url" content="https://tomsk.ru09.ru/realty?id=123&amp;subaction=detail">'
        for engine in (ru09.etree, None):
            with self.subTest(engine=engine), patch.object(ru09, "etree", engine):
                html = CARD.replace("</head>", canonical + og + "</head>")
                self.assertEqual(ru09.parse_detail_html(html, expected_id="123")["page_state"], "ok")
                for tag in (canonical, og):
                    wrong = html.replace(tag, tag.replace("123", "456"))
                    for body in (wrong, wrong.replace("Опубликовано</td>", "Снято</td>")):
                        row = ru09._read_card(ru09.new_record("123"), body)
                        self.assertEqual(row["check_status"], ru09.STATUS_FAILED)
                        self.assertIn("другой ID", row["notes"][0])
                        self.assertNotIn("price", row)

    def test_related_items_counter_cannot_confirm_empty_section(self):
        page = ('<table><tr><td class="tableh1"><h3><a>Похожие варианты</a>'
                '<span class="realty_stat">(0)</span></h3></td></tr></table>')
        for engine in (ru09.etree, None):
            with self.subTest(engine=engine), patch.object(ru09, "etree", engine):
                self.assertEqual(ru09.parse_listing_page(page), ({}, None))
                self.assertEqual(ru09.parse_listing_page(page.replace("Похожие варианты", "Сдаю » Земля")), ({}, 0))
                related = page.replace("(0)", "(Найдено 0)")
                self.assertEqual(ru09.parse_listing_page(related), ({}, None))
                self.assertEqual(ru09.parse_listing_page(listing("1", 1) + related), ({"1": {}}, 1))

    def test_only_matching_section_can_confirm_listing_complete(self):
        for engine in (ru09.etree, None):
            for heading, complete in (("Сдаю»Земля", True), ("Продаю » Земля", False),
                                      ("Сдаю » Коммерческая", False)):
                for label, cards in (("0", {}), ("Найдено 1", {"123": {}})):
                    page = (f'<table><tr><td class="tableh1"><a>{heading}</a>'
                            f'<span class="realty_stat">({label})</span></td></tr></table>')
                    if cards:
                        page += listing("123")
                    with self.subTest(engine=engine, heading=heading, label=label), \
                            patch.object(ru09, "etree", engine), \
                            patch.object(ru09, "http_get", return_value=ru09.Fetch("ok", 200, page, None)):
                        self.assertEqual(ru09.crawl_listing(1, operation_kind="rent", object_view=ru09.VIEW_LAND),
                                         (cards, complete))

    def test_inconsistent_counts_preserve_ids_and_block_removal_checks(self):
        for engine in (ru09.etree, None):
            for pages in ((listing("1", 1, 2), listing("2", 2)),
                          (listing("1", 2), listing("2", 2, 3))):
                errors = []
                responses = [ru09.Fetch("ok", 200, page, None) for page in pages]
                with self.subTest(engine=engine, pages=pages), patch.object(ru09, "etree", engine), \
                        patch.object(ru09, "http_get", side_effect=responses), patch.object(ru09.time, "sleep"):
                    self.assertEqual(ru09.crawl_listing(2, errors=errors), ({"1": {}, "2": {}}, False))
                    self.assertTrue(errors)

    def test_listing_redirect_must_preserve_section_and_page(self):
        url = ru09.RU09_LIST_URLS["sale"] + "&page=3"
        with patch.object(ru09, "_session") as session:
            response = session.return_value.get.return_value
            response.status_code, response.history, response.encoding = 200, [302], "utf-8"
            for target in (ru09.RU09_DETAIL_URL.format(id=123), url.replace("otype=3", "otype=5"),
                           url.replace("&type=1", "&type=2"), url.replace("&page=3", ""),
                           url + "&agency=777", url.replace("www.tomsk.ru09.ru", "example.test")):
                with self.subTest(target=target):
                    response.url = target
                    self.assertEqual(ru09.http_get(url).kind, "failed")
            response.url = "https://tomsk.ru09.ru/realty?type=1&otype=3&page=3&perpage=50"
            self.assertEqual(ru09.http_get(url).kind, "ok")

    def test_repeated_links_are_parsed_once_and_ambiguous_ids_ignored(self):
        html = listing("12", 1).replace(LINK.format("12"), LINK.format("12") * 4 + LINK.format("13&amp;id="))
        with patch.object(ru09, "_detail_id", wraps=ru09._detail_id) as parse_id:
            self.assertEqual(ru09.parse_listing_page(html), ({"12": {}}, 1))
            self.assertEqual(parse_id.call_count, 2)
