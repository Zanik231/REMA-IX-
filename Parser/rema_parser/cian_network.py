"""Ограничения загрузчика Циана на общем сервере Windows. Включаются файлом конфигурации."""
import json
import os
from pathlib import Path
import subprocess
import time

from .records import SourcePaused


class NetworkPause(SourcePaused):
    """Отложить весь источник до следующего планового цикла."""


def _system_tool(tool, *args):
    exe = Path(os.environ["SystemRoot"]) / "System32" / tool
    try:
        return subprocess.run([str(exe), *args], stdin=subprocess.DEVNULL,
                              capture_output=True, check=True, timeout=5,
                              creationflags=subprocess.CREATE_NO_WINDOW).stdout
    except (OSError, subprocess.SubprocessError) as error:
        raise NetworkPause(f"Не удалось проверить сеть ({tool}). Сбор Циана отложен.") from error


def game_connected(output, port):
    # Проверяем локальный порт IPv4/IPv6. Состояния Windows могут быть локализованы.
    suffix = b":" + str(port).encode("ascii")
    found_tcp = False
    for line in output.splitlines():
        fields = line.split()
        if len(fields) < 4 or fields[0] != b"TCP":
            continue
        found_tcp = True
        if (fields[1].endswith(suffix) and not fields[2].endswith(b":0")
                and fields[3] not in (b"TIME_WAIT", b"CLOSED")):
            return True
    if not found_tcp:
        raise NetworkPause("Нет данных TCP для проверки порта игры. Циан отложен.")
    return False


class CianNetwork:
    def __init__(self, port):
        self.port = port
        self.next_game_check = self.next_event_check = self.next_page = 0.0
        self.session = None

    @classmethod
    def configured(cls, root):
        try:
            cfg = json.loads((root / "config/cian-network.json").read_text(encoding="utf-8-sig"))
            port = cfg["minecraft_port"]
            if type(port) is not int or not 1 <= port <= 65535 or os.name != "nt":
                raise ValueError
        except FileNotFoundError:
            return None
        except (ValueError, KeyError, TypeError, OSError) as error:
            raise NetworkPause("Проверьте config/cian-network.json. Сбор Циана отложен.") from error
        return cls(port)

    def check(self):
        now = time.monotonic()
        if now >= self.next_game_check:
            if game_connected(_system_tool("netstat.exe", "-an"), self.port):
                raise NetworkPause("Есть подключение Minecraft. Циан отложен до следующего цикла.")
            self.next_game_check = now + 2
        if now >= self.next_event_check:
            query = ("*[System[Provider[@Name='Microsoft-Windows-NDIS'] and EventID=10400 "
                     "and TimeCreated[timediff(@SystemTime) <= 5400000]]]")
            if _system_tool("wevtutil.exe", "qe", "System", "/q:" + query,
                            "/c:1", "/rd:true", "/f:xml").strip():
                raise NetworkPause("За последние 90 минут был сброс сети NDIS 10400. Циан отложен.")
            self.next_event_check = now + 12

    def attach(self, page):
        self.check()
        self.session = page.context.new_cdp_session(page)
        self.session.send("Network.enable")
        self.session.send("Network.emulateNetworkConditions", {
            "offline": False, "latency": 0, "downloadThroughput": 250_000,
            "uploadThroughput": 62_500,
        })
        page._rema_network = self

    def before_page(self):
        self.check()
        remaining = self.next_page - time.monotonic()
        if remaining > 0:
            time.sleep(remaining)
            self.check()
        self.next_page = time.monotonic() + 5

    def pace_photo(self, start, size):
        # Скорость чтения без накопления бюджета за время простоя.
        wait = start + size / 100_000 - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        self.check()


def network_guard(client):
    guard = getattr(client, "_rema_network", None)
    return guard if isinstance(guard, CianNetwork) else None
