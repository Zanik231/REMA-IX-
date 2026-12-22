"""Проверка фактов Qwen после попадания в кэш и повторной загрузки ru09."""
from decimal import Decimal
import unittest
from unittest.mock import Mock

from rema_parser.database import _matching_price_details
from rema_parser.description_ai import _apply_price
from rema_parser.records import RU09_SOURCE


def quote(**changes):
    row = dict(id_history=42, source=RU09_SOURCE, operation_kind="rent", _price_state="listed",
               price=Decimal("54000.00"), area_m2=Decimal("54.00"), price_basis="total",
               rent_period=None, source_price_per_m2=Decimal("1000.00"),
               source_price_per_m2_rent_period=None, description_text="Арендная плата: 54 000 ₽ в месяц")
    return {**row, **changes}


class RentAiTests(unittest.TestCase):
    def test_same_cached_answer_only_applies_to_matching_source_price(self):
        cursor = Mock()
        answer = {"rent_period": "month"}
        self.assertEqual(_apply_price(cursor, quote(), answer), answer)
        self.assertEqual(cursor.execute.call_args.args[1], ("total", "month", "month", 42))
        for changes in (dict(price=Decimal("55000.00")), dict(price_basis="per_sqm"),
                        dict(rent_period="year"), dict(description_text="Залог 54 000 ₽ в месяц"),
                        dict(description_text="Договор на месяц"), dict(_price_state="short_term"),
                        dict(_price_state="absent"), dict(operation_kind="sale")):
            with self.subTest(changes=changes):
                self.assertEqual(_apply_price(cursor, quote(**changes), answer), {})
        self.assertEqual(_apply_price(cursor, quote(), {"rent_period": "year"}), {})
        cursor.execute.assert_called_once()
        self.assertEqual(answer, {"rent_period": "month"})

    def test_period_of_independent_rate_is_not_assumed(self):
        for rate in ("12000", "5000"):
            cursor = Mock()
            row = quote(source_price_per_m2=Decimal(rate))
            self.assertEqual(_apply_price(cursor, row, {"rent_period": "month"}), {"rent_period": "month"})
            self.assertEqual(cursor.execute.call_args.args[1], ("total", "month", None, 42))

    def test_non_ru09_keeps_its_own_policy(self):
        for source in ("Авито", "Циан"):
            cursor = Mock()
            row = quote(source=source, description_text="Сдаётся помещение")
            self.assertEqual(_apply_price(cursor, row, {"rent_period": "year"}), {"rent_period": "year"})
            self.assertEqual(cursor.execute.call_args.args[1], ("total", "year", "year", 42))

    def test_previous_answer_is_checked_again_after_refresh(self):
        previous = (None, 42, Decimal("54000"), "total", "month", Decimal("1000"), None)
        current = quote(description="Арендная плата: 54 000 ₽ в месяц")
        self.assertEqual(_matching_price_details(current, previous)["rent_period"], "month")
        self.assertEqual(_matching_price_details(dict(current, price=55000), previous), {})
        self.assertEqual(_matching_price_details(dict(current, price_basis="per_sqm"), previous), {})
        stale = dict(current, description="Залог 54 000 ₽ в месяц")
        self.assertIsNone(_matching_price_details(stale, previous)["rent_period"])
        self.assertEqual(_matching_price_details(stale, previous, "Авито")["rent_period"], "month")
