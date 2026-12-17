"""Аргументы командной строки и управление сбором."""
import argparse
import os
import sys
import time
import traceback
from contextlib import ExitStack, redirect_stdout, redirect_stderr
from concurrent.futures import ThreadPoolExecutor
from threading import Event, Lock

from . import avito, cian, media, ru09
from .collection_progress import service_progress
from .settings import DB_CONFIG, PROJECT_ROOT
from .performance import measurements
from .database import DbWriter
from .description_ai import process_queue
from .export import export_records
from .vat import collection_vat_audit
from .records import STATUS_FAILED, STATUS_FOUND, STATUS_MAYBE_REMOVED, STATUS_UNAVAILABLE, SourceError, SourcePaused, now_dt
from .runner import CollectionBusy, reserve_sources, run_service, service_interval, service_ollama

SOURCES = {"ru09": ru09, "avito": avito, "cian": cian}


SOURCE_GROUPS = {"ru09-cian": ("ru09", "cian"), "cian-avito": ("cian", "avito"), "all": tuple(SOURCES)}


class _LogTee:
    def __init__(self, console, logfile, lock):
        self.console, self.logfile, self.lock = console, logfile, lock

    def write(self, text):
        with self.lock:
            self.console.write(text)
            self.logfile.write(text)
            self.logfile.flush()
        return len(text)

    def flush(self):
        with self.lock:
            self.console.flush()
            self.logfile.flush()

    def __getattr__(self, name):
        return getattr(self.console, name)


