"""Пересъёмка архивных чёрно-белых карточек с сайта RU09."""
from pathlib import Path
from tempfile import TemporaryDirectory

from PIL import Image, ImageChops
from playwright.sync_api import Error as BrowserError

from . import media, ru09
from .settings import PROJECT_ROOT


def is_gray(path):
    with Image.open(path) as image:
        if image.mode in ("1", "L", "LA"):
            return True
        red, green, blue = image.convert("RGB").split()
        return not (ImageChops.difference(red, green).getbbox() or
                    ImageChops.difference(red, blue).getbbox())


def main():
    root = PROJECT_ROOT / "media"
    folder = root / "ru09"
    pending = {}
    for source in (*folder.glob("*/*.png"), *folder.glob("*/*/screenshot.png")):
        identifier = source.parent.name if source.name == "screenshot.png" else source.stem
        if not identifier.isascii() or not identifier.isdecimal():
            continue
        target = folder / identifier[-2:].zfill(2) / f"{identifier}-live.png"
        if not target.exists() and is_gray(source):
            pending[identifier] = target
    print(f"Серых карточек для пересъёмки: {len(pending)}", flush=True)
    saved = removed = failed = timeouts = 0
    if not pending:
        return 0
    try:
        with media.open_archive(root) as archive:
            for identifier, target in sorted(pending.items(), reverse=True):
                try:
                    archive._load_card(ru09.new_record(identifier))
                    timeouts = 0
                    with TemporaryDirectory(dir=target.parent) as temp:
                        png = Path(temp) / "capture.png"
                        archive.page.screenshot(path=str(png), full_page=True, animations="disabled", timeout=30000)
                        if ru09._detail_id(archive.page.url) != identifier or is_gray(png):
                            raise media.MediaError("Не подтверждён ID или цвет снимка")
                        png.replace(target)
                    saved += 1
                    if saved % 25 == 0:
                        print(f"Сохранено {saved}", flush=True)
                except media.CardUnavailable:
                    removed += 1
                    timeouts = 0
                except (BrowserError, media.MediaError, OSError) as exc:
                    failed += 1
                    reason = str(exc).splitlines()[0]
                    print(f"{identifier}: {reason}", flush=True)
                    timeouts = timeouts + 1 if "timed out" in reason.lower() or "timeout" in reason.lower() else 0
                    if timeouts >= 3:
                        print("Три тайм-аута подряд. Повторный запуск продолжит пересъёмку.", flush=True)
                        break
    except media.MediaError as exc:
        print(exc)
        return 6
    print(f"Сохранено: {saved}, снято с публикации: {removed}, ошибок: {failed}, "
          f"не проверено: {len(pending) - saved - removed - failed}.")
    return 6 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
