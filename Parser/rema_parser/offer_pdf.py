"""Автономная выгрузка карточки по площадке и ID из снимка «Карта и рынок»."""
import argparse
from datetime import datetime
import json
from pathlib import Path

from . import market
from .media_store import listing_folder
from .settings import PROJECT_ROOT
from .records import RU09_SOURCE

SITES = {"avito": "Авито", "cian": "Циан", "ru09": RU09_SOURCE}
ORIGIN = "https://report.invalid/"


def export(report, source, external_id, *, media_dir=None):
    """Печатаем данные из отчёта, не выполняя скрипты исходного HTML и запросы к сайтам."""
    from playwright.sync_api import sync_playwright
    data = json.loads(report.read_text(encoding="utf-8").split("const data=",1)[1].split(";\nconst $=",1)[0])
    now = datetime.strptime(data["stamp"], "%d.%m.%Y · %H:%M")
    row = next((r for r in data["rows"]
                if r["site"] == SITES[source] and str(r["ext"]) == str(external_id)), None)
    if row is None:
        raise ValueError("Такого объявления нет в снимке")
    ids = {row["id"]}
    for key in ("estimate", "income"):
        ids.update(row.get(key, {}).get("ids", []))
    subset = [r for r in data["rows"] if r["id"] in ids]
    html = market.render(subset, now, [])
    root = Path(media_dir or report.parent.parent.parent/"media").resolve()
    folder = listing_folder(root, source, external_id)
    images = {}
    for number in range(1, 100):
        image = folder/f"photo-{number:02}.webp"
        name = image.relative_to(root).as_posix()
        if name in row.get("pictures", []):
            images[ORIGIN+"media/"+name] = image

    def serve(route):
        url = route.request.url
        if url == ORIGIN+"logs/market/index.html":
            return route.fulfill(status=200, content_type="text/html; charset=utf-8", body=html)
        file = images.get(url)
        if file:
            try:
                if file.resolve() == file and file.is_file() and file.stat().st_size <= 20*1024**2:
                    return route.fulfill(status=200, content_type="image/webp", body=file.read_bytes())
            except OSError:
                pass
        route.abort()

    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        try:
            page = browser.new_page(offline=True, service_workers="block")
            page.route("**/*", serve)
            page.goto(ORIGIN+"logs/market/index.html")
            page.evaluate("id=>preparePaper(indexById.get(id))", row["id"])
            return page.pdf(format="A4", print_background=True, prefer_css_page_size=True)
        finally:
            browser.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("site", choices=SITES)
    parser.add_argument("id")
    parser.add_argument("output", type=Path)
    parser.add_argument("--report", type=Path, default=PROJECT_ROOT/"logs/market/index.html")
    parser.add_argument("--media-dir", type=Path)
    args = parser.parse_args()
    if args.output.suffix.lower() != ".pdf":
        parser.error("Укажите имя нового файла с расширением .pdf")
    try:
        pdf = export(args.report, args.site, args.id, media_dir=args.media_dir)
        with args.output.open("xb") as file:
            file.write(pdf)
    except FileExistsError:
        parser.error("Файл уже существует. Выберите другое имя.")
    except (ValueError, KeyError, IndexError, OSError) as exc:
        parser.error(f"Проверьте путь к снимку и ID объявления ({type(exc).__name__})")
    print(f"Готово · {args.output}")


if __name__ == "__main__":
    main()