def parse_args(argv=None):
    ap = argparse.ArgumentParser(description="REMA: продажа и аренда коммерческой недвижимости и земли")
    ap.add_argument("--full", action="store_true",
                    help="все площадки до конца выдачи, фото, снимки, Qwen и Geoapify при наличии ключа")
    ap.add_argument("--headless", action="store_true", help="Chromium без окон и ожидания ручных проверок")
    ap.add_argument("--service", action="store_true",
                    help="повторять --full --headless с паузой REMA_SERVICE_INTERVAL_MINUTES (по умолчанию 120)")
    ap.add_argument("--no-geocode", action="store_true", help="не отправлять адреса в Geoapify при --full")
    ap.add_argument("--source", choices=(*SOURCES, *SOURCE_GROUPS),
                    help="площадка для сбора (по умолчанию ru09)")
    ap.add_argument("--operation", choices=("sale", "rent", "both"), default="both",
                    help="sale — продажа, rent — аренда, both — оба раздела (по умолчанию)")
    ap.add_argument("--property-type", choices=("commercial", "land", "both"), default="both",
                    help="commercial — коммерческая, land — земля, both — оба вида (по умолчанию)")
    ap.add_argument("--pages", type=int, help="макс. страниц каждого раздела (в --full по умолчанию без ограничения)")
    ap.add_argument("--limit", type=int, default=None, help="не больше N объявлений из каждого раздела")
    ap.add_argument("--ids", default=None, help="только эти ID через запятую (отладка)")
    ap.add_argument("--ru09-html-dir", action="append", metavar="DIR",
                    help="прочитать сохранённые UTF-8 карточки ID.html; можно указать несколько папок")
    ap.add_argument("--no-details", action="store_true",
                    help="устарело: отдельные поля доступны только на детальных страницах")
    avito_mode = ap.add_mutually_exclusive_group()
    avito_mode.add_argument("--avito-json", metavar="FILE_OR_HTTPS_URL",
                            help="импорт объявлений Авито из файла или HTTPS-ленты JSON")
    avito_mode.add_argument("--avito-browser", action="store_true",
                            help="собирать объявления Авито через окно Chromium")
    cian_mode = ap.add_mutually_exclusive_group()
    cian_mode.add_argument("--cian-agent-api", action="store_true",
                           help="Циан: прежний поиск кабинета агента с Cookie и JSON-запросами")
    cian_mode.add_argument("--cian-html-dir", metavar="DIR",
                           help="Циан: разобрать сохранённые HTML-карточки вместо загрузки в Chromium")
    cian_mode.add_argument("--cian-login", action="store_true",
                           help="Циан: дождаться ручного входа в аккаунт перед сбором")
    ap.add_argument("--cian-audit", default="logs/cian-fields.json", metavar="JSON",
                    help="отчёт по каждому полю Циана, включая незаполненные")
    ap.add_argument("--cian-wait-seconds", type=int, default=600,
                    help="ожидание ручной проверки/входа Циана, секунд (по умолчанию 600)")
    ap.add_argument("--cian-local-captcha", action="store_true",
                    help="одна локальная попытка решения поворотной CAPTCHA; при сомнении — ручной режим")
    ap.add_argument("--cian-cookies", metavar="FILE",
                    help="импорт cookies Циана из JSON/storage_state или строки Cookie")
    ap.add_argument("--deduplicate-only", action="store_true",
                    help="сопоставить сохранённые объявления Циана и ru09 без сбора")
    ap.add_argument("--dedup-dry-run", action="store_true",
                    help="показать число совпадений Циана/ru09 без изменения связей")
    ap.add_argument("--no-db", action="store_true", help="не писать в БД")
    ai = ap.add_mutually_exclusive_group()
    ai.add_argument("--enrich-descriptions", action="store_true",
                    help="обрабатывать очередь через Ollama параллельно со сбором")
    ai.add_argument("--ai-only", action="store_true",
                    help="обработать очередь новых описаний без сбора с площадок")
    ai.add_argument("--no-enrich-descriptions", action="store_true", help="сбор без фоновой обработки Qwen")
    ap.add_argument("--screenshots-from-db", action="store_true",
                    help="доснять сохранённые объявления ru09 из PostgreSQL")
    ap.add_argument("--geocode-only", action="store_true",
                    help="заполнить координаты адресов через Geoapify без сбора объявлений")
    ap.add_argument("--geocode-limit", type=int, default=100,
                    help="максимум адресов для геокодирования за запуск (по умолчанию 100)")
    ap.add_argument("--ai-limit", type=int, help="максимум заданий Qwen за запуск")
    ap.add_argument("--ai-debug", action="store_true", help="показывать ход обработки очереди Qwen")
    ap.add_argument("--log", metavar="FILE", help="показывать прогресс в окне и одновременно записывать журнал")
    ap.add_argument("--export", default=None, metavar="PREFIX",
                    help="сохранить CSV, JSON и XLSX в exports/ (или по абсолютному пути)")
    ap.add_argument("--media", action="store_true", help="сохранить скриншоты живых карточек и до 10 фото для RU09")
    ap.add_argument("--refresh-media", action="store_true", help="переснять медиа ru09 с сохранением прежних версий в history")
    ap.add_argument("--media-workers", type=int, default=3, help="браузеров пересъёмки ru09 (по умолчанию 3, максимум 4)")
    ap.add_argument("--media-dir", metavar="DIR", help="папка для скриншотов и медиа (по умолчанию media/)")
    ap.add_argument("--no-removal-check", action="store_true",
                    help="не проверять объявления, пропавшие из выдачи")
    ap.add_argument("--threads", type=int, default=ru09.DETAIL_THREADS)
    ap.add_argument("--profile", nargs="?", const="logs/profile.json", metavar="JSON",
                    help="замеры HTTP, HTML, БД и выгрузки; путь относительно корня проекта")
    db = ap.add_argument_group("подключение к БД (по умолчанию — REMA_DB_* или DB_CONFIG)")
    db.add_argument("--db", default=None, metavar="NAME", help="имя базы, напр. rema_test")
    db.add_argument("--db-password", default=None, metavar="PASS", help="пароль")
    db.add_argument("--db-user", default=None, metavar="USER", help="пользователь")
    db.add_argument("--db-host", default=None, metavar="HOST", help="хост")
    db.add_argument("--db-port", type=int, default=None, metavar="PORT", help="порт")
    args = ap.parse_args(argv)
    if args.service:
        args.full = args.headless = True
        try:
            args.interval_minutes = service_interval()
        except ValueError as error:
            ap.error(str(error))
        if args.no_db:
            ap.error("--service требует подключения к БД")
    if args.full:
        if (args.source not in (None, "all") or args.ai_only or args.geocode_only or args.deduplicate_only
                or args.dedup_dry_run or args.screenshots_from_db or args.ru09_html_dir or args.avito_json
                or args.cian_html_dir or args.cian_agent_api or args.no_details):
            ap.error("--full требует живого сбора всех трёх площадок без отдельных режимов и импорта")
        args.source = "all"
        args.media = args.avito_browser = args.cian_login = True
        args.enrich_descriptions = not (args.no_enrich_descriptions or args.no_db)
    else:
        args.source = args.source or "ru09"
        if args.pages is None:
            try:
                args.pages = int(os.getenv("REMA_PAGES", ru09.PAGES_RU09))
            except ValueError:
                ap.error("Проверьте PAGES в конфигурации")
    args.sources = SOURCE_GROUPS.get(args.source, (args.source,))
    if args.headless:
        if args.cian_local_captcha:
            ap.error("Для ручных проверок Циана запустите сбор без --headless и --service")
        if "avito" in args.sources and not args.avito_json:
            args.avito_browser = True
        if "cian" in args.sources and not (args.cian_agent_api or args.cian_html_dir):
            args.cian_login = True
    if args.no_geocode and not args.full:
        ap.error("--no-geocode применяется только к полному сбору")
    if args.dedup_dry_run:
        args.deduplicate_only = True
    if args.deduplicate_only and (args.no_db or args.ai_only or args.geocode_only or args.screenshots_from_db):
        ap.error("--deduplicate-only несовместим с --no-db и другими отдельными режимами")
    if os.getenv("REMA_ENRICH_DURING_COLLECT") == "1" and not (args.ai_only or args.no_enrich_descriptions or args.no_db):
        args.enrich_descriptions = True
    if args.ru09_html_dir and ("ru09" not in args.sources or args.ids or args.media or
                               args.media_dir or args.ai_only or args.screenshots_from_db or args.geocode_only):
        ap.error("--ru09-html-dir требует режима сбора RU09 без --ids и съёмки медиа")
    if (args.avito_json or args.avito_browser) and ("avito" not in args.sources or args.ai_only):
        ap.error("--avito-json и --avito-browser требуют выбора Авито в режиме сбора")
    if (args.cian_agent_api or args.cian_html_dir or args.cian_login) and ("cian" not in args.sources or args.ai_only):
        ap.error("параметры режима Циана требуют выбора Циана в режиме сбора")
    if args.cian_local_captcha and ("cian" not in args.sources or args.ai_only or args.cian_agent_api or args.cian_html_dir):
        ap.error("--cian-local-captcha применяется только к живому сбору Циана через Chromium")
    if args.cian_cookies and ("cian" not in args.sources or args.ai_only or args.geocode_only or
                             args.screenshots_from_db or args.cian_agent_api or args.cian_html_dir):
        ap.error("--cian-cookies применяется только к живому сбору Циана через Chromium")
    if args.ids is not None:
        if args.source != "ru09":
            ap.error("--ids поддерживается только с --source ru09")
        if not all(ru09.valid_id(value.strip()) for value in args.ids.split(",")):
            ap.error("--ids требует числовые ID ru09 через запятую, до 100 цифр каждый")
    if args.refresh_media and ('ru09' not in args.sources or not (args.media or args.media_dir) or args.ai_only or args.geocode_only or args.screenshots_from_db):
        ap.error('--refresh-media требует живого сбора ru09 с --media')
    if args.ai_only and args.no_db:
        ap.error("--ai-only требует подключения к БД")
    if args.geocode_only and (args.no_db or args.ai_only or args.screenshots_from_db):
        ap.error("--geocode-only требует БД и отдельного запуска без --ai-only/--screenshots-from-db")
    if not 1 <= args.geocode_limit <= 3000:
        ap.error("--geocode-limit должен быть от 1 до 3000")
    if args.screenshots_from_db and (args.no_db or args.source != "ru09" or args.ids or args.ai_only):
        ap.error("--screenshots-from-db требует подключения к БД и источника ru09 без --ids и --ai-only")
    if args.media or args.media_dir:
        if args.ai_only or args.geocode_only:
            ap.error("сбор медиа требует режима сбора объявлений")
        if "avito" in args.sources and not args.avito_json:
            args.avito_browser = True
    for option in ("pages", "limit", "ai_limit", "cian_wait_seconds", "media_workers", "threads"):
        value = getattr(args, option)
        if value is not None and value < 1:
            ap.error(f"--{option.replace('_', '-')} должен быть больше нуля")
    return args


