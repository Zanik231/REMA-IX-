"""Повторяемые офлайн-замеры HTML, без запросов к сайту и записи в БД."""
import argparse
import importlib.metadata
import importlib.util
import json
from pathlib import Path
import platform
from statistics import median
import sys
from time import perf_counter

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from rema_parser import parsing
from rema_parser.settings import PROJECT_ROOT


def benchmark(directory, repeats=9, reference=None):
    baseline = None
    if reference:
        spec = importlib.util.spec_from_file_location("rema_parser._benchmark_reference", reference)
        baseline = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(baseline)
    rows = []
    for path in sorted(Path(directory).glob("*.html")):
        html = path.read_text(encoding="utf-8-sig")
        # Полные страницы и сохранённые фрагменты определяются по разметке.
        name = "parse_detail_html" if 'realty_detail_attr' in html else "parse_listing_page"
        current = getattr(parsing, name)
        functions = [getattr(baseline, name), current] if baseline else [current]
        expected = functions[0](html)
        for function in functions[1:]:
            if function(html) != expected:
                raise ValueError(f"Результаты разбора различаются: {path.name}")
        durations = [[] for _ in functions]
        for iteration in range(repeats):
            # Чередуем порядок, чтобы один вариант не измерялся всегда первым.
            order = range(len(functions)) if iteration % 2 == 0 else reversed(range(len(functions)))
            for index in order:
                started = perf_counter()
                functions[index](html)
                durations[index].append(perf_counter() - started)
        row = {"file": path.name, "kind": name, "html_bytes": len(html.encode("utf-8")),
               "after_seconds": median(durations[-1])}
        if baseline:
            row["before_seconds"] = median(durations[0])
            row["speedup"] = row["before_seconds"] / row["after_seconds"]
        rows.append(row)
    if not rows:
        raise ValueError("В указанной папке нет HTML-файлов")
    return {"python": platform.python_version(), "repeats": repeats,
            "libraries": {name: importlib.metadata.version(name)
                          for name in ("beautifulsoup4", "lxml", "requests")},
            "parity_checked": baseline is not None, "pages": rows}


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--html-dir", default="logs/performance")
    ap.add_argument("--reference", help="сохранённая прежняя версия parsing.py")
    ap.add_argument("--repeats", type=int, default=9)
    ap.add_argument("--output", default="logs/performance/benchmark.json")
    args = ap.parse_args()
    if args.repeats < 1:
        ap.error("--repeats должен быть положительным")
    report = benchmark(PROJECT_ROOT / args.html_dir, args.repeats,
                       PROJECT_ROOT / args.reference if args.reference else None)
    output = PROJECT_ROOT / args.output
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    for kind in ("parse_listing_page", "parse_detail_html"):
        rows = [row for row in report["pages"] if row["kind"] == kind]
        if rows:
            after = sum(row["after_seconds"] for row in rows)
            message = f"{kind}: {len(rows)} стр., среднее {after / len(rows) * 1000:.2f} мс"
            if args.reference:
                before = sum(row["before_seconds"] for row in rows)
                message += f", раньше {before / len(rows) * 1000:.2f} мс, ускорение {before / after:.2f}x"
            print(message)
    print(output)


if __name__ == "__main__":
    main()
