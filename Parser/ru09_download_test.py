"""Standalone benchmark for full-page downloads from ru09."""

import argparse
import http.client
import math
import socket
import statistics
import time
import urllib.request


BASE_URL = "https://www.tomsk.ru09.ru"
TARGETS = (
    ("Продажа", BASE_URL + "/realty/?otype=3&type=1&perpage=50"),
    ("Аренда", BASE_URL + "/realty/?otype=3&type=2&perpage=50"),
    ("Карточка 4990090", BASE_URL + "/realty?subaction=detail&id=4990090"),
    ("Карточка 5196732", BASE_URL + "/realty?subaction=detail&id=5196732"),
    ("Карточка 5221668", BASE_URL + "/realty?subaction=detail&id=5221668"),
)
HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
    ),
    "Accept-Encoding": "identity",
    "Accept-Language": "ru-RU,ru;q=0.9",
}


def download(url, timeout):
    request = urllib.request.Request(url, headers=HEADERS)
    started = time.perf_counter()
    with urllib.request.urlopen(request, timeout=timeout) as response:
        if response.status != 200:
            raise ValueError(f"HTTP {response.status}")
        expected_size = response.length
        size = 0
        while chunk := response.read(64 * 1024):
            size += len(chunk)
        elapsed = time.perf_counter() - started
    if not size or (expected_size is not None and size != expected_size):
        raise ValueError("пустой или неполный ответ")
    return elapsed, size


def main():
    parser = argparse.ArgumentParser(description="Замер полного скачивания страниц ru09.")
    parser.add_argument("--rounds", type=int, default=3, help="число прогонов по всем URL (по умолчанию 3)")
    parser.add_argument("--delay", type=float, default=1, help="пауза между запросами, с (по умолчанию 1)")
    parser.add_argument("--timeout", type=float, default=15, help="тайм-аут сетевой операции, с (по умолчанию 15)")
    parser.add_argument("--url", action="append", help="свой HTTP(S) URL вместо стандартных, можно повторять")
    args = parser.parse_args()
    if args.rounds < 1:
        parser.error("--rounds должен быть не меньше 1")
    if not math.isfinite(args.delay) or args.delay < 0:
        parser.error("--delay должен быть конечным числом от 0")
    if not math.isfinite(args.timeout) or args.timeout <= 0:
        parser.error("--timeout должен быть конечным числом больше 0")
    if args.url and any(not url.startswith(("http://", "https://")) for url in args.url):
        parser.error("--url должен начинаться с http:// или https://")

    targets = [(url, url) for url in args.url] if args.url else TARGETS
    samples = [[] for _ in targets]
    print(f"Машина: {socket.gethostname()}")
    print(f"Прогонов: {args.rounds} | URL: {len(targets)} | Пауза: {args.delay:g} с")
    for round_index in range(args.rounds):
        for target_index, (label, url) in enumerate(targets):
            if round_index or target_index:
                time.sleep(args.delay)
            prefix = f"[{round_index + 1}/{args.rounds}] {label}"
            try:
                elapsed, size = download(url, args.timeout)
            except (OSError, ValueError, http.client.HTTPException) as error:
                print(f"{prefix}: ошибка — {error}", flush=True)
                continue
            samples[target_index].append(elapsed)
            print(f"{prefix}: {elapsed * 1000:.1f} мс | {size / 1024:.1f} КиБ", flush=True)

    print("\nСреднее время скачивания по URL")
    for (label, _), times in zip(targets, samples):
        average = f"{statistics.mean(times) * 1000:.1f} мс" if times else "нет успешных загрузок"
        print(f"{label}: {average} ({len(times)}/{args.rounds})")

    all_times = [elapsed for times in samples for elapsed in times]
    attempted = args.rounds * len(targets)
    print(f"\nУспешно: {len(all_times)}/{attempted} | Ошибок: {attempted - len(all_times)}")
    if all_times:
        print(f"Среднее по успешным загрузкам: {statistics.mean(all_times) * 1000:.1f} мс")
        print(f"Медиана: {statistics.median(all_times) * 1000:.1f} мс")
    return 0 if len(all_times) == attempted else 1


if __name__ == "__main__":
    raise SystemExit(main())
