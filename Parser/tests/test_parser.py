import csv
from datetime import date, datetime, timedelta, timezone
import json
import os
from pathlib import Path
import ast
import tempfile
import unittest
from unittest.mock import patch, MagicMock
import uuid
import zipfile

from rema_parser import parsing
from rema_parser.database import DbWriter, ensure_source_price_columns
from rema_parser.export import EXPORT_FIELDS, db_export_row, export_records
from rema_parser.settings import PROJECT_ROOT


def record(ext_id='test-1', **changes):
    result = parsing.new_record(ext_id, 'sale')
    result.update(title='Продам офис', object_type_raw='Офис', area_raw='100',
                  area_unit_raw='м2', price=1000000, district_raw='Кировский',
                  street='Тимакова', house_number='31/1', region='Томская область',
                  district_or_okrug='Городской округ г. Томск', settlement='г. Томск',
                  check_status=parsing.STATUS_FOUND)
    result.update(changes)
    return parsing.finalize(result)


class ParserTests(unittest.TestCase):
    def test_one_ruble_export_does_not_change_raw_observation(self):
        for basis in ('total', 'per_sqm'):
            listing = record()
            listing.update(price=1, price_basis=basis, source_price_per_m2=1,
                           source_price_per_m2_rent_period='month')
            row = db_export_row(listing)
            self.assertEqual(listing['price'], 1)
            for key in ('price_amount', 'source_price_per_m2', 'source_price_per_m2_rent_period'):
                self.assertIsNone(row['price_history.' + key])
        listing.update(price=5000)
        self.assertEqual(db_export_row(listing)['price_history.price_amount'], 5000)
        self.assertEqual(db_export_row(listing)['price_history.source_price_per_m2'], 1)

    def test_publication_date_uses_tomsk_midnight_in_export(self):
        for value in (date(2026, 12, 1), '2026-12-01'):
            with self.subTest(value=value):
                row = db_export_row(record(date_published=value))
                self.assertEqual(row['market_supply.date_publication'], '2026-12-01T00:00:00+07:00')
        self.assertIsNone(db_export_row(record(date_published='2026-02-31'))['market_supply.date_publication'])

    def test_bad_coordinates_are_discarded_as_a_pair(self):
        for lat, lon in ((56.5, None), (None, 84.9), (91, 84.9), (56.5, -181)):
            with self.subTest(lat=lat, lon=lon):
                listing = record(latitude=lat, longitude=lon)
                self.assertEqual((listing['latitude'], listing['longitude']), (None, None))
                row = db_export_row(dict(listing, latitude=lat, longitude=lon))
                self.assertEqual((row['address.latitude'], row['address.longitude']), (None, None))

    def test_all_sources_continue_after_collector_exception(self):
        from contextlib import redirect_stderr
        from io import StringIO
        from rema_parser import cli
        with tempfile.TemporaryDirectory() as logs, patch.dict(os.environ, {'REMA_LOG_DIR': logs}), \
                patch('sys.argv', ['parser', '--source', 'all', '--no-db']), redirect_stderr(StringIO()), \
                patch.object(cli, '_collect', side_effect=[RuntimeError('source error'), 0, 0]) as collect:
            self.assertEqual(cli.main(), 3)
        self.assertEqual([call.args[0] for call in collect.call_args_list], list(cli.SOURCES))

    def test_qwen_keeps_supported_facts_from_partial_response(self):
        from rema_parser.description_ai import extract

        session = MagicMock()
        session.post.return_value.json.return_value = {
            "done": True,
            "message": {"content": json.dumps({
                "has_separate_entrance": {"v": False, "s": 1},
                "power_kw": {"v": 20, "s": 3},
                "floor": {"v": None},
            })},
        }
        fields = ["has_separate_entrance", "power_kw", "floor", "ceiling_height_m"]
        evidence = {}
        result = extract(session, "http://localhost/api/chat", "qwen2.5:7b",
                         "Отдельного входа нет.\n15 кВт.", fields, 10, evidence=evidence)
        self.assertEqual(result, {"has_separate_entrance": False})
        self.assertEqual(evidence, {"has_separate_entrance": ["Отдельного входа нет."]})
        request = session.post.call_args.kwargs["json"]
        self.assertEqual(request["messages"][-1]["content"], "[1] Отдельного входа нет.\n[2] 15 кВт.")
        self.assertEqual(request["format"]["properties"]["power_kw"]["required"], ["v", "s"])

    def test_qwen_keeps_invalid_response_distinct_from_no_facts(self):
        from rema_parser.description_ai import _read_facts

        fields = ["power_kw"]
        self.assertEqual(_read_facts({"message": {"content": "{}"}}, ["Описание"], fields), {})
        with self.assertRaisesRegex(ValueError, "некорректный JSON"):
            _read_facts({"message": {"content": "{"}}, ["Описание"], fields)
        self.assertEqual(_read_facts({"message": {"content": '{"power_kw":{"v":true,"s":1}}'}},
                                     ["15 кВт"], fields), {})

    def test_qwen_rechecks_when_the_only_fact_in_the_first_response_is_invalid(self):
        from rema_parser.description_ai import extract_with_recheck

        invalid = {"message": {"content": '{"rooms":[{"name":"Кабинет","area":12,"s":9}]}'}}
        valid = {"message": {"content": '{"power_kw":{"v":15,"s":1}}'}}
        for second, expected in ((valid, {"power_kw": 15}), (invalid, {})):
            with self.subTest(second=second):
                session = MagicMock()
                session.post.return_value.json.side_effect = [invalid, second]
                result = extract_with_recheck(session, "http://ollama.test/api/chat", "qwen",
                                              "Выделено 15 кВт.", ["rooms", "power_kw"], 10)
                self.assertEqual(result, (expected, None))
                self.assertEqual(session.post.call_count, 2)

    def test_qwen_rechecks_only_fields_missing_after_the_first_response(self):
        from rema_parser.description_ai import extract_with_recheck

        session = MagicMock()
        session.post.return_value.json.side_effect = [
            {"message": {"content": '{"has_separate_entrance":{"v":false,"s":1}}'}},
            {"message": {"content": '{"power_kw":{"v":15,"s":2},"has_separate_entrance":{"v":true,"s":2}}'}},
        ]
        evidence = {}
        values, error = extract_with_recheck(
            session, "http://ollama.test/api/chat", "qwen", "Без отдельного входа.\n15 кВт.",
            ["has_separate_entrance", "power_kw"], 10, evidence=evidence)
        self.assertIsNone(error)
        self.assertEqual(values, {"has_separate_entrance": False, "power_kw": 15})
        self.assertEqual(evidence["power_kw"], ["15 кВт."])
        first, second = (call.kwargs["json"] for call in session.post.call_args_list)
        self.assertEqual(list(second["format"]["properties"]), ["power_kw"])
        self.assertEqual(first["messages"][-1], second["messages"][-1])
        self.assertIn("повторная проверка", second["messages"][0]["content"])

    def test_qwen_retries_503_and_reports_the_server_reason(self):
        from requests import HTTPError, Response
        from rema_parser import description_ai

        url = "http://ollama.test/api/chat"
        busy = Response()
        busy.url = url
        busy.status_code = 503
        busy._content = b'{"error":"server busy, please try again"}'
        ready = Response()
        ready.url = url
        ready.status_code = 200
        ready._content = b'{"message":{"content":"{}"}}'
        session = MagicMock()
        with patch.object(description_ai, "sleep") as delay:
            session.post.side_effect = [busy, ready]
            self.assertEqual(description_ai.extract(session, url, "qwen", "Описание", ["floor"], 10), {})
            delay.assert_called_once_with(3)
            session.post.side_effect = [busy, busy]
            with self.assertRaisesRegex(HTTPError, "503.*server busy"):
                description_ai.extract(session, url, "qwen", "Описание", ["floor"], 10)
        self.assertEqual(session.post.call_count, 4)

    def test_qwen_bypasses_the_system_proxy_for_its_lan_http_address(self):
        from rema_parser.description_ai import ollama_session

        url = "http://192.168.0.10:11434/api/chat"
        with patch.dict(os.environ, {"http_proxy": "http://proxy.test:8080", "no_proxy": ""}):
            with ollama_session(url) as session:
                self.assertEqual(session.merge_environment_settings(url, {}, None, None, None)["proxies"], {})
            url = "https://ollama.example.com/api/chat"
            with ollama_session(url) as session:
                self.assertTrue(session.trust_env)

    def test_qwen_accepts_new_fields_with_evidence_from_the_description(self):
        from rema_parser.description_ai import _description_fragments, _read_facts

        description = "Здание 2х этажное. Вода, отопление. Есть парковка. МАП — 65 000 ₽."
        response = {
            "floors_total": {"v": 2, "s": 1},
            "engineering": {"v": "вода, отопление", "s": 2},
            "logistics": {"v": "есть разгрузка", "s": 3},
            "monthly_income": {"v": 65000, "s": 4},
        }
        payload = {"message": {"content": json.dumps(response)}}
        self.assertEqual(_read_facts(payload, _description_fragments(description), list(response)),
                         {"floors_total": 2, "engineering": "вода, отопление", "monthly_income": 65000})

    def test_qwen_keeps_multiple_logistics_quotes_including_fragments_after_nine(self):
        from rema_parser.description_ai import extract

        fragments = ["Описание"] * 9 + ["Есть пандус для разгрузки.", "Парковка."]
        response = {"logistics": [
            {"v": "Парковка", "s": 11},
            {"v": "пандус для разгрузки", "s": 10},
            {"v": "Парковка", "s": 12},
            {"v": "Парковка", "s": 10},
        ]}
        session = MagicMock()
        session.post.return_value.json.return_value = {"message": {"content": json.dumps(response)}}
        evidence = {}
        self.assertEqual(extract(session, "http://ollama.test/api/chat", "qwen", "\n".join(fragments),
                                 ["logistics"], 10, evidence=evidence),
                         {"logistics": "пандус для разгрузки\nПарковка"})
        self.assertEqual(evidence, {"logistics": fragments[9:]})
        request = session.post.call_args.kwargs["json"]
        logistics = request["format"]["properties"]["logistics"]
        self.assertEqual(logistics["type"], "array")
        self.assertEqual(logistics["items"]["properties"]["s"]["maximum"], 11)
        self.assertTrue(request["messages"][1]["content"].endswith("[11] Парковка."))

    def test_qwen_rejects_rounded_power(self):
        from rema_parser.description_ai import _read_facts

        for quote, value, expected in (
            ("Выделено 15,5 кВт.", 15, {}),
            ("Выделено 15.5 кВт.", 16, {}),
            ("Выделено 15, 5 кВт.", 15.5, {}),
            ("Выделено 15,0 кВт.", 15, {"power_kw": 15}),
            ("Выделено 1 500 кВт.", 1500, {"power_kw": 1500}),
        ):
            with self.subTest(quote=quote, value=value):
                response = {"power_kw": {"v": value, "s": 1}}
                payload = {"message": {"content": json.dumps(response)}}
                self.assertEqual(_read_facts(payload, [quote], ["power_kw"]), expected)

    def test_qwen_requires_matching_power_in_kw_in_the_cited_fragment(self):
        from rema_parser.description_ai import _read_facts

        for quote, value, expected in (
            ("Две комнаты + подпол, отопление, 380 В, вытяжка.", 380, {}),
            ("Напряжение 380 V; мощность 15 кВт.", 380, {}),
            ("Напряжение 380 V; мощность 15 кВт.", 15, {"power_kw": 15}),
            ("Электричество: 380.", 380, {}),
            ("Расход — 380 кВт·ч.", 380, {}),
            ("Расход — 380 kWh.", 380, {}),
            ("Выделенная мощность 380 kW.", 380, {"power_kw": 380}),
        ):
            with self.subTest(quote=quote, value=value):
                response = {"power_kw": {"v": value, "s": 1}}
                payload = {"message": {"content": json.dumps(response)}}
                self.assertEqual(_read_facts(payload, [quote], ["power_kw"]), expected)

    def test_qwen_does_not_apply_a_floor_ceiling_height_to_a_building(self):
        from rema_parser.description_ai import _read_facts

        for fragments, expected in (
            (["Продаётся здание.", "В цоколе потолки 3 м.", "На втором этаже потолки 4 м."], {}),
            (["Продаётся здание.", "В цоколе потолки 3 м."], {}),
            (["Сдаётся помещение.", "Сдам цоколь с потолками 3 м."], {"ceiling_height_m": 3}),
            (["Продаётся здание.", "Во всём здании потолки 3 м."], {"ceiling_height_m": 3}),
        ):
            with self.subTest(fragments=fragments):
                payload = {"message": {"content": '{"ceiling_height_m":{"v":3,"s":2}}'}}
                self.assertEqual(_read_facts(payload, fragments, ["ceiling_height_m"]), expected)

    def test_qwen_keeps_address_abbreviations_and_checks_each_room_reference(self):
        from rema_parser.description_ai import _description_fragments, _read_facts

        fragments = _description_fragments("Адрес: г. Томск, ул. Ленина, 1.\n• Кабинет 12,5 м² • Кухня 10 м²")
        self.assertEqual(fragments, ["Адрес: г. Томск, ул. Ленина, 1.", "Кабинет 12,5 м²", "Кухня 10 м²"])
        response = {"rooms": [
            {"name": "Кабинет", "area": 12.5, "s": 2},
            {"name": "Кухня", "area": 10, "s": 2},
            {"name": "Кухня", "area": 10, "s": True},
        ]}
        payload = {"message": {"content": json.dumps(response)}}
        self.assertEqual(_read_facts(payload, fragments, ["rooms"]),
                         {"rooms": [{"name": "Кабинет", "area": 12.5, "floor": None}]})

    def test_qwen_excludes_wings_whole_floors_and_groups_from_rooms(self):
        from rema_parser.description_ai import _description_fragments, _read_facts

        description = ("Что входит: • крыло 1 этажа - 267, 9 м² • 2 этаж целиком - 426, 6 м² "
                       "• 3 этаж целиком - 426, 1 м² • помещения в цоколе - 229, 3 м² "
                       "• блок кабинетов 96 м² • Кабинет на 2 этаже - 12 м²")
        fragments = _description_fragments(description)
        rooms = [
            {"name": name, "area": area, "s": index}
            for index, (name, area) in enumerate((
                ("крыло 1   этажа", 267.9), ("2 этаж целиком", 426.6), ("3 этаж целиком", 426.1),
                ("помещения в цоколе", 229.3), ("блок кабинетов", 96),
            ), 2)
        ]
        evidence = {}
        payload = {"message": {"content": json.dumps({"rooms": rooms})}}
        self.assertEqual(_read_facts(payload, fragments, ["rooms"], evidence=evidence), {})
        self.assertEqual(evidence, {})
        rooms.append({"name": "Кабинет на 2 этаже", "area": 12, "floor": 2, "s": 7})
        payload["message"]["content"] = json.dumps({"rooms": rooms})
        self.assertEqual(_read_facts(payload, fragments, ["rooms"], evidence=evidence),
                         {"rooms": [{"name": "Кабинет на 2 этаже", "area": 12, "floor": 2}]})
        self.assertEqual(evidence["rooms"], ["Кабинет на 2 этаже - 12 м²"])

    def test_qwen_keeps_individually_listed_room_areas_even_when_the_model_omits_them(self):
        from rema_parser.description_ai import _read_facts

        quote = ("Есть свободные кабинеты, площадью: 23, 4, 34.4, 48.2 кв.м "
                 "Арендная ставка от 900 руб. за кв.м.")
        payload = {"message": {"content": "{}"}}
        evidence = {}
        self.assertEqual(_read_facts(payload, [quote], ["rooms"], evidence=evidence),
                         {"rooms": [{"name": "Кабинет", "area": area, "floor": None}
                                    for area in (23.4, 34.4, 48.2)]})
        self.assertTrue(all(fragment == quote for fragment in evidence["rooms"]))
        for excluded in ("С кабинетами от 14 до 60 кв.м.", "Кабинеты площадью от 14 до 60 кв.м.",
                         "Блок с кабинетами площадью: 14, 60 кв.м.",
                         "Два кабинета общей площадью 60 кв.м."):
            with self.subTest(excluded=excluded):
                self.assertEqual(_read_facts(payload, [excluded], ["rooms"]), {})

    def test_qwen_uses_the_same_empty_fields_for_excel_and_the_queue(self):
        from rema_parser.description_ai import FIELDS, missing_fields
        from rema_parser.qwen_sample import FIELDS_RU

        self.assertEqual(set(FIELDS), set(FIELDS_RU))
        values = {"operation_kind": "sale", "object_view": "Земля", "floor": 0, "has_nds": False, "street": " "}
        missing = missing_fields(values)
        self.assertNotIn("street", missing)
        self.assertIn("land_vri", missing)
        self.assertIn("rooms", missing)
        self.assertNotIn("floor", missing)
        self.assertNotIn("has_nds", missing)
        self.assertNotIn("rent_period", missing)

    def test_relative_and_numeric_publication_dates(self):
        today = date(2026, 1, 1)
        for text, expected in (
            ('Добавлено сегодня', today), ('Опубликовано: Сегодня в 09:30', today),
            ('Добавлено вчера,', None), ('вчера', date(2025, 12, 31)),
            ('позавчера', date(2025, 12, 30)),
            ('09.11.2026 16:03:58', date(2026, 11, 9)),
            ('09 ноября 2026', date(2026, 11, 9)),
            ('2026-11-09', date(2026, 11, 9)),
            ('31 февраля 2026', None), ('сегодня в 25:00', None),
            ('Описание: добавлено сегодня', None),
        ):
            with self.subTest(text=text):
                self.assertEqual(parsing.parse_ru_date(text, today), expected)
        with patch.object(parsing, 'now_dt', return_value=datetime(2025, 12, 31, 20, tzinfo=timezone.utc)):
            self.assertEqual(parsing.parse_ru_date('сегодня'), today)

    def test_publication_label_and_exact_tooltip(self):
        html = self.detail_html()
        html = html.replace('</body>', '<table><tr><td>Добавлено:</td><td class="realty_detail_date" tooltip="31.12.2025 23:45:00">Добавлено сегодня</td></tr></table></body>')
        # Удаляем исходную строку публикации, сохраняя статус и дату истечения.
        soup = parsing.make_soup(html)
        for cell in soup.select('td.realty_detail_date'):
            if cell.find_previous_sibling('td').get_text(strip=True) == 'Опубликовано:':
                cell.parent.decompose()
        self.assertEqual(parsing.parse_detail_html(str(soup))['date_published'], date(2025, 12, 31))
        html = str(soup).replace(' tooltip="31.12.2025 23:45:00"', '')
        with patch.object(parsing, 'now_dt', return_value=datetime(2026, 1, 1, tzinfo=parsing.TOMSK_TIMEZONE)):
            self.assertEqual(parsing.parse_detail_html(html)['date_published'], date(2026, 1, 1))

    def test_live_address_and_floor_variants(self):
        for text, expected in (
            ('ул. Мичурина д. 110 стр. 17', ('Мичурина', '110 стр. 17')),
            ('Мокрушина 9 стр30', ('Мокрушина', '9 стр30')),
            ('ЛПК 2-й поселок 111 стр3', ('ЛПК 2-й поселок', '111 стр3')),
            ('ул. Мира 5 корп. 2', ('Мира', '5 корп. 2')),
            ('пос. Аэропорт, 5/1', (None, '5/1')),
            ('пос. Светлый, пос. Светлый 17/11', (None, '17/11')),
        ):
            self.assertEqual(parsing.split_address(text), expected)
        html = self.detail_html().replace('цоколь с окнами', 'цоколь без окон')
        self.assertEqual(parsing.parse_detail_html(html)['floor'], 0)
        self.assertIsNone(parsing._floor('Весь дом'))
        for raw, expected in (('Офисное', 'Офис'), ('Складское', 'Склад'),
                              ('Торговые', 'Торговля'), ('Производственные', 'Производство'),
                              ('Производственно-складские', 'Производственно-складские'),
                              ('Торгово-офисные', 'Торгово-офисные')):
            self.assertEqual(parsing.finalize({'object_type_raw': raw})['object_type'], expected)

    def detail_html(self):
        return (PROJECT_ROOT / 'tests/fixtures/ru09_detail.html').read_text(encoding='utf-8')

    def test_detail_fields_and_no_inference_from_prose(self):
        detail = parsing.parse_detail_html(self.detail_html())
        rec = parsing.new_record('123')
        rec.update(detail, check_status=parsing.STATUS_FOUND)
        rec = parsing.finalize(rec)
        self.assertEqual(rec['page_state'], 'ok')
        self.assertEqual(rec['operation_kind'], 'rent')
        self.assertEqual(rec['area_m2'], 75.6)
        self.assertEqual(rec['floor'], 0)
        self.assertEqual(rec['floors_total'], 9)
        self.assertEqual(rec['wall_material'], 'Кирпич')
        self.assertEqual(rec['street'], 'Иркутский тракт')
        self.assertEqual(rec['house_number'], '12')
        self.assertEqual(rec['region'], 'Томская область')
        self.assertEqual(rec['district_or_okrug'], 'Октябрьский район')
        self.assertEqual(rec['settlement'], 'г.Томск')
        self.assertEqual((rec['price'], rec['price_basis'], rec['rent_period']), (1200, 'per_sqm', 'year'))
        self.assertIn('100 кВт', rec['description'])
        self.assertIs(rec['has_nds'], True)
        for key in ('power_kw', 'ceiling_height_m', 'has_separate_entrance',
                    'has_security', 'is_gab', 'monthly_income', 'building_year',
                    'cadastral_number', 'deal_type'):
            self.assertNotIn(key, rec)

    def test_default_region_is_tomsk_oblast(self):
        self.assertEqual(parsing.finalize({})['region'], 'Томская область')
        self.assertEqual(parsing.finalize({'region': 'Новосибирская область'})['region'],
                         'Новосибирская область')

    def test_district_from_detail_page_is_saved(self):
        rec = parsing.finalize({'district_raw': 'Советский район'})
        self.assertEqual(rec['district_or_okrug'], 'Советский район')
        rec = parsing.finalize({'district_raw': 'Советский район',
                                'district_or_okrug': 'Городской округ г. Томск'})
        self.assertEqual(rec['district_or_okrug'], 'Советский район')
        self.assertNotIn('district_or_okrug', parsing.finalize({'district_raw': 'Северск'}))

    def test_settlement_from_address(self):
        for address, expected in (
            ('пос. Зональная Станция, Солнечная 21з', 'пос. Зональная Станция'),
            ('Совхозная (село Зоркальцево) уч.20', 'с. Зоркальцево'),
            ('Чапаева 50а (село Мельниково)', 'с. Мельниково'),
            ('пос. Кисловка, Пограничный переулок 81', 'пос. Кисловка'),
            ('г.Колпашево, ул. Кирова 2', 'г. Колпашево'),
            ('Северск, ул. Ленина 1', 'г. Северск'),
            ('пос. Аэропорт 5/1', 'пос. Аэропорт'),
            ('село Кожевниково Томская область', 'с. Кожевниково'),
            ('д. Кандинка, ул. Новая 3', 'д. Кандинка'),
            ('рабочий посёлок Белый Яр', 'рп. Белый Яр'),
            ('Томская область, с. Кривошеино, ул. Заводская,13А/2', 'с. Кривошеино'),
        ):
            self.assertEqual(parsing.settlement_from_address(address), expected, address)

    def test_settlement_prefers_explicit_field_and_ignores_noise(self):
        rec = parsing.finalize({'settlement': 'пос. Кисловка', 'address_raw': 'Северск'})
        self.assertEqual(rec['settlement'], 'пос. Кисловка')
        for address in ('Фрунзе проспект 25 (Гоголя 30)', 'Осенняя (Красная Горка) 12',
                        'микрорайон Левобережный Лайф', 'Томская область',
                        'Советская 12'):
            self.assertNotIn('settlement', parsing.finalize({'address_raw': address}))

    def test_tomsk_city_district_defaults_settlement(self):
        for district in ('Советский район', 'Ленинский район',
                         'Октябрьский район', 'Кировский район'):
            self.assertEqual(parsing.finalize({'district_raw': district})['settlement'],
                             'г.Томск')
        self.assertNotIn('settlement', parsing.finalize({'district_raw': 'Томский район'}))

    def test_meta_and_plain_text_are_not_fallbacks(self):
        html = '<meta name="description" content="Продам офис площадью 100 м2">'
        html += '<p>Объявление № 123 1000000 руб. Опубликовано. Тип объекта: офис.</p>'
        self.assertEqual(parsing.parse_detail_html(html), {'page_state': 'invalid'})
        with patch.object(parsing, 'http_get', return_value=parsing.Fetch('ok', 200, html, None)), patch.object(parsing.time, 'sleep'):
            rec = parsing.process_one('123', 'Продам офис 100 м2', operation_kind='sale')
        self.assertEqual(rec['check_status'], parsing.STATUS_FAILED)
        self.assertNotIn('area_m2', rec)

    def test_missing_price_and_area_stay_empty(self):
        html = self.detail_html().replace('class="realty_detail_price inline"', 'class="unrelated"')
        html = html.replace('Общая площадь', 'Неизвестное поле')
        rec = parsing.finalize(parsing.parse_detail_html(html))
        self.assertNotIn('price', rec)
        self.assertIsNone(rec['area_m2'])

    def test_status_and_category_are_structured(self):
        html = self.detail_html()
        self.assertEqual(parsing.parse_detail_html(html.replace('otype=3', 'otype=1'))['page_state'], 'not_target')
        for status, state in (('Снято с публикации', 'removed'), ('На модерации', 'invalid'),
                              ('Неизвестный статус', 'invalid')):
            changed = html.replace('Опубликовано</td>', status + '</td>')
            self.assertEqual(parsing.parse_detail_html(changed)['page_state'], state)

    def test_process_one_http_error_has_no_card_fallback(self):
        for kind, status in (('failed', parsing.STATUS_FAILED), ('gone', parsing.STATUS_UNAVAILABLE)):
            with patch.object(parsing, 'http_get', return_value=parsing.Fetch(kind, 404, None, 'error')), patch.object(parsing.time, 'sleep'):
                rec = parsing.process_one('123', 'Продам офис 100 м2. Цена 1000', operation_kind='sale')
            self.assertEqual(rec['check_status'], status)
            self.assertNotIn('price', rec)

    def test_process_one_reads_detail_fields(self):
        with patch.object(parsing, 'http_get', return_value=parsing.Fetch('ok', 200, self.detail_html(), None)), patch.object(parsing.time, 'sleep'):
            rec = parsing.process_one('123', 'Продам склад 999 м2')
        self.assertEqual(rec['check_status'], parsing.STATUS_FOUND)
        self.assertEqual(rec['operation_kind'], 'rent')
        self.assertEqual(rec['object_type'], 'Офис')
        self.assertEqual(rec['area_m2'], 75.6)

    def test_price_field_units_and_ambiguity(self):
        for text, expected in (
            ('1 200 руб. за м² в год', (1200, 'per_sqm', 'year')),
            ('45 000 руб./мес.', (45000, 'total', 'month')),
            ('45,5 т.р.', (45500, 'total', None)),
            ('45000 руб.', (45000, 'total', None)),
            ('98,2 тыс.руб. за сотку', (982, 'per_sqm', None)),
            ('20 000 руб./сотка в год', (200, 'per_sqm', 'year')),
        ):
            with self.subTest(text=text):
                price = parsing.parse_price(text)
                self.assertEqual((price['price'], price['price_basis'], price['rent_period']), expected)
        for text in ('Цена: 100 руб.', '100 руб. Залог за месяц', '100 долларов', '100-200 руб.', 'nan руб.'):
            self.assertEqual(parsing.parse_price(text), {})

    def test_listing_only_uses_realty_table_links(self):
        html = '<div class="special_list_wrapper"><a href="/realty?subaction=detail&amp;id=999">Офис</a></div>'
        html += '<span class="realty_stat"></span><span class="realty_stat">(Найдено 2)</span><table class="realty"><tr><td>'
        html += '<a href="/realty?id=123&amp;subaction=detail">Описание 999 кВт</a>'
        html += '<a href="/realty?subaction=detail&amp;id=456">Офис</a>'
        html += '<a href="https://example.com/realty?subaction=detail&amp;id=789">Чужая ссылка</a>'
        html += '</td></tr></table>'
        self.assertEqual(parsing.parse_listing_page(html), ({'123': {}, '456': {}}, 2))

    def test_incomplete_listing_does_not_confirm_removals(self):
        with patch.object(parsing, 'http_get', return_value=parsing.Fetch('ok', 200, '<html>captcha</html>', None)):
            self.assertEqual(parsing.crawl_listing(3), ({}, False))
        html = '<span class="realty_stat">(Найдено 0)</span>'
        with patch.object(parsing, 'http_get', return_value=parsing.Fetch('ok', 200, html, None)):
            self.assertEqual(parsing.crawl_listing(3), ({}, True))
        html = '<td class="tableh1">Сдаю » Земля <span class="realty_stat">(0)</span></td>'
        with patch.object(parsing, 'http_get', return_value=parsing.Fetch('ok', 200, html, None)):
            self.assertEqual(parsing.crawl_listing(3, operation_kind='rent', object_view='Земля'),
                             ({}, True))

    def test_ru09_land_uses_plot_area_without_building_type(self):
        html = """
        <table><tr><td class="navigation"><a href="/realty?type=1&amp;otype=5">Земля</a></td></tr>
        <tr class="realty_detail_attr"><td>Площадь участка</td><td>11.1&nbsp;сот</td></tr>
        <tr class="realty_detail_attr"><td>Тип участка</td><td>Земельный участок</td></tr></table>
        <div class="realty_detail_price">1 090 000 руб. (98,2 тыс.руб. за сотку)</div>
        """
        with patch.object(parsing, 'http_get', return_value=parsing.Fetch('ok', 200, html, None)), \
                patch.object(parsing.time, 'sleep'):
            rec = parsing.process_one('123', '')
        self.assertEqual(rec['check_status'], parsing.STATUS_FOUND)
        self.assertEqual(rec['area_m2'], 1110)
        self.assertEqual(rec['source_price_per_m2'], 982)
        self.assertEqual(db_export_row(rec)['price_history.source_price_per_m2'], 982)
        self.assertEqual(rec['object_type'], 'Земельный участок')
        self.assertEqual(db_export_row(rec)['object_view.name'], 'Земля')

    def test_avito_and_cian_land_cards(self):
        from rema_parser import avito, cian

        html = """
        <h1 itemprop="name">Участок, 10 сот.</h1>
        <ul data-marker="item-view/item-params"><li>Площадь, сот.: 10</li></ul>
        """
        url = 'https://www.avito.ru/tomsk/zemelnye_uchastki/uchastok_123'
        avito_record = avito._detail(html, 'sale', url, kind='land')
        self.assertEqual((avito_record['object_view'], avito_record['area_m2']), ('Земля', 1000))
        offer = {'fullUrl': 'https://tomsk.cian.ru/sale/suburban/123/', 'category': 'landSale', 'landArea': 10}
        cian_record = cian._record(offer, 'sale', kind='land')
        self.assertEqual((cian_record['object_view'], cian_record['area_m2']), ('Земля', 1000))
        self.assertIsNone(cian._record({**offer, 'category': 'houseSale'}, 'sale', kind='land'))

    def test_ai_requests_spec_land_only_for_land(self):
        from rema_parser.description_ai import LAND_FIELDS, missing_fields

        for view in ('Коммерческая', 'Жилая', 'Сооружения'):
            fields = missing_fields({'object_view': view, 'operation_kind': 'sale'})
            self.assertIn('cadastral_number', fields)
            self.assertFalse(LAND_FIELDS.keys() & set(fields))

    def test_unknown_numeric_fields_and_addresses(self):
        self.assertEqual(parsing.to_float('75, 6'), 75.6)
        for value in ('площадь 100', '1-2', 'NaN', 'Infinity', ''):
            self.assertIsNone(parsing.to_float(value))
        self.assertIsNone(parsing.area_to_m2(10, 'неизвестно'))
        self.assertEqual(parsing.split_address('Тимакова 31/1'), ('Тимакова', '31/1'))
        self.assertEqual(parsing.split_address('д. Кандинка, ул. Новая 3'), ('Новая', '3'))

    def test_no_regex_imports_in_active_python_code(self):
        files = [PROJECT_ROOT / 'parser.py']
        for directory in ('rema_parser', 'scripts', 'tests'):
            files.extend((PROJECT_ROOT / directory).rglob('*.py'))
        for path in files:
            tree = ast.parse(path.read_text(encoding='utf-8-sig'))
            for node in ast.walk(tree):
                modules = [item.name for item in node.names] if isinstance(node, ast.Import) else [node.module] if isinstance(node, ast.ImportFrom) else []
                self.assertFalse({'re', 'regex'}.intersection(modules), str(path))

    def test_no_details_rejected_before_database_access(self):
        from rema_parser import cli
        with patch('sys.argv', ['parser', '--no-details']), patch.object(cli, 'DbWriter') as db:
            self.assertEqual(cli.main(), 2)
        db.assert_not_called()

    def test_removal_checks_only_completed_operation(self):
        from rema_parser import cli
        db = MagicMock()
        db.stats = {'errors': 0}
        db.active_external_ids.return_value = {'sale-gone'}
        with tempfile.TemporaryDirectory() as logs, patch.dict(os.environ, {'REMA_LOG_DIR': logs}), \
                patch('sys.argv', ['parser', '--operation', 'both']), \
                patch.object(cli, '_deduplicate', return_value=0), \
                patch.object(cli, 'DbWriter', return_value=db), \
                patch.object(parsing, 'crawl_listing', side_effect=[
                    ({'sale-1': 'card'}, True), ({'rent-1': 'card'}, False),
                    ({'land-1': 'card'}, False), ({}, True),
                ]), patch.object(parsing, 'process_one', side_effect=lambda ext, text, details, op, *, object_view:
                                 record(ext, operation_kind=op, object_view=object_view)) as process:
            self.assertEqual(cli.main(), 0)
        self.assertEqual([(call.args[0], call.kwargs['object_view']) for call
                          in db.active_external_ids.call_args_list],
                         [('sale', 'Коммерческая'), ('rent', 'Земля')])
        self.assertEqual({call.args[0] for call in process.call_args_list},
                         {'sale-1', 'rent-1', 'land-1', 'sale-gone'})

    def test_rent_limit_does_not_check_removals(self):
        from rema_parser import cli
        db = MagicMock()
        db.stats = {'errors': 0}
        with tempfile.TemporaryDirectory() as logs, patch.dict(os.environ, {'REMA_LOG_DIR': logs}), \
                patch('sys.argv', ['parser', '--property-type', 'commercial', '--operation', 'rent', '--limit', '1']), \
                patch.object(cli, '_deduplicate', return_value=0), \
                patch.object(cli, 'DbWriter', return_value=db), \
                patch.object(parsing, 'crawl_listing', return_value=({'rent-1': 'card'}, True)) as crawl, \
                patch.object(parsing, 'process_one', return_value=record('rent-1', operation_kind='rent')):
            self.assertEqual(cli.main(), 0)
        crawl.assert_called_once_with(parsing.PAGES_RU09, 1, 'rent', object_view='Коммерческая', errors=[])
        db.active_external_ids.assert_not_called()

    def test_export_columns_exist_in_schema(self):
        schema = (PROJECT_ROOT / 'sql/DB.sql').read_text(encoding='utf-8')
        tables = {}
        for chunk in schema.split('CREATE TABLE ')[1:]:
            table, _, body = chunk.partition(' (')
            body = body.split(');', 1)[0]
            tables[table] = {line.strip().split()[0] for line in body.splitlines() if line.strip()}
        for name in EXPORT_FIELDS:
            table, column = name.split('.')
            self.assertIn(column, tables[table], name)
        self.assertEqual(set(db_export_row(record())), set(EXPORT_FIELDS))

    def test_calculates_price_per_m2_from_total(self):
        html = self.detail_html().replace('1 200 руб. за м<sup>2</sup> в год',
                                          '45 000 руб./мес. (999 руб./м²)')
        with patch.object(parsing, 'http_get', return_value=parsing.Fetch('ok', 200, html, None)), \
                patch.object(parsing.time, 'sleep'):
            rec = parsing.process_one('123', '', operation_kind='rent')
        self.assertEqual(rec['price'], 45000)
        self.assertEqual(rec['rent_period'], 'month')
        self.assertEqual(rec['price_per_m2'], 595.24)
        self.assertEqual(rec['source_price_per_m2'], 999)
        self.assertEqual(rec['source_price_per_m2_rent_period'], 'month')
        self.assertEqual(db_export_row(rec)['price_history.source_price_per_m2'], 999)
        self.assertEqual(db_export_row(rec)['price_history.source_price_per_m2_rent_period'], 'month')
        explicit_year = parsing.finalize(dict(rec, source_price_per_m2_rent_period='year'))
        self.assertEqual(explicit_year['source_price_per_m2_rent_period'], 'year')
        unspecified = parsing.finalize(dict(rec, rent_period=None, source_price_per_m2_rent_period=None))
        self.assertIsNone(unspecified['source_price_per_m2_rent_period'])
        self.assertNotIn('price_per_m2', db_export_row(rec))
        land = record(area_raw='10', area_unit_raw='соток', price_basis='total')
        self.assertEqual(land['price_per_m2'], 1000)
        self.assertIsNone(land['source_price_per_m2'])
        for changes in ({'price_basis': 'per_sqm'}, {'area_raw': None},
                        {'area_raw': 0}, {'price': None}):
            with self.subTest(changes=changes):
                self.assertIsNone(parsing.finalize(dict(rec, **changes))['price_per_m2'])

    def test_reads_ru09_source_rate_from_adjacent_price_cell(self):
        html = self.detail_html().replace(
            '<div class="realty_detail_price inline">1 200 руб. за м<sup>2</sup> в год</div>',
            """
            <div class="realty_detail_price">200 000 руб.</div>
            <table class="realty_detail_additional_block">
              <tr><td><strong>Условия</strong></td></tr>
              <tr><td><table><tr>
                <td><div class="realty_detail_price inline">200 000 руб.</div></td>
                <td>(620 руб. за м<sup>2</sup>). Коммунальные услуги НЕ входят в цену.</td>
              </tr></table></td></tr>
            </table>
            """,
        )
        for detail_nodes in (parsing.etree, None):
            with self.subTest(accelerated=detail_nodes is not None), patch.object(
                    parsing, "etree", detail_nodes):
                with patch.object(parsing, "http_get", return_value=parsing.Fetch("ok", 200, html, None)), \
                        patch.object(parsing.time, "sleep"):
                    rec = parsing.process_one("4955389", "", operation_kind="rent")
                self.assertEqual(rec["price"], 200_000)
                self.assertEqual(rec["source_price_per_m2"], 620)
                self.assertNotEqual(rec["price_per_m2"], 620)
                self.assertEqual(db_export_row(rec)["price_history.source_price_per_m2"], 620)

    def test_reads_ru09_rate_after_repeated_price_in_same_cell(self):
        html = self.detail_html().replace(
            '<div class="realty_detail_price inline">1 200 руб. за м<sup>2</sup> в год</div>',
            """
            <div class="realty_detail_price">12 500 руб.</div>
            <table class="realty_detail_additional_block">
              <tr><td><strong>Условия</strong></td></tr>
              <tr><td><div class="realty_detail_price inline">12 500 руб.</div>
                (1 470 руб. за м<sup>2</sup>). Коммунальные услуги входят в цену.
              </td></tr>
            </table>
            """,
        )
        for detail_nodes in (parsing.etree, None):
            with self.subTest(accelerated=detail_nodes is not None), patch.object(
                    parsing, "etree", detail_nodes):
                details = parsing.parse_detail_html(html)
                self.assertEqual(details["price"], 12500)
                self.assertEqual(details["source_price_per_m2"], 1470)

    def test_avito_partial_rent_with_split_price_label(self):
        from rema_parser import avito

        html = """
        <h1 data-marker="item-view/title-info">Свободного назначения, 160 м²</h1>
        <ul data-marker="item-view/item-params"><li>Общая площадь: 2000 м²</li>
        <li>Аренда части: возможна</li></ul>
        <div><span data-marker="item-view/item-price">399 ₽</span></div>
        <div>в месяц <span>за м<sup>2</sup></span></div>
        <div>798 000 ₽ в месяц</div>
        """
        url = "https://www.avito.ru/seversk/kommercheskaya_nedvizhimost/pomeschenie_7300867241"
        record = avito._detail(html, "rent", url)
        self.assertEqual((record["price"], record["price_basis"], record["rent_period"]),
                         (399, "per_sqm", "month"))
        self.assertEqual(record["area_m2"], 160)

    def test_reads_source_rate_from_avito_and_cian(self):
        from rema_parser import avito, cian

        html = """
        <h1 data-marker="item-view/title-info">Офис, 75 м²</h1>
        <span data-marker="item-view/item-price">45 000 ₽</span><span>999,50 ₽/м² в год</span>
        """
        url = 'https://www.avito.ru/tomsk/kommercheskaya_nedvizhimost/ofis_123'
        listing = avito._detail(html, 'rent', url)
        self.assertEqual(listing['price_per_m2'], 600)
        self.assertEqual(listing['source_price_per_m2'], 999.5)
        self.assertEqual(listing['source_price_per_m2_rent_period'], 'year')
        offer = {
            'fullUrl': 'https://tomsk.cian.ru/rent/commercial/123/',
            'category': 'officeRent', 'totalArea': 75,
            'bargainTerms': {'priceRur': 999.5, 'priceType': 'squareMeter', 'period': 'year'},
        }
        listing = cian._record(offer, 'rent')
        self.assertIsNone(listing['price_per_m2'])
        self.assertEqual(listing['source_price_per_m2'], 999.5)
        self.assertEqual(listing['source_price_per_m2_rent_period'], 'year')

    def test_export_omits_inferred_fields_and_defaults(self):
        row = db_export_row(record(description='100 кВт', power_kw=100, has_security=True, has_nds=True))
        for column in ('market_supply.description_text', 'spec_building.power_kwt',
                       'spec_building.is_has_security'):
            self.assertNotIn(column, row)
        self.assertIs(row['spec_market_deal.has_nds'], True)
        row = db_export_row(dict(check_status=parsing.STATUS_FOUND))
        self.assertIsNone(row['market_supply.source_area_unit'])
        self.assertIsNone(row['region.name'])
        row = db_export_row(record(check_status=parsing.STATUS_FAILED))
        self.assertIsNone(row['price_history.price_amount'])
        self.assertIsNone(row['object_profile.total_area'])

    def test_export_creates_directory_and_utf8_csv(self):
        with tempfile.TemporaryDirectory() as tmp:
            with patch('rema_parser.export.PROJECT_ROOT', Path(tmp)):
                export_records([record()], 'nested/sample')
            prefix = Path(tmp) / 'exports/nested/sample'
            with prefix.with_suffix('.csv').open(encoding='utf-8-sig', newline='') as stream:
                reader = csv.DictReader(stream, delimiter=';')
                self.assertEqual(reader.fieldnames, EXPORT_FIELDS)
                rows = list(reader)
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]['source_platform.name'], 'Ру09')
            data = json.loads(prefix.with_suffix('.json').read_text(encoding='utf-8'))
            self.assertEqual(data[0]['district_or_okrug.name'], 'Кировский район')

    def test_xlsx_keeps_house_number_as_text(self):
        with tempfile.TemporaryDirectory() as tmp:
            with patch('rema_parser.export.PROJECT_ROOT', Path(tmp)):
                export_records([record(house_number='19/1')], 'excel/sample')
            path = Path(tmp) / 'exports/excel/sample.xlsx'
            self.assertTrue(path.exists())
            with zipfile.ZipFile(path) as archive:
                self.assertIn('xl/worksheets/sheet1.xml', archive.namelist())
                sheet = archive.read('xl/worksheets/sheet1.xml').decode('utf-8')
        self.assertIn('<c r="S2" t="inlineStr"><is>'
                      '<t xml:space="preserve">19/1</t></is></c>', sheet)
        from xml.etree import ElementTree
        ElementTree.fromstring(sheet)