def main():
    args = parse_args()
    if args.service:
        return run_service(lambda: _run_once(args), args.interval_minutes)
    return _run_once(args)


def _run_once(options):
    args = argparse.Namespace(**vars(options))
    logs = PROJECT_ROOT / (os.getenv("REMA_LOG_DIR") or "logs")
    if not args.log and (args.full or os.getenv("REMA_AUTO_LOG") == "1"):
        args.log = str(logs / f"collect_{now_dt():%Y-%m-%d_%H-%M-%S_%f}.log")
    with ExitStack() as stack:
        if args.log:
            log_path = PROJECT_ROOT / args.log
            args.log = str(log_path)
            log_path.parent.mkdir(parents=True, exist_ok=True)
            logfile = stack.enter_context(log_path.open("a", encoding="utf-8", buffering=1))
            log_lock = Lock()
            stack.enter_context(redirect_stdout(_LogTee(sys.stdout, logfile, log_lock)))
            stack.enter_context(redirect_stderr(_LogTee(sys.stderr, logfile, log_lock)))
            print(f"[REMA] Журнал: {log_path}", flush=True)
        if not (args.ai_only or args.geocode_only or args.deduplicate_only or args.no_details):
            try:
                stack.enter_context(reserve_sources(logs, args.sources))
            except CollectionBusy as error:
                print(f"[REMA] {error}")
                return 8
        if args.full:
            print(f"[REMA] Полный сбор. Страниц на раздел: {args.pages or 'до конца выдачи'}. "
                  f"Режим: {'без окон' if args.headless else 'с окнами'}. "
                  f"Qwen: {'включён' if args.enrich_descriptions else 'выключен'}.", flush=True)
        measurements.reset(enabled=args.profile is not None)
        try:
            if args.service and args.enrich_descriptions and os.getenv("REMA_SERVICE_OLLAMA_EXE"):
                stack.enter_context(service_ollama())
            return _main(args)
        except Exception:
            if not args.service:
                raise
            traceback.print_exc()
            return 1
        finally:
            if args.profile is not None:
                path = PROJECT_ROOT / args.profile
                measurements.write(path)
            measurements.enabled = False


