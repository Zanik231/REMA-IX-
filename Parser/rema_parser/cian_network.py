"""Ограничения загрузчика Циана на общем сервере Windows. Включаются файлом конфигурации."""
import json
from math import ceil
import os
from pathlib import Path
import subprocess
import time

from .collection_output import detail
from .collection_progress import write_json_atomic
from .records import SourcePaused


class NetworkPause(SourcePaused):
    """Отложить весь источник до следующего планового цикла."""


def _pause_state(root):
    path = root / "logs/cian-pause.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        until = data["until"]
        if type(until) is not int or not 0 <= until <= 253402300800:  # Конец 9999 года UTC.
            raise ValueError
    except FileNotFoundError:
        return {}
    except (OSError, KeyError, TypeError, ValueError, RecursionError):
        raise NetworkPause("Не удалось прочитать logs/cian-pause.json. Запрос к Циану не отправлен.") from None
    return data


def check_retry_after(root):
    """Проверить срок площадки до запуска браузера, включая первый запрос входа."""
    data = _pause_state(root)
    remaining = data.get("until", 0) - time.time()
    if remaining > 0:
        why = " после HTTP 429" if data.get("rate_limit") else ""
        raise NetworkPause(f"Пауза для Циана{why}. Осталось {ceil(remaining)} сек. Запрос не отправлен.",
                           planned=True)
    return data


def _level(state, now):
    last, strikes = state.get("limited_at"), state.get("strikes")
    if type(last) is int and type(strikes) is int and 0 <= now-last < 48*3600:
        return min(4, max(0, strikes))
    return 0


class CianPacing:
    """Уменьшаем частоту и объём планового сбора после ограничений площадки."""
    def __init__(self, state):
        now = time.time()
        # После паузы возвращаем нагрузку ступенчато, если новых отказов нет.
        level = _level(state, now)
        if level:
            elapsed = max(0, now - state.get("until", state["limited_at"]))
            level = max(0, level - int(elapsed // (12 * 3600)))
        self.interval = (0, 6, 8, 10, 12)[level]
        self.batch = (0, 220, 175, 130, 90)[level]
        self.next_page = 0.0

    def wait(self):
        delay = self.next_page - time.monotonic()
        if delay > 0:
            time.sleep(delay)

    def start_page(self):
        self.next_page = time.monotonic() + self.interval


def save_retry_after(root, delay, *, limited=False):
    """Длинный Retry-After имеет приоритет над локальным интервалом."""
    now = time.time()
    data = _pause_state(root)
    server_until = data.get("server_until", data.get("until", 0))
    if type(server_until) is not int or not 0 <= server_until <= 253402300800:
        server_until = 0
    data.update(server_until=max(server_until, ceil(now + delay)), rate_limit=limited)
    if limited:
        strikes = min(4, _level(data, now)+1)
        delay = max(delay, (2, 4, 8, 12)[strikes-1] * 3600)
        data.update(strikes=strikes, limited_at=int(now))
    data["until"] = max(data["server_until"], ceil(now + delay))
    try:
        write_json_atomic(root / "logs/cian-pause.json", data)
    except OSError:
        raise NetworkPause("Не удалось сохранить срок паузы. Проверьте права на logs.") from None
    return data["until"]-int(now)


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
        self.confirm_connection = False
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

    def _confirmed_connection(self):
        if not self.confirm_connection:
            return True
        # Короткий опрос порта мониторингом может закончиться сам. Не посылаем
        # запросов к сайту, пока две последовательные проверки не покажут простой.
        for delay in (2, 5):
            time.sleep(delay)
            if game_connected(_system_tool("netstat.exe", "-an"), self.port):
                return True
        return False

    def check(self):
        now = time.monotonic()
        if now >= self.next_game_check:
            if game_connected(_system_tool("netstat.exe", "-an"), self.port):
                if self._confirmed_connection():
                    raise NetworkPause("Есть подключение Minecraft. Циан отложен до следующего цикла.", planned=True)
                detail("[cian] Подключение к игровому порту завершилось. Две проверки подтвердили простой.")
                now = time.monotonic()
                self.next_event_check = 0  # После ожидания заново проверяем сброс сети.
            self.next_game_check = now + 2
        if now >= self.next_event_check:
            query = ("*[System[Provider[@Name='Microsoft-Windows-NDIS'] and EventID=10400 "
                     "and TimeCreated[timediff(@SystemTime) <= 5400000]]]")
            if _system_tool("wevtutil.exe", "qe", "System", "/q:" + query,
                            "/c:1", "/rd:true", "/f:xml").strip():
                raise NetworkPause("За последние 90 минут был сброс сети NDIS 10400. Циан отложен.", planned=True)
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
