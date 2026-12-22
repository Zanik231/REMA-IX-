from types import SimpleNamespace
import unittest
from unittest.mock import patch, Mock, MagicMock

from rema_parser import cian_network as network, cian_public, media

IDLE = b"  TCP    0.0.0.0:25565   0.0.0.0:0   LISTENING\n"
PLAYING = IDLE + b"  TCP    [::1]:25565  [::1]:4560  ESTABLISHED\n"


class CianNetworkTests(unittest.TestCase):
    def test_only_local_game_connections(self):
        for row in [b"TCP 127.0.0.1:4560 127.0.0.1:25565 ESTABLISHED",
                    b"TCP [::1]:25565 [::1]:123 TIME_WAIT", b"TCP [::]:25565 [::]:0 LISTENING"]:
            self.assertFalse(network.game_connected(IDLE + row, 25565))
        self.assertTrue(network.game_connected(PLAYING, 25565))
        self.assertTrue(network.game_connected(b"TCP 10.1.1.1:25565 10.1.1.2:4560 ESTABLISHED", 25565))
        with self.assertRaises(network.NetworkPause):
            network.game_connected(b"", 25565)

    def test_idle_then_player_or_reset_stops_navigation(self):
        for replies in ([IDLE, b"", PLAYING], [IDLE, b"", IDLE, b"<Event/>"]):
            guard = network.CianNetwork(25565)
            with patch.object(network, "_system_tool", side_effect=replies), \
                    patch.object(network.time, "monotonic", side_effect=[100, 114]):
                guard.check()
                with self.assertRaises(network.NetworkPause):
                    guard.check()

    def test_busy_before_browser(self):
        args = SimpleNamespace(service=True)
        with patch.object(network.CianNetwork, "configured", return_value=network.CianNetwork(25565)), \
                patch.object(network, "_system_tool", return_value=PLAYING), patch.object(network.time, "sleep"), \
                patch("rema_parser.cian_cookies.read_browser_cookies") as cookies:
            with self.assertRaisesRegex(network.NetworkPause, "Minecraft"):
                list(cian_public.collect_public(args))
            cookies.assert_not_called()

    def test_short_port_probe_requires_two_idle_checks_before_navigation(self):
        guard = network.CianNetwork(25565)
        guard.confirm_connection = True
        page = Mock(_rema_network=guard)
        page.goto.return_value.status = 200
        with patch.object(network, "_system_tool", side_effect=[PLAYING, IDLE, IDLE, b""]) as system, \
                patch.object(network.time, "sleep", side_effect=lambda _: page.goto.assert_not_called()) as sleep:
            cian_public._navigate(page, cian_public.BASE, service=True)
        self.assertEqual([call.args[0] for call in sleep.call_args_list], [2, 5])
        self.assertEqual([call.args[0] for call in system.call_args_list],
                         ["netstat.exe", "netstat.exe", "netstat.exe", "wevtutil.exe"])
        page.goto.assert_called_once()

    def test_reconnection_network_reset_or_unknown_state_prevents_request(self):
        for replies in ([PLAYING, PLAYING], [PLAYING, IDLE, PLAYING], [PLAYING, b""],
                        [PLAYING, IDLE, IDLE, b"<Event/>"]):
            guard = network.CianNetwork(25565)
            guard.confirm_connection = True
            page = Mock(_rema_network=guard)
            with self.subTest(replies=replies), patch.object(network, "_system_tool", side_effect=replies), \
                    patch.object(network.time, "sleep"), self.assertRaises(network.NetworkPause):
                cian_public._navigate(page, cian_public.BASE, service=True)
            page.goto.assert_not_called()

    def test_short_connection_forces_fresh_event_check_after_wait(self):
        guard = network.CianNetwork(25565)
        guard.confirm_connection = True
        page = Mock(_rema_network=guard)
        with patch.object(network, "_system_tool", side_effect=[IDLE, b"", PLAYING, IDLE, IDLE, b"<Event/>"]), \
                patch.object(network.time, "monotonic", side_effect=[100, 103, 110]), patch.object(network.time, "sleep"):
            guard.check()
            with self.assertRaisesRegex(network.NetworkPause, "NDIS"):
                cian_public._navigate(page, cian_public.BASE, service=True)
        page.goto.assert_not_called()

    def test_guard_applies_to_retries_and_chromium(self):
        guard = network.CianNetwork(25565)
        page = Mock()
        with patch.object(guard, "check"):
            guard.attach(page)
        send = page.context.new_cdp_session.return_value.send
        self.assertEqual(send.call_args.args[1]["downloadThroughput"], 250_000)
        with patch.object(guard, "before_page", side_effect=network.NetworkPause("join")):
            with self.assertRaises(network.NetworkPause):
                cian_public._navigate(page, "https://tomsk.cian.ru/")
            page.goto.assert_not_called()

    def test_photo_stream_pacing_and_interruption(self):
        guard = network.CianNetwork(25565)
        client = MagicMock()
        client._rema_network = guard
        response = client.get.return_value.__enter__.return_value
        response.status_code = 200
        response.iter_content.return_value = [b"a"*10000, b"b"*10000]
        with patch.object(guard, "check", side_effect=[None, None, network.NetworkPause("join")]), \
                patch.object(network.time, "monotonic", return_value=0), \
                patch.object(network.time, "sleep") as sleep:
            with self.assertRaises(network.NetworkPause):
                media._download(client, "url", "card")
            self.assertEqual(sleep.call_args_list[0].args, (0.1,))
            client.get.return_value.__exit__.assert_called_once()
