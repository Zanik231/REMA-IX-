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
    # Старый запуск теперь использует общий архив и полноценную историю цен.
    import sys
    from .cli import main as collect_main
    sys.argv = [sys.argv[0], '--source', 'ru09', '--media', '--refresh-media',
                '--no-enrich-descriptions', '--no-removal-check', '--threads', '3', *sys.argv[1:]]
    return collect_main()


if __name__ == '__main__':
    raise SystemExit(main())