def _main(args):
    if args.no_details:
        print("--no-details больше не поддерживается: для чтения отдельных полей нужны детальные страницы.")
        return 2
    config = DB_CONFIG.copy()
    for key, value in (("database", args.db), ("password", args.db_password),
                       ("user", args.db_user), ("host", args.db_host), ("port", args.db_port)):
        if value is not None:
            config[key] = value

    if args.deduplicate_only:
        return _deduplicate(config, dry_run=args.dedup_dry_run)
    if args.geocode_only:
        return _geocode(config, args.geocode_limit)
    if args.ai_only:
        return _enrich_descriptions(config, args.ai_limit, debug=args.ai_debug)
    if args.screenshots_from_db:
        try:
            return media.capture_saved_screenshots(config, PROJECT_ROOT / (args.media_dir or "media"),
                                                   args.threads, args.limit)
        except KeyboardInterrupt:
            print("\nДосъёмка прервана. Готовые скриншоты сохранены.")
            return 130

    records = []
    results = {}
    collection_done = Event()
    interrupted = Event()
    worker = None
    executor = ThreadPoolExecutor(max_workers=1)
    try:
        if args.enrich_descriptions and not args.no_db:
            worker = executor.submit(_enrich_descriptions, config, args.ai_limit,
                                     debug=args.ai_debug, collection_done=collection_done, interrupted=interrupted)
        for name in args.sources:
            try:
                results[name] = _collect(name, args, config, records)
            except Exception:
                if len(args.sources) == 1:
                    raise
                print(f"[{name}] Сбор прерван ошибкой. Подробности в журнале запуска.", flush=True)
                traceback.print_exc()
                results[name] = 3
    except KeyboardInterrupt:
        interrupted.set()
        print("\nСбор прерван. Уже собранные объявления будут сохранены.")
        return 130
    finally:
        collection_done.set()
        if worker is not None and not worker.done():
            print("[Сбор] Обход площадок завершён. Qwen закончит текущее задание; остальные останутся в очереди. "
                  "Ожидаю ответ модели (в пределах настроенного таймаута).", flush=True)
        executor.shutdown(wait=True)
        if args.export and (records or 0 in results.values()):
            with measurements.time("export"):
                export_records(records, args.export)
    if worker is not None:
        try:
            results["Qwen"] = worker.result()
        except Exception:
            traceback.print_exc()
            results["Qwen"] = 5
    if not args.no_db and any(name in args.sources for name in ("ru09", "cian")):
        results["Дедупликация"] = _deduplicate(config)
    if args.full and not args.no_db and not args.no_geocode:
        if os.getenv("REMA_GEOAPIFY_API_KEY", "").strip():
            results["Geoapify"] = _geocode(config, args.geocode_limit)
        else:
            print("[Geoapify] Ключ не задан. Геокодирование пропущено.")
    print("Результат:", ", ".join(f"{name}={code}" for name, code in results.items()))
    return max(results.values())