@unittest.skipUnless(os.getenv('REMA_TEST_DSN'), 'Set REMA_TEST_DSN to an isolated PostgreSQL database')
class DatabaseTests(unittest.TestCase):
    def setUp(self):
        import psycopg2
        from psycopg2 import sql
        self.schema_name = 'rema_test_' + uuid.uuid4().hex
        self.admin = psycopg2.connect(os.environ['REMA_TEST_DSN'])
        self.admin.autocommit = True
        with self.admin.cursor() as cur:
            cur.execute(sql.SQL('CREATE SCHEMA {}').format(sql.Identifier(self.schema_name)))
            cur.execute(sql.SQL('SET search_path TO {}').format(sql.Identifier(self.schema_name)))
            cur.execute((PROJECT_ROOT / 'sql/DB.sql').read_text(encoding='utf-8'))
        self.writer = DbWriter({'dsn': os.environ['REMA_TEST_DSN'],
                                'options': f'-c search_path={self.schema_name}'})

    def tearDown(self):
        from psycopg2 import sql
        self.writer.close()
        with self.admin.cursor() as cur:
            cur.execute(sql.SQL('DROP SCHEMA {} CASCADE').format(sql.Identifier(self.schema_name)))
        self.admin.close()

    def scalar(self, query):
        self.writer.cur.execute(query)
        return self.writer.cur.fetchone()[0]

    def test_market_existing_rent_without_period_can_be_reviewed_without_modifying_history(self):
        from rema_parser import market, market_analysis
        config = {'dsn': os.environ['REMA_TEST_DSN'], 'options': f'-c search_path={self.schema_name}'}
        source = record('508', operation_kind='rent', price=60000, price_basis='total',
                        source_price_per_m2=600, description='Ставка аренды: 600 ₽/м² в месяц')
        self.assertEqual(source["rent_period"],"month")
        # Имитация записи, загруженной до обновления.
        source.update(rent_period=None,source_price_per_m2_rent_period=None)
        self.writer.save(source)
        self.writer.commit()
        now = market.now_dt().astimezone(market.TOMSK_TIMEZONE)
        rows = market.snapshot(config,now)
        market_analysis.evaluate(rows)
        row, = rows
        self.assertEqual(row["rent_hint"],dict(period="month",source="description_rate"))
        self.assertIsNone(row["period"])
        self.assertIsNone(row["unit"])
        self.assertNotIn(source['description'],market.render(rows,now,[]))
        self.assertIsNone(self.scalar('SELECT rent_period FROM price_history'))

    def test_market_events_report_and_return(self):
        from rema_parser import market
        config = {'dsn': os.environ['REMA_TEST_DSN'], 'options': f'-c search_path={self.schema_name}'}
        self.writer.save(record('51', description='Старая версия', has_nds=False))
        self.writer.save(record('51', description='Старая версия', has_nds=False))
        self.writer.save(record('51', description='Новая версия', area_raw='200', price=450000,
                                has_nds=True, house_number='25'))
        self.writer.commit()
        self.assertEqual(self.scalar('SELECT count(*) FROM listing_change'), 2)
        delta = self.scalar("SELECT changes FROM listing_change WHERE kind='edit'")
        self.assertEqual(delta['area'], [100, 200])
        self.assertEqual(delta['vat'], [False, True])
        self.assertIn('address', delta)
        self.assertEqual(delta['description'][0], 'Старая версия')
        now = market.now_dt().astimezone(market.TOMSK_TIMEZONE)
        row, = market.snapshot(config, now)
        self.assertEqual(row['unit'], 2250)
        self.assertEqual(set(row['tags']), {'new','edit','drop','check'})
        with tempfile.TemporaryDirectory() as tmp:
            market.generate(config, Path(tmp))
            report = (Path(tmp)/'index.html').read_text(encoding='utf-8')
            self.assertNotIn('Старая версия', report)
            self.assertEqual(report, (Path(tmp)/f'{now:%Y-%m-%d}.html').read_text(encoding='utf-8'))
        self.writer.save(record('51', check_status=parsing.STATUS_REMOVED))
        self.assertFalse(self.writer.known_ids()['51'])
        self.writer.save(record('51', price=1))
        self.writer.commit()
        self.assertTrue(self.writer.known_ids()['51'])
        self.assertEqual(self.scalar("SELECT array_agg(kind ORDER BY id_change) FROM listing_change"),
                         ['new','edit','removed','returned'])
        self.writer.cur.execute((PROJECT_ROOT/'sql/add_price_review.sql').read_text(encoding='utf-8'))
        self.writer.commit()
        row, = market.snapshot(config, now)
        self.assertIsNone(row['unit'])
        self.assertIn('условная цена', row['flags'])

    def test_repost_survives_repeat_dedup_without_merging_records(self):
        from rema_parser.deduplication import deduplicate
        from tests.test_deduplication import DESCRIPTION
        config = {'dsn': os.environ['REMA_TEST_DSN'], 'options': f'-c search_path={self.schema_name}'}
        now = datetime.now(timezone.utc)
        self.writer.save(record('101', description=DESCRIPTION, floor=1, checked_at=now-timedelta(days=5)))
        self.writer.save(record('101', check_status=parsing.STATUS_REMOVED, checked_at=now-timedelta(days=1)))
        self.writer.save(record('102', description=DESCRIPTION, floor=1, checked_at=now))
        self.writer.commit()
        deduplicate(config, dry_run=True)
        self.assertEqual(self.scalar('SELECT count(*) FROM listing_repost'), 0)
        deduplicate(config)
        deduplicate(config)
        self.assertEqual(self.scalar('SELECT count(*) FROM listing_repost'), 1)
        self.assertEqual(self.scalar('SELECT count(*) FROM market_supply'), 2)
        self.assertEqual(self.scalar('SELECT count(*) FROM price_history'), 2)
        self.writer.save(record('101', description=DESCRIPTION, floor=1))
        self.writer.commit()
        deduplicate(config)
        self.assertEqual(self.scalar('SELECT count(*) FROM listing_repost'), 0)

    def _review_config(self):
        return {'dsn': os.environ['REMA_TEST_DSN'], 'options': f'-c search_path={self.schema_name}'}

    @staticmethod
    def _review_item(row, **values):
        return dict({key: row[key] for key in ('id', 'site', 'ext', 'revision', 'decision')},
                    values=values)

    def _import_reviews(self, *items):
        from rema_parser import market_review
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'decisions.json'
            path.write_text(json.dumps({'format': 'rema-reviews-v1', 'items': items}), encoding='utf-8')
            return market_review.apply(self._review_config(), filename=path)

    def test_market_review_override_and_undo_preserve_source_and_decision_log(self):
        from rema_parser import market, market_review
        config = self._review_config()
        self.writer.save(record('102', price=150000))
        self.writer.commit()
        now = market.now_dt().astimezone(market.TOMSK_TIMEZONE)
        raw, = market.snapshot(config, now)
        review = self._review_item(raw, price=180000, basis='total', area=90)
        first, = self._import_reviews(review)
        corrected, = market.snapshot(config, now)
        self.assertEqual(corrected['revision'], raw['revision'])
        self.assertEqual(corrected['decision'], first)
        self.assertIn('approved', corrected['tags'])
        self.assertEqual((corrected['price'], corrected['area'], corrected['unit']), (180000, 90, 2000))
        self.assertEqual(corrected['original']['area'], 100)
        self.assertEqual(corrected['prices'][0][1], 150000)
        with self.assertRaisesRegex(ValueError, 'Решение'):
            self._import_reviews(review)
        undone, = market_review.apply(config, undo=first)
        restored, = market.snapshot(config, now)
        self.assertFalse(restored.get('approved'))
        self.assertEqual((restored['price'], restored['area'], restored['unit']), (150000, 100, 1500))
        self.assertEqual([(entry[0], entry[3]) for entry in restored['decisions']],
                         [(undone, first), (first, None)])
        with self.assertRaisesRegex(ValueError, 'Решение'):
            market_review.apply(config, undo=first)
        repeated, = market_review.apply(config, undo=undone)
        approved, = market.snapshot(config, now)
        self.assertEqual((approved['decision'], approved['unit']), (repeated, 2000))
        self.assertEqual(self.scalar('SELECT count(*) FROM listing_decision'), 3)
        self.assertEqual(self.scalar('SELECT price_amount FROM price_history'), 150000)

    def test_market_review_changed_source_rejects_entire_batch_and_invalidates_old_decision(self):
        from rema_parser import market
        config = self._review_config()
        self.writer.save(record('101', price=150000))
        self.writer.save(record('102', price=200000))
        self.writer.commit()
        now = market.now_dt().astimezone(market.TOMSK_TIMEZONE)
        a, b = sorted(market.snapshot(config, now), key=lambda r: r['id'])
        first = self._review_item(a, area=120)
        self.writer.save(record('102', price=250000))
        self.writer.commit()
        with self.assertRaisesRegex(ValueError, 'Исходные данные'):
            self._import_reviews(first, self._review_item(b, area=130))
        self.assertEqual(self.scalar('SELECT count(*) FROM listing_decision'), 0)
        decision, = self._import_reviews(first)
        self.writer.save(record('101', price=160000))
        self.writer.commit()
        current = next(r for r in market.snapshot(config, now) if r['id'] == a['id'])
        self.assertNotEqual(current['revision'], a['revision'])
        self.assertEqual(current['decision'], decision)
        self.assertFalse(current.get('approved'))
        self.assertEqual((current['area'], current['price']), (100, 160000))

    def test_market_priority_stale_and_suspicious_ignore_old_snapshot_and_inactive_offers(self):
        from rema_parser import market, market_review
        config = self._review_config()
        now = market.now_dt().astimezone(market.TOMSK_TIMEZONE)
        for ext, age in [('101', 9), ('102', 12), ('103', 2), ('104', 1)]:
            self.writer.save(record(ext, checked_at=now - timedelta(days=age)))
        self.writer.commit()
        rows = {r['ext']: r for r in market.snapshot(config, now)}
        rows['103']['price_issue'] = 'Расхождение суммы и ставки'
        market_review.update_queue(config, list(rows.values()))
        self.assertEqual(list(self.writer.priority_ids().items()),
                         [('103', True), ('102', False), ('101', False)])
        self.writer.save(record('103', checked_at=now))
        self.writer.save(record('104', checked_at=now))
        self.writer.save(record('102', checked_at=now, check_status=parsing.STATUS_REMOVED))
        self.writer.commit()
        rows['103'].pop('price_issue')
        rows['104']['price_issue'] = 'Устаревшая причина'
        market_review.update_queue(config, list(rows.values()))
        self.assertEqual(self.writer.priority_ids(), {'103': True, '101': False})
        market_review.update_queue(config, market.snapshot(config, now))
        self.assertEqual(self.writer.priority_ids(), {'101': False})
        self.assertEqual(self.scalar('SELECT count(*) FROM listing_priority'), 0)

    def test_missing_price_does_not_repeat_old_quote_on_map(self):
        from rema_parser import market
        config = {'dsn': os.environ['REMA_TEST_DSN'], 'options': f'-c search_path={self.schema_name}'}
        self.writer.save(record('102',price=150000))
        self.writer.save(record('102',price=None,_price_state='negotiable'))
        self.writer.commit()
        now = market.now_dt().astimezone(market.TOMSK_TIMEZONE)
        row, = market.snapshot(config, now)
        self.assertEqual(row['prices'][0][1],150000)
        self.assertEqual(row['price_state'],'negotiable')
        self.assertIsNone(row['unit'])
        self.writer.save(record('102',price=140000))
        self.writer.commit()
        row, = market.snapshot(config, now)
        self.assertEqual(row['unit'],1400)
        self.assertEqual(len(row['prices']),2)

    def test_pending_job_from_previous_release_uses_current_text(self):
        from rema_parser import description_ai
        config = {'dsn': os.environ['REMA_TEST_DSN'], 'options': f'-c search_path={self.schema_name}'}
        self.writer.save(record('92', description='Мощность 30 кВт.'))
        self.writer.cur.execute("UPDATE description_ai_job SET first_description='Мощность 15 кВт.'")
        self.writer.commit()
        with patch.object(description_ai, 'extract_with_recheck', return_value=({},None)) as ai:
            self.assertEqual(description_ai.process_queue(config), 0)
            self.assertEqual(ai.call_count, 1)
            self.assertEqual(ai.call_args.args[3], 'Мощность 30 кВт.')

    def test_changed_description_ignores_stale_answer_and_marks_conflict(self):
        from rema_parser import description_ai
        config = {'dsn': os.environ['REMA_TEST_DSN'], 'options': f'-c search_path={self.schema_name}'}
        self.writer.save(record('52', description='Выделено 15 кВт.', floor=1))
        self.writer.commit()
        def answer(session, url, model, text, *args, **kwargs):
            if text == 'Выделено 15 кВт.':
                self.writer.save(record('52', description='Этаж 2. Мощность 30 кВт.', floor=1))
                self.writer.commit()
                return {'power_kw':15}, None
            return {'power_kw':30, 'floor':2}, None
        with patch.object(description_ai, 'extract_with_recheck', side_effect=answer) as ai:
            self.assertEqual(description_ai.process_queue(config), 0)
            self.assertEqual(ai.call_count, 2)
            self.assertEqual(self.scalar('SELECT floor_number FROM market_supply'), 1)
            self.assertEqual(self.scalar('SELECT power_kwt FROM spec_building'), 30)
            self.assertEqual(self.scalar("SELECT changes FROM listing_change WHERE kind='conflict'"), {'floor':[1,2]})
            self.assertEqual(self.scalar("SELECT count(*) FROM listing_change WHERE kind='qwen'"), 1)
            self.writer.save(record('52', description='Этаж 2.  Мощность 30 кВт.', floor=1))
            self.writer.commit()
            self.assertEqual(description_ai.process_queue(config), 0)
            self.assertEqual(ai.call_count, 2)
            self.writer.save(record('52', description='Мощность 40 кВт.', floor=1))
            self.assertIsNone(self.scalar('SELECT completed_at FROM description_ai_job'))
            self.assertEqual(self.scalar('SELECT applied_values FROM description_ai_job'), {})

    def test_previous_observation_for_anomalies_keeps_actual_history(self):
        from rema_parser.collection_quality import anomalies
        before = record('51')
        self.writer.save(before)
        self.assertEqual(self.writer.active_listing_urls('sale'), {'51': before['url']})
        self.assertIsNone(self.writer.previous_values)
        changed = record('51', price=3500000, area_raw='150')
        self.writer.save(changed)
        flags = anomalies(changed, self.writer.previous_values)
        self.assertEqual(flags['цена'], [1000000, 3500000])
        self.assertEqual(flags['площадь, м²'], [100, 150])
        self.assertEqual(self.scalar('SELECT count(*) FROM price_history'), 2)
        self.writer.save(before)
        self.assertIsNone(self.writer.previous_values)
        self.assertEqual(self.writer.skip_reasons['более свежая запись в БД'], 1)

    def test_land_queue_backfills_spec_land_once_and_keeps_previous_facts(self):
        from rema_parser import description_ai

        self.writer.save(record('commercial'))
        self.writer.save(record('plot', object_view='Земля', object_type_raw='ИЖС',
                                description='Участок огорожен.'))
        self.assertEqual(self.writer.active_external_ids('sale'), {'commercial'})
        self.assertEqual(self.writer.active_external_ids('sale', object_view='Земля'), {'plot'})
        self.assertTrue(description_ai.LAND_FIELDS.keys() <= set(self.scalar('SELECT fields FROM description_ai_job')))
        self.writer.cur.execute("UPDATE description_ai_job SET fields=ARRAY['has_nds'], "
                                "completed_at=clock_timestamp(), first_description=NULL, "
                                """applied_values='{"has_nds": false}'::jsonb""")
        self.writer.commit()
        config = {'dsn': os.environ['REMA_TEST_DSN'], 'options': f'-c search_path={self.schema_name}'}
        with patch.object(description_ai, 'extract_with_recheck',
                          return_value=({'land_fenced': True}, None)) as extract:
            self.assertEqual(description_ai.process_queue(config), 0)
            self.assertEqual(description_ai.process_queue(config), 0)
        extract.assert_called_once()
        self.assertEqual(extract.call_args.args[3], 'Участок огорожен.')
        self.assertEqual(set(extract.call_args.args[4]), description_ai.LAND_FIELDS.keys())
        self.assertTrue(self.scalar('SELECT is_fenced FROM spec_land'))
        self.assertEqual(self.scalar('SELECT applied_values FROM description_ai_job'),
                         {'has_nds': False, 'land_fenced': True})

    def test_description_enrichment_runs_once_and_prefers_site_values(self):
        from requests import ConnectionError
        from rema_parser import description_ai

        original = ('Помещение на 1 этаже.\nБез отдельного входа.\nВыделено 15 кВт.\n'
                    'Двухэтажное здание.\nМАП — 65 000 ₽.')
        self.writer.save(record('new', description=original))
        self.writer.save(record('new', description=original, floor=0))
        self.writer.save(record('no-description'))
        self.writer.save(record('no-description', description=''))
        self.writer.commit()
        self.assertEqual(self.scalar('SELECT count(*) FROM description_ai_job'), 1)

        config = {'dsn': os.environ['REMA_TEST_DSN'], 'options': f'-c search_path={self.schema_name}'}
        with patch.object(description_ai.requests.Session, 'post', side_effect=ConnectionError):
            self.assertEqual(description_ai.process_queue(config), 5)
        self.assertIsNone(self.scalar('SELECT completed_at FROM description_ai_job'))
        self.writer.cur.execute('UPDATE description_ai_job SET retry_after=CURRENT_TIMESTAMP')
        self.writer.commit()

        response = MagicMock()
        response.json.return_value = {'message': {'content': json.dumps({
            'floor': {'v': 1, 's': 1},
            'ceiling_height_m': {'v': 3, 's': 6},
            'has_separate_entrance': {'v': False, 's': 2},
            'power_kw': {'v': 15, 's': 3},
            'floors_total': {'v': 2, 's': 4},
        })}}
        second_response = MagicMock()
        second_response.json.return_value = {'message': {'content': '{"monthly_income":{"v":65000,"s":5}}'}}
        with patch.object(description_ai.requests.Session, 'post', side_effect=[response, second_response]) as post:
            self.assertEqual(description_ai.process_queue(config), 0)
            self.assertEqual(post.call_args.kwargs['json']['messages'][-1]['content'],
                             '\n'.join(f'[{i}] {line}' for i, line in enumerate(original.splitlines(), 1)))
            self.assertEqual(self.scalar('SELECT applied_values FROM description_ai_job'),
                             {'has_separate_entrance': False, 'power_kw': 15,
                              'floors_total': 2, 'monthly_income': 65000})
            self.assertEqual(self.scalar("SELECT floor_number FROM market_supply WHERE external_obj_id='new'"), 0)
            self.writer.save(record('new', description=original, power_kw=20))
            self.writer.commit()
            self.assertEqual(description_ai.process_queue(config), 0)
            self.assertEqual(post.call_count, 2)

        self.writer.cur.execute(
            "SELECT p.has_separate_entrance, p.ceiling_height, b.power_kwt, b.total_floors, d.monthly_income "
            "FROM market_supply AS s JOIN object_profile AS p USING (id_profile) "
            "JOIN spec_building AS b USING (id_profile) JOIN spec_market_deal AS d USING (id_supply) "
            "WHERE s.external_obj_id='new'")
        self.assertEqual(self.writer.cur.fetchone(), (False, None, 20, 2, 65000))

    def test_older_archive_preserves_current_offer_and_history(self):
        current = record()
        self.writer.save(current)
        self.writer.save(record(price=200, archive_snapshot=True,
                                checked_at=current["checked_at"] - timedelta(days=1)))
        self.assertEqual(self.writer.stats["skipped"], 1)
        self.assertEqual(self.scalar("SELECT price_amount FROM price_history"), current["price"])
        self.assertEqual(self.scalar("SELECT count(*) FROM price_history"), 1)

    def test_late_checks_cannot_undo_newer_observations(self):
        current = record()
        checked = current['checked_at']
        self.writer.save(current)
        for status in (parsing.STATUS_REMOVED, parsing.STATUS_FAILED, parsing.STATUS_FOUND):
            self.writer.save(record(check_status=status, price=1, checked_at=checked - timedelta(minutes=1)))
        self.writer.save(record(archive_snapshot=True, price=2, checked_at=checked))
        self.writer.cur.execute('SELECT is_active, verification_status, date_last FROM market_supply')
        self.assertEqual(self.writer.cur.fetchone(), (True, 'found', checked))
        self.writer.save(record(check_status=parsing.STATUS_REMOVED, checked_at=checked + timedelta(minutes=2)))
        self.writer.save(record(checked_at=checked + timedelta(minutes=1), price=3))
        self.writer.save(record(check_status=parsing.STATUS_REMOVED, checked_at=checked + timedelta(minutes=4)))
        self.writer.save(record(checked_at=checked + timedelta(minutes=3), price=4))
        self.assertEqual(self.scalar('SELECT delisted_at FROM market_supply'), checked + timedelta(minutes=2))
        self.assertEqual(self.scalar('SELECT date_last FROM market_supply'), checked + timedelta(minutes=4))
        self.assertFalse(self.scalar('SELECT is_active FROM market_supply'))
        self.assertEqual(self.scalar('SELECT count(*) FROM price_history'), 1)
        self.assertEqual(self.writer.stats['skipped'], 6)
        self.assertEqual(self.writer.stats['errors'], 0)

    def test_late_unpriced_card_cannot_replace_the_latest_screenshot(self):
        from rema_parser import cli, media

        current = record('123')
        self.writer.save(current)
        self.writer.commit()
        stale = record('123', price=None, checked_at=current['checked_at'] - timedelta(hours=1),
                       _screenshot_page=MagicMock())
        fresh = record('123', price=None, checked_at=current['checked_at'] + timedelta(hours=1),
                       _screenshot_page=MagicMock())
        config = dict(user='test', host='local', port=0, database='test')
        with tempfile.TemporaryDirectory() as folder, patch(
                'sys.argv', ['parser', '--log', str(Path(folder) / 'collect.log')]), patch.object(
                cli, 'DbWriter', return_value=self.writer), patch.object(
                self.writer, 'close', side_effect=self.writer.commit), patch.object(
                media, 'capture_browser_media') as capture:
            self.assertEqual(cli._collect('ru09', cli.parse_args(), config, [], candidates=[stale, fresh]), 0)
        capture.assert_called_once()
        self.assertIs(capture.call_args.args[3], fresh)

    def test_checks_without_a_time_zone_use_tomsk_time(self):
        self.writer.cur.execute("SET LOCAL TIME ZONE 'UTC'")
        self.writer.save(record(checked_at=datetime(2026, 12, 12, 8, 30)))
        self.writer.save(record(checked_at=datetime(2026, 12, 12, 1, 0, tzinfo=timezone.utc), price=1))
        self.assertEqual(self.scalar('SELECT date_last FROM market_supply'),
                         datetime(2026, 12, 12, 1, 30, tzinfo=timezone.utc))
        self.assertEqual(self.writer.stats['skipped'], 1)
        self.assertEqual(self.writer.stats['errors'], 0)

    def test_overlapping_writers_add_one_offer_and_price(self):
        from concurrent.futures import ThreadPoolExecutor

        config = {'dsn': os.environ['REMA_TEST_DSN'], 'options': f'-c search_path={self.schema_name}'}
        def collect_again():
            other = DbWriter(config)
            try:
                other.save(record())
            finally:
                other.close()
            return other.stats

        self.writer.save(record())
        with ThreadPoolExecutor(max_workers=1) as executor:
            follower = executor.submit(collect_again)
            self.writer.commit()
            self.assertEqual(follower.result(timeout=15)['updated'], 1)
        self.assertEqual(self.scalar("SELECT count(*) FROM price_history"), 1)
        self.assertEqual(self.scalar("SELECT count(*) FROM market_supply"), 1)

    def test_queue_reads_final_commit_after_empty_poll(self):
        from rema_parser import description_ai
        from threading import Event

        done = Event()
        def finish_collection(_timeout):
            self.writer.save(record(description="Офис."))
            self.writer.commit()
            done.set()

        config = {'dsn': os.environ['REMA_TEST_DSN'], 'options': f'-c search_path={self.schema_name}'}
        with patch.object(done, 'wait', side_effect=finish_collection) as idle, patch.object(
                description_ai, 'extract_with_recheck', return_value=({}, None)) as infer:
            self.assertEqual(description_ai.process_queue(config, collection_done=done), 0)
        idle.assert_called_once()
        infer.assert_called_once()
        self.assertEqual(self.scalar("SELECT count(*) FROM description_ai_job WHERE completed_at IS NOT NULL"), 1)

    def test_insert_repeat_price_change_and_geography(self):
        self.assertEqual(self.scalar('SELECT count(*) FROM market_supply'), 0)
        r = record(street='ул. Новая', house_number='3',
                   district_or_okrug='Томский муниципальный район', settlement='д. Кандинка')
        first_price = self.writer.save(r, track_price=True)
        self.assertIsNotNone(first_price)
        self.assertEqual(self.writer.save(r, track_price=True), first_price)
        self.assertEqual(self.writer.stats['errors'], 0)
        self.assertEqual(self.scalar('SELECT count(*) FROM market_supply'), 1)
        self.assertEqual(self.scalar('SELECT count(*) FROM price_history'), 1)
        self.assertEqual(self.scalar('SELECT count(*) FROM address'), 1)
        self.assertEqual(self.scalar('SELECT count(*) FROM settlement'), 4)
        self.assertEqual(self.scalar('SELECT d.name FROM address JOIN settlement USING(id_settlement) '
                                     'JOIN district_or_okrug d USING(id_district_or_okrug)'), 'Томский район')
        self.assertEqual(self.scalar('SELECT count(*) FROM source_platform'), 3)
        self.assertEqual(self.scalar('SELECT count(*) FROM deal_types'), 5)
        r['price'] += 100
        changed_price = self.writer.save(r, track_price=True)
        self.assertGreater(changed_price, first_price)
        r['price'] -= 100
        reverted_price = self.writer.save(r, track_price=True)
        self.assertGreater(reverted_price, changed_price)
        self.assertEqual(self.scalar('SELECT count(*) FROM price_history'), 3)

    def test_repeat_only_writes_changed_tables_and_advances_last_check(self):
        def versions():
            return {table: self.scalar(f"SELECT ctid FROM {table}") for table in (
                "object_profile", "spec_building", "spec_market_deal", "listing_address_review", "price_history")}

        first = record(latitude=56.5123497, longitude=84.9358, area_raw="127,29",
                       ceiling_height_m=3.14, has_nds=False, building_year=2009)
        self.writer.save(first)
        before = versions()
        later = first["checked_at"] + timedelta(hours=1)
        self.writer.save(dict(first, checked_at=later))
        self.assertEqual(self.scalar("SELECT date_last FROM market_supply"), later)
        self.assertEqual(versions(), before)
        self.writer.save(dict(first, checked_at=later, building_year=None, has_nds=True))
        after = versions()
        self.assertEqual({k for k in before if before[k] != after[k]}, {"spec_building", "spec_market_deal"})
        self.assertIsNone(self.scalar("SELECT building_year FROM spec_building"))
        self.assertIs(self.scalar("SELECT has_nds FROM spec_market_deal"), True)
        self.assertEqual(self.writer.stats["errors"], 0)

    def test_rounded_pin_does_not_replace_complete_address_with_partial_one(self):
        first = record(latitude=56.5123495, longitude=84.9358123)
        self.writer.save(first)
        self.writer.save(dict(first, street=None, house_number=None))
        self.assertEqual(self.scalar("SELECT street FROM object_profile JOIN address USING(id_address)"), "Тимакова")
        self.assertEqual(self.scalar("SELECT latitude::text FROM object_profile"), "56.512350")
        self.assertEqual(self.scalar("SELECT count(*) FROM address"), 1)
        self.assertEqual(self.writer.stats["errors"], 0)

    def test_repeat_repairs_missing_specs_and_updates_first_legacy_row(self):
        first = record(building_year=2000, has_nds=True)
        self.writer.save(first)
        self.writer.cur.execute("""
            ALTER TABLE spec_building DROP CONSTRAINT spec_building_profile_unique;
            INSERT INTO spec_building (id_profile, building_year) SELECT id_profile, 1991 FROM object_profile;
            DELETE FROM spec_market_deal
        """)
        self.writer.save(dict(first, building_year=2010))
        self.assertEqual(self.scalar("SELECT array_agg(building_year ORDER BY id_building) FROM spec_building"),
                         [2010, 1991])
        self.assertEqual(self.scalar("SELECT count(*) FROM spec_market_deal WHERE has_nds"), 1)
        self.assertEqual(self.writer.stats["errors"], 0)

    def test_distinct_map_pins_for_incomplete_addresses(self):
        common = dict(street=None, house_number=None, microdistrict_or_zone='СНТ Виленский',
                      latitude=56.770282, longitude=84.905643)
        self.writer.save(record('plot-a', **common))
        self.writer.save(record('plot-b', **dict(common, latitude=56.770034)))
        self.writer.commit()
        self.writer.save(record('plot-a', **common))
        self.assertEqual(self.scalar('SELECT count(DISTINCT id_address) FROM object_profile'), 2)
        self.assertEqual(self.scalar('SELECT count(*) FROM address'), 2)
        self.assertEqual(self.writer.stats['errors'], 0)

    def test_missing_pin_does_not_borrow_coordinates_from_another_plot(self):
        zone = dict(street=None, house_number=None, microdistrict_or_zone='СНТ Сосна')
        self.writer.save(record('plot-a', **zone, latitude=56.4, longitude=84.8))
        self.writer.save(record('plot-b', **zone))
        self.writer.save(record('plot-a', **zone))
        self.writer.cur.execute(
            'SELECT p.latitude::float8, p.longitude::float8, a.latitude::float8, a.longitude::float8 '
            'FROM object_profile p JOIN address a USING(id_address) ORDER BY id_profile')
        self.assertEqual(self.writer.cur.fetchall(), [(56.4, 84.8, 56.4, 84.8), (None, None, None, None)])
        self.assertEqual(self.writer.stats['errors'], 0)

    def test_pin_stays_with_its_address_and_cannot_be_partially_replaced(self):
        self.writer.save(record(latitude=56.5, longitude=84.9))
        self.writer.save(dict(record(), latitude=55, longitude=None))
        self.writer.save(record(street=None, house_number=None))
        query = ('SELECT street, house_number, p.latitude::float8, p.longitude::float8 '
                 'FROM object_profile p JOIN address a USING(id_address)')
        self.writer.cur.execute(query)
        self.assertEqual(self.writer.cur.fetchone(), ('Тимакова', '31/1', 56.5, 84.9))
        self.writer.save(record(street=None, house_number=None, latitude=56.5, longitude=84.9))
        self.writer.cur.execute(query)
        self.assertEqual(self.writer.cur.fetchone(), ('Тимакова', '31/1', 56.5, 84.9))
        self.writer.save(record(street='Мира', house_number='3'))
        self.writer.cur.execute(query)
        self.assertEqual(self.writer.cur.fetchone(), ('Мира', '3', None, None))
        self.assertEqual(self.writer.stats['errors'], 0)

    def test_repeated_collection_keeps_address_until_a_new_one_is_available(self):
        self.writer.save(record())
        old_id = self.scalar('SELECT id_address FROM object_profile')
        self.writer.save(record(street=None, house_number=None, district_raw=None,
                                district_or_okrug=None, settlement=None))
        self.assertEqual(self.scalar('SELECT id_address FROM object_profile'), old_id)
        self.writer.save(record(street='Макарова', house_number='11', district_raw='Иркутск',
                                district_or_okrug='Иркутск'))
        self.assertEqual(self.scalar("SELECT d.name FROM object_profile JOIN address USING(id_address) "
                                     "JOIN settlement USING(id_settlement) JOIN district_or_okrug d "
                                     "USING(id_district_or_okrug)"), 'Октябрьский район')
        self.assertEqual(self.writer.stats['errors'], 0)

    def test_cian_independent_rate_keeps_unknown_period_in_db_and_export(self):
        from rema_parser import cian_public, cian
        from tests.test_cian import offer, card, fact

        item = offer(fullUrl="https://tomsk.cian.ru/rent/commercial/123/", pricePerUnitAreaPerYearRur=7200)
        public = cian_public.detail(card(item, facts=fact("Цена за метр", "6000 ₽")), "rent")
        agent = cian._record({"offer": item, "sidebar": [{"title": "Цена за метр", "value": "6000 ₽"}]}, "rent")
        self.writer.close()
        self.writer = DbWriter({'dsn': os.environ['REMA_TEST_DSN'],
                                'options': f'-c search_path={self.schema_name}'}, source_name="Циан")
        for row in (public, agent):
            self.assertEqual(row["source_price_per_m2"], 6000)
            self.assertIsNone(db_export_row(row)["price_history.source_price_per_m2_rent_period"])
            self.writer.save(row)
            self.writer.cur.execute("SELECT rent_period, source_price_per_m2, source_price_per_m2_rent_period "
                                    "FROM price_history")
            self.assertEqual(self.writer.cur.fetchall(), [("month", 6000, None)])
        self.assertEqual(self.writer.stats["errors"], 0)

    def test_rent_persistence_price_basis_period_and_scope(self):
        sale = record('sale-1')
        rent = record('rent-1', operation_kind='rent', price=1200, price_basis='per_sqm',
                      rent_period='year', description='Субаренда')
        self.writer.save(sale)
        self.writer.save(rent)
        self.writer.save(rent)
        self.assertEqual(self.writer.stats['errors'], 0)
        self.assertEqual(self.writer.active_external_ids('sale'), {'sale-1'})
        self.assertEqual(self.writer.active_external_ids('rent'), {'rent-1'})
        self.writer.cur.execute("SELECT ph.price_amount, ph.price_basis, ph.rent_period FROM price_history ph JOIN market_supply ms USING(id_supply) WHERE external_obj_id='rent-1'")
        self.assertEqual(self.writer.cur.fetchall(), [(1200, 'per_sqm', 'year')])
        rent['rent_period'] = rent['source_price_per_m2_rent_period'] = 'month'
        self.writer.save(rent)
        rent['price_basis'] = 'total'
        rent['source_price_per_m2'] = rent['source_price_per_m2_rent_period'] = None
        self.writer.save(rent)
        self.assertEqual(self.scalar("SELECT count(*) FROM price_history ph JOIN market_supply ms USING(id_supply) WHERE external_obj_id='rent-1'"), 1)
        self.writer.cur.execute("SELECT price_basis, rent_period FROM price_history ph JOIN market_supply ms USING(id_supply) WHERE external_obj_id='rent-1'")
        self.assertEqual(self.writer.cur.fetchall(), [('total', 'month')])
        self.assertEqual(self.scalar('SELECT count(*) FROM deal_types'), 5)

    def test_source_rate_migration_and_changes_with_same_total(self):
        listing = record(operation_kind='rent', price_basis='total', rent_period='month')
        self.writer.save(listing)
        self.writer.cur.execute("ALTER TABLE price_history DROP COLUMN source_price_per_m2, "
                                "DROP COLUMN source_price_per_m2_rent_period")
        self.writer.commit()
        ensure_source_price_columns(self.writer.conn)
        ensure_source_price_columns(self.writer.conn)

        self.writer.save(listing)
        listing.update(source_price_per_m2=999.5, source_price_per_m2_rent_period='year')
        self.writer.save(listing)
        self.writer.save(listing)
        listing.update(source_price_per_m2=None, source_price_per_m2_rent_period=None)
        self.writer.save(listing)
        self.writer.cur.execute(
            "SELECT source_price_per_m2::float8, source_price_per_m2_rent_period "
            "FROM price_history ORDER BY id_history"
        )
        self.assertEqual(self.writer.cur.fetchall(), [(None, None)])
        self.assertEqual(self.writer.stats['prices'], 1)
        self.assertEqual(self.writer.stats['errors'], 0)

    def test_unavailable_page_does_not_delist_or_advance_last_success(self):
        listing = record("123")
        self.writer.save(listing)
        check = parsing.new_record("123", "sale")
        check.update(checked_at=listing["checked_at"] + timedelta(hours=1),
                     check_status=parsing.STATUS_UNAVAILABLE)
        self.writer.save(check)
        self.writer.cur.execute("SELECT is_active, verification_status, delisted_at, date_last FROM market_supply")
        self.assertEqual(self.writer.cur.fetchone(), (True, "page_unavailable", None, listing["checked_at"]))
        self.assertEqual(self.writer.stats["deactivated"], 0)
        self.assertEqual(self.scalar("SELECT price_amount FROM price_history"), listing["price"])
        self.assertEqual(self.writer.stats["errors"], 0)

    def test_vat_conflicts_survive_old_and_pending_ai_jobs(self):
        from rema_parser.description_ai import _apply
        listing = record(description="Без НДС", vat_diagnostic={"status": "conflict"})
        self.writer.save(listing)
        supply = self.scalar("SELECT id_supply FROM market_supply")
        self.assertNotIn("has_nds", self.scalar("SELECT fields FROM description_ai_job"))
        self.assertEqual(_apply(self.writer.cur, supply, {"has_nds": True}, ["has_nds"], self.writer.options), {})
        self.writer.cur.execute("""UPDATE description_ai_job SET applied_values='{"has_nds": true}'""")
        self.writer.save(listing)
        self.assertIsNone(self.scalar("SELECT has_nds FROM spec_market_deal"))
        self.writer.save(dict(listing, has_nds=False, vat_diagnostic={"status": "parsed"}))
        self.assertIs(self.scalar("SELECT has_nds FROM spec_market_deal"), False)
        self.assertEqual(self.writer.stats["errors"], 0)

    def test_failed_check_removal_and_reactivation(self):
        r = record()
        self.writer.save(r)
        r['check_status'] = parsing.STATUS_FAILED
        self.writer.save(r)
        self.assertTrue(self.scalar('SELECT is_active FROM market_supply'))
        r['check_status'] = parsing.STATUS_REMOVED
        self.writer.save(r)
        self.assertFalse(self.scalar('SELECT is_active FROM market_supply'))
        self.assertIsNotNone(self.scalar('SELECT delisted_at FROM market_supply'))
        r['check_status'] = parsing.STATUS_FOUND
        self.writer.save(r)
        self.assertTrue(self.scalar('SELECT is_active FROM market_supply'))
        self.assertIsNone(self.scalar('SELECT delisted_at FROM market_supply'))

    def test_failed_record_does_not_poison_lookup_cache(self):
        r = record(district_raw='Томский', address_raw='пос. Новый, Новая 1')
        r['floor_load_t_m2'] = 10000  # intentional NUMERIC(5,2) overflow
        self.writer.save(r, track_price=True)
        self.assertTrue(r['_skip_media'])
        self.assertEqual(self.writer.stats['errors'], 1)
        self.assertEqual(self.writer.stats['inserted'], 0)
        self.assertEqual(self.scalar('SELECT count(*) FROM market_supply'), 0)
        r['floor_load_t_m2'] = 2
        self.writer.save(r, track_price=True)
        self.assertFalse(r['_skip_media'])
        self.assertEqual(self.writer.stats['errors'], 1)
        self.assertEqual(self.scalar('SELECT count(*) FROM market_supply'), 1)

    def test_missing_area_skips_new_but_preserves_existing(self):
        self.writer.save(record(area_raw=None))
        self.assertEqual(self.scalar('SELECT count(*) FROM market_supply'), 0)
        self.writer.save(record())
        self.writer.save(record(area_raw=None))
        self.assertEqual(self.scalar('SELECT total_area FROM object_profile'), 100)
        self.assertEqual(self.writer.stats['errors'], 0)

    def test_partial_update_preserves_publication_date_and_original_area_unit(self):
        self.writer.save(record(object_view='Земля', area_raw='10', area_unit_raw='сот.',
                                date_published='2026-12-01'))
        self.writer.save(record(object_view='Земля', area_raw=None, area_unit_raw=None))
        self.writer.cur.execute(
            'SELECT total_area, source_area_unit, date_publication '
            'FROM market_supply JOIN object_profile USING(id_profile)')
        self.assertEqual(self.writer.cur.fetchone(), (1000, 'sotka', datetime(2026, 11, 30, 17, tzinfo=timezone.utc)))
        self.assertEqual(self.writer.stats['errors'], 0)

    def test_first_description_cannot_revert_a_newer_price_and_publication_date(self):
        from psycopg2.extras import Json
        from rema_parser.description_ai import _apply

        self.writer.save(record(price=None, description='Цена 1000 рублей. Опубликовано 1 декабря.'))
        supply = self.scalar('SELECT id_supply FROM market_supply')
        self.writer.cur.execute("SET LOCAL TIME ZONE 'UTC'")
        values = {'date_published': '2026-12-01', 'price': 1000, 'price_basis': 'total'}
        applied = _apply(self.writer.cur, supply, values, values.keys(), self.writer.options)
        self.assertEqual(applied, values)
        self.writer.cur.execute('UPDATE description_ai_job SET applied_values=%s', (Json(applied),))
        self.assertEqual(self.scalar('SELECT date_publication FROM market_supply'),
                         datetime(2026, 11, 30, 17, tzinfo=timezone.utc))
        self.writer.save(record(price=1500, date_published='2026-12-02'))
        self.writer.save(record(price=None, date_published=None))
        self.assertEqual(self.scalar('SELECT date_publication FROM market_supply'),
                         datetime(2026, 12, 1, 17, tzinfo=timezone.utc))
        self.writer.cur.execute('SELECT price_amount FROM price_history ORDER BY id_history')
        self.assertEqual(self.writer.cur.fetchall(), [(1000,), (1500,)])
        self.assertEqual(self.writer.stats['errors'], 0)

    def test_identical_price_does_not_rewrite_the_history_row(self):
        listing = record(price=123.45, source_price_per_m2=12.34)
        version = self.writer.save(listing, track_price=True)
        before = self.scalar('SELECT ctid FROM price_history')
        self.assertEqual(self.writer.save(listing, track_price=True), version)
        self.assertEqual(self.scalar('SELECT ctid FROM price_history'), before)
        listing.update(source_price_per_m2=11.11)
        self.assertEqual(self.writer.save(listing, track_price=True), version)
        self.assertEqual(self.scalar('SELECT source_price_per_m2::float8 FROM price_history'), 11.11)
        self.assertEqual(self.writer.stats['errors'], 0)

    def test_description_terms_only_fill_gaps_for_the_same_unchanged_price(self):
        rent = dict(operation_kind='rent', description='Цена за метр в год.')
        self.writer.save(record(**rent, price=1000, price_basis='per_sqm', rent_period='year'))
        self.writer.cur.execute("""UPDATE description_ai_job
            SET applied_values='{"price_basis":"per_sqm","rent_period":"year"}'""")
        self.writer.save(record(**rent, price=1000))
        self.writer.save(record(**rent, price=1500))
        self.writer.cur.execute('SELECT price_basis, rent_period FROM price_history ORDER BY id_history')
        self.assertEqual(self.writer.cur.fetchall(), [('per_sqm', 'year'), ('total', None)])
        self.writer.save(record(**rent, price=1500, price_basis='total', rent_period='month'))
        self.writer.save(record(**rent, price=1500))
        self.writer.cur.execute('SELECT price_amount, price_basis, rent_period FROM price_history ORDER BY id_history')
        self.assertEqual(self.writer.cur.fetchall(), [(1000, 'per_sqm', 'year'), (1500, 'total', None)])
        self.assertEqual(self.writer.stats['errors'], 0)

    def test_price_history_handles_null_period_transitions(self):
        r = record('rent-null', operation_kind='rent', rent_period=None)
        versions = []
        for period in (None, None, 'month', 'month', None, None):
            versions.append(self.writer.save(dict(r, rent_period=period, notes=[]), track_price=True))
        self.writer.cur.execute('SELECT rent_period FROM price_history ORDER BY id_history')
        self.assertEqual(self.writer.cur.fetchall(), [(None,)])
        self.assertEqual(self.writer.stats['prices'], 1)
        self.assertIsNotNone(versions[0])
        self.assertTrue(all(version == versions[0] for version in versions))
        self.assertEqual(self.writer.stats['errors'], 0)

    def test_spec_update_keeps_one_row_and_normalizes_renovation(self):
        from psycopg2.errors import UniqueViolation

        r = record('duplicate-spec', floors_total=2, finish_state='Черновая отделка.')
        self.writer.save(r)
        for query in ('INSERT INTO spec_building (id_profile) SELECT id_profile FROM object_profile',
                      'INSERT INTO spec_market_deal (id_supply, id_deal_type) SELECT id_supply, 1 FROM market_supply'):
            self.writer.cur.execute('SAVEPOINT duplicate_spec')
            with self.assertRaises(UniqueViolation):
                self.writer.cur.execute(query)
            self.writer.cur.execute('ROLLBACK TO SAVEPOINT duplicate_spec')
        self.writer.save(dict(r, floors_total=3, finish_state='оборудование', notes=[]))
        self.assertEqual(self.scalar('SELECT total_floors FROM spec_building'), 3)
        self.assertIsNone(self.scalar('SELECT renovation_state FROM spec_market_deal'))
        self.assertEqual(self.scalar('SELECT renovation_state_raw FROM spec_market_deal'), 'оборудование')
        self.writer.save(dict(r, finish_state='Требуется ремонт', notes=[]))
        self.assertEqual(self.scalar('SELECT renovation_state FROM spec_market_deal'), 'требуется ремонт')
        self.assertEqual(self.writer.stats['errors'], 0)


    def test_cian_finish_preserves_raw_normalizes_and_is_excluded_from_ai_queue(self):
        from rema_parser.description_ai import _current_fields, missing_fields

        self.writer.close()
        self.writer = DbWriter({'dsn': os.environ['REMA_TEST_DSN'],
                                'options': f'-c search_path={self.schema_name}'}, source_name='Циан')
        rec = record('raw-finish', source='Циан', finish_state='Офисная отделка',
                     description='Дизайнерский ремонт, отличное состояние.')
        self.writer.save(rec)
        self.assertEqual(self.scalar('SELECT renovation_state FROM spec_market_deal'), 'в хорошем состоянии')
        self.assertEqual(self.scalar('SELECT renovation_state_raw FROM spec_market_deal'), 'Офисная отделка')
        fields = self.scalar('SELECT fields FROM description_ai_job')
        self.assertNotIn('finish_state', fields)
        self.assertNotIn('finish_type', fields)
        id_supply = self.scalar('SELECT id_supply FROM market_supply')
        current = _current_fields(self.writer.cur, id_supply, fields, self.writer.options)
        self.assertEqual(current['source'], 'Циан')
        self.assertNotIn('finish_state', missing_fields({**current, 'finish_state': None}))
        self.writer.cur.execute("UPDATE description_ai_job SET applied_values="
                                "'{\"finish_state\": \"в отличном состоянии\"}'::jsonb")
        self.writer.save(dict(rec, finish_state='Новый вариант отделки', notes=[]))
        self.assertIsNone(self.scalar('SELECT renovation_state FROM spec_market_deal'))
        self.assertEqual(self.scalar('SELECT renovation_state_raw FROM spec_market_deal'), 'Новый вариант отделки')
        self.writer.save(dict(rec, finish_state=None, notes=[]))
        self.assertIsNone(self.scalar('SELECT renovation_state FROM spec_market_deal'))
        self.assertEqual(self.scalar('SELECT renovation_state_raw FROM spec_market_deal'), 'Новый вариант отделки')
        self.assertEqual(self.writer.stats['errors'], 0)

    def test_renovation_migration_preserves_legacy_data_and_allows_raw_text(self):
        from rema_parser.database import ensure_source_renovation

        self.writer.save(record('legacy-finish', finish_state='Требуется ремонт'))
        self.writer.cur.execute("ALTER TABLE spec_market_deal ALTER COLUMN renovation_state TYPE VARCHAR(150), "
                                "ADD CONSTRAINT spec_market_deal_renovation_state_check "
                                "CHECK (renovation_state IN ('требуется ремонт'))")
        self.writer.commit()
        ensure_source_renovation(self.writer.conn)
        ensure_source_renovation(self.writer.conn)
        self.assertEqual(self.scalar('SELECT renovation_state FROM spec_market_deal'), 'требуется ремонт')
        value = 'Исходная формулировка отделки ' * 20
        self.writer.cur.execute('UPDATE spec_market_deal SET renovation_state=%s', (value,))
        self.assertEqual(self.scalar('SELECT renovation_state FROM spec_market_deal'), value)

    def test_raw_renovation_migration_is_lossless_and_idempotent(self):
        from scripts.normalize_renovation import migrate

        self.writer.save(record('raw-migration', finish_state='Без отделки'))
        self.writer.cur.execute('ALTER TABLE spec_market_deal DROP COLUMN renovation_state_raw')
        self.writer.cur.execute("UPDATE spec_market_deal SET renovation_state='Офисная отделка'")
        self.writer.commit()
        self.assertEqual(migrate(self.writer.conn)['changed'], 1)
        self.assertEqual(self.scalar('SELECT renovation_state FROM spec_market_deal'), 'Офисная отделка')
        first = migrate(self.writer.conn, apply=True)
        self.assertEqual(first['changed'], 1)
        self.assertEqual(self.scalar('SELECT renovation_state_raw FROM spec_market_deal'), 'Офисная отделка')
        self.assertEqual(self.scalar('SELECT renovation_state FROM spec_market_deal'), 'в хорошем состоянии')
        self.assertEqual(migrate(self.writer.conn, apply=True)['changed'], 0)
        self.assertEqual(self.scalar('SELECT renovation_state_raw FROM spec_market_deal'), 'Офисная отделка')

    def test_missing_finish_keeps_raw_and_normalized_values(self):
        self.writer.save(record('keep-raw', finish_state='Без отделки'))
        self.writer.save(record('keep-raw', finish_state=None))
        self.assertEqual(self.scalar('SELECT renovation_state_raw FROM spec_market_deal'), 'Без отделки')
        self.assertEqual(self.scalar('SELECT renovation_state FROM spec_market_deal'), 'черновая отделка')

    def test_avito_explicit_fields_are_written_to_database(self):
        from rema_parser import avito
        from test_avito import html, URL
        self.writer.close()
        self.writer = DbWriter({'dsn': os.environ['REMA_TEST_DSN'],
                                'options': f'-c search_path={self.schema_name}'}, source_name='Авито')
        self.writer.save(avito._detail(html(), 'sale', URL))
        self.assertEqual(self.scalar('SELECT renovation_state_raw FROM spec_market_deal'), 'офисная')
        self.assertEqual(self.scalar('SELECT renovation_state FROM spec_market_deal'), 'в хорошем состоянии')
        self.assertEqual(self.scalar('SELECT power_kwt FROM spec_building'), 15)
        self.assertEqual(self.scalar('SELECT total_floors FROM spec_building'), 5)
        self.assertTrue(self.scalar('SELECT has_separate_entrance FROM object_profile'))
        self.assertEqual(self.scalar('SELECT floor_number FROM market_supply'), 1)
        self.assertEqual(self.writer.stats['errors'], 0)

    def test_avito_expiration_deactivates_without_destroying_listing_or_history(self):
        from rema_parser import avito
        from test_avito import html, URL
        self.writer.close()
        self.writer = DbWriter({'dsn': os.environ['REMA_TEST_DSN'],
                                'options': f'-c search_path={self.schema_name}'}, source_name='Авито')
        row=avito._detail(html(), 'sale', URL)
        row.update(price=100000,price_basis='total')
        self.writer.save(row)
        self.assertEqual(self.scalar('SELECT count(*) FROM price_history'),1)
        expired=avito._detail('<p>Объявление истекло.</p>','sale',URL)
        self.writer.save(expired)
        self.assertFalse(self.scalar('SELECT is_active FROM market_supply'))
        self.assertEqual(self.scalar('SELECT verification_status FROM market_supply'),'removed_confirmed')
        first_date=self.scalar('SELECT delisted_at FROM market_supply')
        self.assertIsNotNone(first_date)
        self.writer.save(expired)
        self.assertEqual(self.scalar('SELECT delisted_at FROM market_supply'),first_date)
        self.assertEqual(self.scalar('SELECT count(*) FROM price_history'),1)
        self.assertEqual(self.scalar('SELECT count(*) FROM market_supply'),1)
        self.assertEqual(self.writer.stats['errors'],0)


if __name__ == '__main__':
    unittest.main()
