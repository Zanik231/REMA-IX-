"""Локальная диагностика через rema.bat --check. Сеть и рабочая БД не используются."""
import io
import os
from pathlib import Path
import sys
from tempfile import TemporaryFile

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

ROOT = Path(os.getenv("REMA_SERVICE_ROOT") or Path(__file__).resolve().parents[1])


def check_browser():
    from PIL import Image
    from playwright.sync_api import sync_playwright

    with sync_playwright() as playwright:
        if not Path(playwright.chromium.executable_path).is_file():
            raise FileNotFoundError("Chromium")
        browser = playwright.chromium.launch(headless=True)
        try:
            page = browser.new_page(viewport={"width": 320, "height": 200})
            page.set_content("<h1>REMA</h1>")
            with Image.open(io.BytesIO(page.screenshot())) as image:
                image.save(io.BytesIO(), "WEBP")
        finally:
            browser.close()


def main():
    print(f"Python {sys.version.split()[0]} — {sys.executable}")
    try:
        import lxml.etree
        import psycopg2
        from rema_parser import avito, cian_public, description_ai, runner
        from rema_parser.cian_cookies import read_browser_cookies
        from rema_parser.records import SourceError
        from rema_parser.settings import DB_CONFIG
    except ImportError as error:
        print(f"[Ошибка] Не загружен модуль {error.name}. Установите зависимости через пункт 7.")
        return 2
    except ValueError:
        print("[Ошибка] Проверьте конфигурацию, в том числе DB_PORT.")
        return 2

    problems = []
    if not (ROOT / "config/rema_config.bat").is_file():
        problems.append("Нет config/rema_config.bat. Заполните его по образцу rema_config.example.bat.")
    if not DB_CONFIG["password"]:
        print("[БД] Пароль не задан. Проверьте способ подключения через пункт 8.")
    for folder in ("logs", "media", "exports", "config/cian-browser"):
        try:
            path = ROOT / folder
            path.mkdir(parents=True, exist_ok=True)
            with TemporaryFile(dir=path) as probe:
                probe.write(b"REMA")
        except OSError:
            problems.append(f"Нет доступа на запись в {folder}.")
    for kind, prefix in (("commercial", "REMA_AVITO"), ("land", "REMA_AVITO_LAND")):
        for operation in ("sale", "rent"):
            key = f"{prefix}_{operation.upper()}"
            try:
                avito._url(os.getenv(key + "_URL", ""), kind=kind)
                if os.getenv(key + "_HTML_DIR"):
                    problems.append(f"Уберите {key}_HTML_DIR для живого сбора.")
            except SourceError:
                problems.append(f"Проверьте {key}_URL для живого сбора.")
            try:
                cian_public.search_url(kind, operation, 1)
            except (SourceError, ValueError):
                problems.append(f"Проверьте {key.replace('AVITO', 'CIAN')}_URL.")
    if os.getenv("REMA_AVITO_STORAGE_STATE") and not avito.browser_storage_state():
        problems.append("Не найден файл REMA_AVITO_STORAGE_STATE.")
    try:
        cookies = read_browser_cookies()
        print("[Циан] " + ("Формат cookies проверен." if cookies else "Используется профиль Chromium."))
    except SourceError as error:
        problems.append(str(error))
    try:
        print(f"[Служба] Пауза между циклами — {runner.service_interval()} мин.")
    except ValueError as error:
        problems.append(str(error))
    try:
        description_ai.ollama_settings()
    except ValueError:
        problems.append("Проверьте REMA_OLLAMA_TIMEOUT.")
    print("[Geoapify] " + ("Ключ задан." if os.getenv("REMA_GEOAPIFY_API_KEY", "").strip() else "Без ключа этап будет пропущен."))
    try:
        check_browser()
        print("[OK] Chromium без окна, снимок PNG и преобразование в WebP.")
    except Exception as error:
        problems.append(f"Ошибка проверки медиа ({type(error).__name__}). Выполните scripts\\install_media.bat.")
    for problem in problems:
        print(f"[Ошибка] {problem}")
    print(f"Проблем: {len(problems)}. Доступ к площадкам, PostgreSQL и Ollama не проверялся.")
    return 2 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