def _geocode(config, limit):
    from psycopg2 import Error
    from .geocoding import geocode_addresses
    try:
        return geocode_addresses(config, limit)
    except KeyboardInterrupt:
        print("\n[Геокодер] Запуск прерван. Готовые адреса сохранены.")
        return 130
    except (Error, ValueError) as error:
        print(f"[Геокодер] Остановлено: {error}")
        return 6


def _deduplicate(config, *, dry_run=False):
    from .deduplication import deduplicate
    from psycopg2 import Error
    try:
        deduplicate(config, dry_run=dry_run)
        return 0
    except (Error, ValueError) as error:
        print(f"[Дедупликация] Не завершена: {error}")
        return 7


def _enrich_descriptions(config, limit, *, debug=False, collection_done=None, interrupted=None):
    from psycopg2 import Error

    try:
        return process_queue(config, limit, debug=debug, collection_done=collection_done, interrupted=interrupted)
    except KeyboardInterrupt:
        print("\n[Qwen] Обработка прервана. Незавершённое задание осталось в очереди.")
        return 130
    except (Error, ValueError) as error:
        print(f"[Qwen] Обработка очереди остановлена: {error}")
        return 5


def _collect(name, args, config, records, *, candidates=None, reuse_media_for=()):
    start = time.time()
    source = SOURCES[name]
    print(f"REMA — {name} — {args.property_type} — {args.operation}")
    db = None
    if not args.no_db:
        print(f"[БД] {config['user']}@{config['host']}:{config['port']}/{config['database']}")
        try:
            with measurements.time("db_connect"):
                db = DbWriter(config, source_name=source.SOURCE_NAME)
        except UnicodeDecodeError:
            # psycopg2 на русской Windows не может прочитать текст ошибки сервера
            # (он в cp1251). Это почти всегда «ВАЖНО: … не прошёл проверку
            # подлинности (по паролю)» или «база данных … не существует».
            print("НЕ УДАЛОСЬ ПОДКЛЮЧИТЬСЯ К БД (текст ошибки сервера не читается).")
            print(f"  Подключение: {config['user']}@{config['host']}:{config['port']}"
                  f"/{config['database']}")
            print("  Вероятно, неверный пароль (REMA_DB_PASSWORD) или нет такой базы "
                  "(REMA_DB_NAME).")
            print(f'  Проверьте: psql -U {config["user"]} -h {config["host"]} '
                  f'-d {config["database"]} -c "select 1"')
            return 2
        except Exception as e:
            raw = str(e)
            try:
                raw = raw.encode("latin-1").decode("cp1251")
            except Exception:
                pass
            print("НЕ УДАЛОСЬ ПОДКЛЮЧИТЬСЯ К БД:", raw)
            print(f"  Подключение: {config['user']}@{config['host']}:{config['port']}"
                  f"/{config['database']}")
            print("Запустите с --no-db --export sample, чтобы собрать без БД.")
            return 2

    by_status = {}
    result = 0
    media_saved = media_existing = media_errors = 0
    refresh_jobs = []
    progress = None
    completed = False
    try:
        with ExitStack() as stack:
            audit_vat = stack.enter_context(collection_vat_audit(name, getattr(args, "log", None)))
            archive = None
            collect_media = name == "ru09" and (args.media or args.media_dir)
            if candidates is not None:
                listings = candidates
            else:
                progress = service_progress(PROJECT_ROOT, name, args, config)
                listings = source.collect(args, db, progress=progress) if progress else source.collect(args, db)
            if hasattr(listings, "close"):
                # При остановке закрываем браузер или отменяем задания очереди ru09.
                stack.callback(listings.close)
            for record in listings:
                page = record.pop("_screenshot_page", None)
                photos_only = record.pop("_avito_photos_only", False)
                if args.export:
                    records.append(record)
                status = record["check_status"]
                by_status[status] = by_status.get(status, 0) + 1
                audit_vat(record)
                capture_media = collect_media and status == STATUS_FOUND
                reuse_media = capture_media and record["external_id"] in reuse_media_for
                track_price = page is not None or photos_only or (capture_media and not reuse_media)
                price_version = None
                if db:
                    with measurements.time("db_save"):
                        if track_price:
                            price_version = db.save(record, track_price=True)
                        else:
                            db.save(record)
                if db and track_price:
                    if record.pop("_skip_media", False) or (record.get("price") is not None and price_version is None):
                        continue
                if page is not None or photos_only:
                    if name == "cian":
                        print(f"[cian] Карточка {sum(by_status.values())}, ID {record['external_id']}: сохраняю снимок и фото.", flush=True)
                    try:
                        folder = PROJECT_ROOT / (args.media_dir or "media")
                        if photos_only:
                            saved = media.capture_avito_photos(None, folder, record)
                        else:
                            saved = media.capture_browser_media(page, folder, name, record, price_version)
                        if saved:
                            media_saved += 1
                        else:
                            media_existing += 1
                        # БД приняла карточку, фото и снимок сохранены либо уже есть в архиве.
                        if progress and status == STATUS_FOUND and not record.get("cian_auth_required"):
                            progress.saved.add(record["external_id"])
                    except media.MediaError as error:
                        print(f"[{name}/медиа] {record['external_id']}: {error}")
                        media_errors += 1
                elif reuse_media:
                    media_existing += 1
                elif capture_media:
                    if getattr(args, 'refresh_media', False):
                        refresh_jobs.append((dict(record), price_version))
                        continue
                    try:
                        if archive is None:
                            collect_media = False  # Ошибку запуска браузера сообщаем один раз.
                            folder = PROJECT_ROOT / (args.media_dir or "media")
                            archive = stack.enter_context(media.open_archive(folder))
                            collect_media = True
                        with measurements.time("media"):
                            if archive.capture(record, price_version=price_version, refresh=getattr(args, 'refresh_media', False)):
                                media_saved += 1
                            else:
                                media_existing += 1
                    except media.MediaError as error:
                        print(f"[ru09/медиа] {record['external_id']}: {error}")
                        media_errors += 1
            if refresh_jobs:
                if db:
                    db.commit()
                media_saved, media_existing, media_errors = media.refresh_many(
                    PROJECT_ROOT / (args.media_dir or 'media'), refresh_jobs, getattr(args, 'media_workers', 3))
    except SourceError as error:
        print(f"[{name}] {error}")
        result = 3
        if not isinstance(error, SourcePaused):
            # Ошибка разметки или настроек не должна менять прежнюю точку продолжения.
            progress = None
    else:
        completed = True
    finally:
        if db:
            with measurements.time("db_close"):
                db.close()
            print(f"[{name}/БД] {db.stats}")
            if progress:
                progress.finish(paused=not completed)
    print(f"[{name}] {time.time() - start:.1f} сек. Статусы: {by_status}")
    if any(by_status.get(status) for status in (STATUS_FAILED, STATUS_MAYBE_REMOVED, STATUS_UNAVAILABLE)):
        result = 3
    if media_saved or media_existing or media_errors or (name == "ru09" and (args.media or args.media_dir)):
        print(f"[{name}/медиа] обновлено карточек {media_saved}, уже в архиве {media_existing}, ошибок {media_errors}")
    if media_errors and not result:
        result = 6
    return 4 if db and db.stats.get("errors") else result
