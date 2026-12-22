"""Все проверки отправки выполняются с заглушкой, без сети и реальных настроек."""
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from rema_parser import market_alerts as alerts


RULE = dict(name="Склад", op="rent", type="Склад", town="Томск", max_budget=150000,
            min_area=100, signals=["heating", "gates"])


def offer(key=1, **values):
    return dict(dict(site="Авито", ext=str(key), type="Склад", town="г.Томск", op="rent",
                     active=True, url=f"https://www.avito.ru/tomsk/sklad_{key}?token=private",
                     category="Коммерческая", area=100, price=1800000, basis="total", period="year",
                     unit=1500, lat=56.5, lon=84.9, floor=0, power=30, income={"yield_pct":10},
                     insights={"signals":{"heating":True, "gates":True}}), **values)


class AlertTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.directory = Path(tmp.name)
        self.rules = self.directory/"filters.json"
        self.rules.write_text(json.dumps([RULE]), encoding="utf-8")
        env = patch.dict(os.environ, REMA_TELEGRAM_ENABLED="1", REMA_TELEGRAM_CHAT_ID="709374891",
                         REMA_TELEGRAM_TOKEN="1000:"+"testkey"*4, REMA_TELEGRAM_RULES=str(self.rules))
        env.start()
        self.addCleanup(env.stop)
        transport = patch.object(alerts, "HTTPSConnection")
        self.request = transport.start()
        self.addCleanup(transport.stop)
        self.response = self.request.return_value.getresponse.return_value
        self.response.status = 200
        self.response.read.return_value = b'{"ok":true}'

    def notify(self, *rows, at=0):
        with patch.object(alerts.time, "time", return_value=10**9+at):
            return alerts.notify(rows, self.directory)

    def test_exact_filters_and_measurements(self):
        rule = dict(RULE, min_power=30, max_floor=0, min_yield=10, lat=56.5, lon=84.9, radius_km=1)
        self.assertTrue(alerts.matches(rule, offer()))
        self.assertTrue(alerts.matches(rule, offer(period="month", basis="per_sqm", price=1500)))
        self.assertFalse(alerts.matches(rule, offer(period="month", basis="per_sqm", area=101)))
        for mismatch in (dict(period=None), dict(active=False), dict(floor=None), dict(floor=1),
                         dict(lat=56.7), dict(lon=None), dict(geo_issue=True), dict(price_issue=True),
                         dict(power=29), dict(income=None), dict(town="Северск"), dict(price=1800001),
                         dict(insights={"signals":{"heating":False, "gates":True}}),
                         dict(stale=True), dict(verification="fetch_failed"), dict(price_state="absent")):
            self.assertFalse(alerts.matches(rule, offer(**mismatch)), mismatch)

    def test_off_default_invalid_rules_and_empty_seeding(self):
        os.environ.pop("REMA_TELEGRAM_ENABLED")
        self.assertEqual(self.notify(offer()), "off")
        self.assertFalse((self.directory/"telegram-state.json").exists())
        os.environ["REMA_TELEGRAM_ENABLED"] = "1"
        self.assertEqual(self.notify(), "empty")
        for rule in (dict(name="Все"), dict(RULE, min_area=float("nan")), dict(RULE, max_area=1),
                     dict(RULE, radius_km=1), dict(RULE, signals=[]), dict(RULE, budjet=4)):
            self.rules.write_text(json.dumps([rule]), encoding="utf-8")
            self.assertEqual(self.notify(offer()), "invalid")
        self.request.assert_not_called()

    def test_baseline_deduplication_and_cooldown(self):
        self.assertEqual(self.notify(offer(1, grp=900)), "baseline")
        self.assertEqual(self.notify(offer(1), offer(2, grp=900), offer(3, repost="1")), "quiet")
        self.request.assert_not_called()
        self.assertEqual(self.notify(offer(4, grp=8), offer(5, grp=8), offer(1)), "sent")
        self.assertEqual(self.notify(offer(6), at=30), "cooldown")
        self.assertEqual(self.notify(offer(4), offer(5), at=1900), "quiet")
        self.request.assert_called_once_with("api.telegram.org", timeout=8)
        call = self.request.return_value.request.call_args.args
        self.assertEqual(call[0], "POST")
        payload = json.loads(call[2])
        self.assertTrue(payload["link_preview_options"]["is_disabled"])
        self.assertIn("150 000 ₽/мес.", payload["text"])
        self.assertIn("sklad_4", payload["text"])
        self.assertNotIn("sklad_5", payload["text"])
        self.assertNotIn("private", payload["text"])
        for path in self.directory.glob("telegram*"):
            snapshot = path.read_text(encoding="utf-8")
            for key in ("testkey", "709374891", "Склад", "sklad_"):
                self.assertNotIn(key, snapshot)
        self.rules.write_text(json.dumps([dict(RULE, type="Офис")]), encoding="utf-8")
        self.assertEqual(self.notify(offer(111, type="Офис"), at=2000), "baseline")

    def test_strict_chat_id_token_and_public_links(self):
        for key, bad in (("CHAT_ID", "-123"), ("CHAT_ID", "１２３"), ("CHAT_ID", "0123"),
                         ("TOKEN", "123:no"), ("TOKEN", "123:"+"x"*25+"/bad")):
            with patch.dict(os.environ, {"REMA_TELEGRAM_"+key:bad}):
                self.assertEqual(self.notify(offer()), "invalid")
        self.request.assert_not_called()
        link = "https://tomsk.cian.ru/sale/commercial/123/"
        self.assertEqual(alerts._url(offer(123, site="Циан", url=link+"?a=1")), link)
        for unsafe in ("https://badcian.ru/123/", "https://a..cian.ru/123/", "https://cian.ru/х/123/"):
            self.assertEqual(alerts._url(offer(123, site="Циан", url=unsafe)), "")

    def test_refreshed_old_listing_is_not_new_but_price_drop_can_match(self):
        self.assertEqual(self.notify(offer(1, stale=True), offer(2, price=2400000)), "baseline")
        self.assertEqual(self.notify(offer(1)), "quiet")
        self.assertEqual(self.notify(offer(2)), "sent")
        self.request.assert_called_once()

    def test_no_retry_of_ambiguous_network_failure(self):
        self.response.read.side_effect = TimeoutError("testkey")
        self.assertEqual(self.notify(offer()), "baseline")
        with patch("builtins.print") as output:
            self.assertEqual(self.notify(offer(7)), "unknown")
            self.assertNotIn("testkey", str(output.mock_calls))
        self.assertEqual(self.notify(offer(7), at=2000), "quiet")
        self.request.assert_called_once()

    def test_delayed_retry_after_explicit_rejection(self):
        self.assertEqual(self.notify(offer()), "baseline")
        self.response.status = 429
        self.response.read.return_value = b'{"ok":false,"parameters":{"retry_after":4000}}'
        self.assertEqual(self.notify(offer(7)), "rejected")
        self.assertEqual(self.notify(offer(7), at=3000), "cooldown")
        self.response.status = 200
        self.response.read.return_value = b'{"ok":true}'
        self.assertEqual(self.notify(offer(7), at=4001), "sent")
        self.assertEqual(self.request.call_count, 2)

    def test_one_digest_and_no_untrusted_links(self):
        self.assertEqual(self.notify(offer(1)), "baseline")
        rows = [offer(i, url=f"https://www.avito.ru.bad.example/unsafe_{i}") for i in range(2, 22)]
        self.assertEqual(self.notify(*rows), "sent")
        message = json.loads(self.request.return_value.request.call_args.args[2])["text"]
        self.assertNotIn("unsafe", message)
        self.assertIn("Ещё 12", message)
        self.assertLessEqual(len(message), 4096)
        self.assertEqual(self.notify(*rows, at=2000), "quiet")

    def test_no_sending_if_state_not_persisted_or_already_locked(self):
        self.assertEqual(self.notify(offer()), "baseline")
        with alerts.reserve_sources(self.directory, ["telegram"]):
            self.assertEqual(self.notify(offer(7)), "busy")
        with patch.object(alerts, "write_json_atomic", side_effect=PermissionError):
            self.assertEqual(self.notify(offer(7)), "invalid")
        self.request.assert_not_called()
