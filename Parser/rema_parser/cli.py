"""Аргументы командной строки и управление сбором."""
import argparse
import os
import time
import traceback
from contextlib import ExitStack
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from pathlib import Path

from . import avito, cian, media, recovery, ru09
from .collection_output import collection_output, detail
from .collection_quality import CollectionQuality
from .photo_queue import retry_photos
from .collection_progress import RecentCian, RecentRu09, collection_scope, service_progress
from .log_retention import cleanup_logs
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
    ap.add_argument("--ru09-recheck-hours", type=int, default=os.getenv("REMA_RU09_RECHECK_HOURS", "4"),
                    help="срок повторной проверки ru09 в службе, 0–24 ч (0 — проверять каждый раз)")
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
                    help="сопоставить сохранённые объявления всех трёх площадок без сбора")
    ap.add_argument("--dedup-dry-run", action="store_true",
                    help="показать число совпадений на трёх площадках без изменения связей")
    ap.add_argument("--no-db", action="store_true", help="не писать в БД")
    ai = ap.add_mutually_exclusive_group()
    ai.add_argument("--enrich-descriptions", action="store_true",
                    help="обрабатывать очередь через Ollama параллельно со сбором")
    ai.add_argument("--ai-only", action="store_true",
                    help="обработать очередь новых описаний без сбора с площадок")
    ai.add_argument("--no-enrich-descriptions", action="store_true", help="сбор без фоновой обработки Qwen")
    ap.add_argument("--screenshots-from-db", action="store_true",
                    help="доснять сохранённые объявления ru09 из PostgreSQL")
    ap.add_argument("--retry-photos", action="store_true",
                    help="обработать очередь фото без сбора и БД (все площадки, до 20 карточек на каждую)")
    ap.add_argument("--geocode-only", action="store_true",
                    help="заполнить координаты адресов через Geoapify без сбора объявлений")
    ap.add_argument("--geocode-limit", type=int, default=100,
                    help="максимум адресов для геокодирования за запуск (по умолчанию 100)")
    ap.add_argument("--ai-limit", type=int, help="максимум заданий Qwen за запуск")
    ap.add_argument("--ai-debug", action="store_true", help="показывать ход обработки очереди Qwen")
    ap.add_argument("--log", metavar="FILE", help="записывать подробный журнал сбора в файл")
    ap.add_argument("--market-report", action="store_true", help="обновить карту и отчёт из БД без сбора")
    special = ap.add_mutually_exclusive_group()
    special.add_argument("--apply-reviews", metavar="JSON", help="записать выгруженные решения оператора в БД")
    special.add_argument("--undo-review", type=int, metavar="ID", help="отменить последнее решение по его номеру")
    special.add_argument("--vision-only", action="store_true", help="анализ локальных фото через REMA_VISION_MODEL")
    ap.add_argument("--vision-limit", type=int, default=3, help="сколько карточек с фото анализировать за проход")
    ap.add_argument("--audit-media", action="store_true",
                    help="с --market-report проверить весь архив без ограничения числа фотографий")
    ap.add_argument("--verbose", action="store_true", help="показывать в консоли подробный прогресс и сводку НДС")
    ap.add_argument("--export", default=None, metavar="PREFIX",
                    help="сохранить CSV, JSON и XLSX в exports/ (или по абсолютному пути)")
    ap.add_argument("--media", action="store_true", help="сохранить скриншоты живых карточек и до 10 фото для RU09")
    ap.add_argument("--refresh-media", action="store_true", help="переснять медиа ru09 с сохранением прежних версий в history")
    ap.add_argument("--media-workers", type=int, default=3, help="браузеров пересъёмки ru09 (по умолчанию 3, максимум 4)")
    ap.add_argument("--media-dir", metavar="DIR", help="папка для скриншотов и медиа (по умолчанию media/)")
    ap.add_argument("--no-removal-check", action="store_true",
                    help="не проверять объявления, пропавшие из выдачи")
    ap.add_argument("--removal-limit", type=int,
                    help="проверки пропавших на площадку (обычно 10%%, от 5 до 30, 0 отключает)")
    ap.add_argument("--cian-recheck-hours", type=int, default=os.getenv("REMA_CIAN_RECHECK_HOURS", "4"),
                    help="пропустить один повтор неизменных карточек Циана в службе (0–24 ч, 0 отключает)")
    ap.add_argument("--log-retention-days", type=int, default=os.getenv("REMA_LOG_RETENTION_DAYS", "90"),
                    help="сколько дней хранить завершённые журналы службы (0 отключает очистку)")
    ap.add_argument("--preview-log-cleanup", action="store_true",
                    help="показать устаревшие журналы без удаления и сбора")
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
    if not 1<=args.vision_limit<=100 or (args.undo_review is not None and args.undo_review<1):
        ap.error("Проверьте лимит фотоанализа (1–100) и номер решения")
    if args.vision_only or args.apply_reviews or args.undo_review:
        if args.market_report:
            ap.error("Выберите только один режим")
        args.market_report = True
    if args.audit_media and not args.market_report:
        ap.error("--audit-media применяется вместе с --market-report")
    if args.market_report and (args.full or args.service or args.no_db or args.source or args.pages is not None
            or args.limit or args.ids or args.export or args.retry_photos or args.preview_log_cleanup
            or args.ai_only or args.geocode_only or args.screenshots_from_db or args.deduplicate_only
            or args.dedup_dry_run or args.avito_json or args.cian_html_dir or args.ru09_html_dir or args.no_details):
        ap.error("--market-report запускается отдельно от сбора и требует БД")
    if not 0 <= args.cian_recheck_hours <= 24:
        ap.error("--cian-recheck-hours должен быть от 0 до 24")
    if args.removal_limit is not None and not 0 <= args.removal_limit <= 100:
        ap.error("--removal-limit должен быть от 0 до 100")
    if not 0 <= args.log_retention_days <= 36500:
        ap.error("--log-retention-days должен быть от 0 до 36500")
    if args.preview_log_cleanup and (args.service or args.full or args.retry_photos or args.deduplicate_only
                                     or args.dedup_dry_run or args.ai_only or args.geocode_only or args.export):
        ap.error("--preview-log-cleanup запускается отдельно от сбора и обработки данных")
    if args.retry_photos:
        if (args.full or args.service or args.ai_only or args.geocode_only or args.deduplicate_only
                or args.dedup_dry_run or args.screenshots_from_db or args.ids or args.export or args.refresh_media
                or args.avito_json or args.cian_html_dir or args.ru09_html_dir or args.no_details):
            ap.error("--retry-photos запускается отдельно от сбора и импорта")
        args.source = args.source or "all"
        args.no_db = True
    if not 0 <= args.ru09_recheck_hours <= 24:
        ap.error("--ru09-recheck-hours должен быть от 0 до 24")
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
        def run(request):
            if request:
                opts = recovery.configure(argparse.Namespace(**vars(args)), request)
                opts.log = None
                return _run_once(opts)
            return _run_once(args)
        return run_service(run, args.interval_minutes, recovery_root=PROJECT_ROOT)
    return _run_once(args)


def _run_once(options):
    args = argparse.Namespace(**vars(options))
    logs = PROJECT_ROOT / (os.getenv("REMA_LOG_DIR") or "logs")
    retrying = getattr(args, "recovery", False)
    if args.preview_log_cleanup:
        cleanup_logs(logs, args.log_retention_days, dry_run=True)
        return 0
    if not args.log and (args.full or os.getenv("REMA_AUTO_LOG") == "1"):
        kind = "recovery" if retrying else "collect"
        args.log = str(logs / f"{kind}_{now_dt():%Y-%m-%d_%H-%M-%S_%f}.log")
    with ExitStack() as stack:
        logfile = None
        if args.log:
            log_path = PROJECT_ROOT / args.log
            args.log = str(log_path)
            log_path.parent.mkdir(parents=True, exist_ok=True)
            logfile = stack.enter_context(log_path.open("a", encoding="utf-8", buffering=1))
        if logfile or args.verbose:
            stack.enter_context(collection_output(logfile, verbose=args.verbose))
        if args.log:
            print(f"[REMA] Журнал: {log_path}", flush=True)
        if not (args.market_report or args.ai_only or args.geocode_only or args.deduplicate_only or args.no_details):
            try:
                stack.enter_context(reserve_sources(logs, args.sources))
            except CollectionBusy as error:
                print(f"[REMA] {error}")
                return 8
        if retrying:
            print("[REMA] Повтор площадок по расписанию.", flush=True)
        elif args.full:
            if args.service and args.log_retention_days:
                cleanup_logs(logs, args.log_retention_days)
            print(f"[REMA] Полный сбор. Страниц на раздел: {args.pages or 'до конца выдачи'}. "
                  f"Режим: {'без окон' if args.headless else 'с окнами'}. "
                  f"Qwen: {'включён' if args.enrich_descriptions else 'выключен'}.", flush=True)
        measurements.reset(enabled=args.profile is not None or args.service)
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
            if getattr(args,"collection_plan",None):
                args.collection_plan.finish(interrupted=True)
            if args.service and args.log:
                try:
                    measurements.summary(Path(args.log).parent/"market"/"timings.json")
                except OSError:
                    print("[Замеры] Не удалось сохранить длительность этапов.")
            if args.profile is not None:
                path = PROJECT_ROOT / args.profile
                measurements.write(path)
            measurements.enabled = False


def _main(args):
    if args.retry_photos:
        results = {name: _retry_photos(args, name, scan=True) for name in args.sources}
        print("Результат:", ", ".join(f"{name}={code}" for name, code in results.items()))
        return max(results.values())
    if args.no_details:
        print("--no-details больше не поддерживается: для чтения отдельных полей нужны детальные страницы.")
        return 2
    config = DB_CONFIG.copy()
    for key, value in (("database", args.db), ("password", args.db_password),
                       ("user", args.db_user), ("host", args.db_host), ("port", args.db_port)):
        if value is not None:
            config[key] = value

    if args.apply_reviews or args.undo_review:
        from .market_review import apply
        try:
            decisions = apply(config,args.apply_reviews,args.undo_review)
        except Exception as error:
            reason = str(error) if isinstance(error,ValueError) else type(error).__name__
            print(f"[Решения] Изменения не записаны. {reason}")
            return 6
        print("[Решения] Записаны решения " + ", ".join(map(str,decisions)))
    if args.vision_only:
        from .vision import process
        if not os.getenv("REMA_VISION_MODEL","").strip():
            print("Задайте REMA_VISION_MODEL для анализа фотографий.")
            return 2
        if process(config,PROJECT_ROOT/(args.media_dir or "media"),args.vision_limit):
            return 5
    if args.market_report:
        return _market(config, PROJECT_ROOT / (os.getenv("REMA_LOG_DIR") or "logs"),
                       media_dir=PROJECT_ROOT/(args.media_dir or "media"), audit_limit=0 if args.audit_media else 1200)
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
    args.market_status = {}
    args.source_writes = {}
    plan = args.collection_plan = None
    replay_result = {}
    if (args.full and not args.no_db and args.log and args.pages is None and not args.limit and not args.ids
            and not getattr(args,"recovery",False)):
        from .collection_plan import Plan
        from .page_replay import replay
        folder = Path(args.log).parent/"market"
        plan = args.collection_plan = Plan(folder,args,config)
        try:
            with measurements.time("page_replay"):
                replay_result = replay(folder)
        except (OSError,ValueError,TypeError):
            print("[Разметка] Не удалось проверить сохранённые примеры.")
    attempted = False
    collection_done = Event()
    interrupted = Event()
    worker = None
    budget = None
    if plan and args.service:
        from .collection_resources import allocate
        budget = allocate(args,folder)
    executor = ThreadPoolExecutor(max_workers=2)
    try:
        if budget and budget.background and args.media:
            from .archive_audit import prefetch
            executor.submit(prefetch, PROJECT_ROOT/(args.media_dir or "media"),
                            folder/"media-audit.json",budget.background,collection_done)
        if args.enrich_descriptions and not args.no_db and not (budget and budget.defer_ai):
            worker = executor.submit(_enrich_descriptions, config, args.ai_limit,
                                     debug=args.ai_debug, collection_done=collection_done, interrupted=interrupted)
        for name in (plan.order if plan else args.sources):
            if plan:
                plan.begin(name)
            try:
                if (name == "cian" and getattr(args, "recovery", False)
                        and not recovery.login_ready(PROJECT_ROOT, args.cian_cookies)):
                    results[name] = 0
                    continue
                if getattr(args, "recovery", False) and not recovery.dns_available(PROJECT_ROOT, name):
                    results[name] = 3
                    continue
                attempted = True
                with measurements.time("collection_"+name):
                    results[name] = _collect(name, args, config, records)
            except Exception:
                if len(args.sources) == 1:
                    raise
                print(f"[{name}] Сбор прерван ошибкой. Подробности в журнале запуска.", flush=True)
                traceback.print_exc()
                results[name] = 3
            finally:
                if plan:
                    issue = args.market_status.get(name,"")
                    plan.end(name,results.get(name)==0 and not issue,issue)
                if args.service and args.log and args.full and not args.no_db:
                    from .market_health import record_updates
                    record_updates(Path(args.log).parent/"market",name,results.get(name),
                                   args.market_status.get(name,""),args.source_writes.get(name))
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
    if budget and budget.defer_ai and args.enrich_descriptions and attempted:
        # После сбора ограничиваем запуск одной задачей, остальные в очереди.
        try:
            results["Qwen"] = _enrich_descriptions(config, 1, debug=args.ai_debug)
        except Exception:
            traceback.print_exc()
            results["Qwen"] = 5
    if worker is not None:
        try:
            results["Qwen"] = worker.result()
        except Exception:
            traceback.print_exc()
            results["Qwen"] = 5
    if not args.no_db and attempted:
        with measurements.time("deduplication"):
            results["Дедупликация"] = _deduplicate(config)
    if args.full and not args.no_db and not args.no_geocode:
        if args.market_status:
            from .local_geo import complete
            try:
                with measurements.time("local_addresses"):
                    count = complete(config)
                print(f"[Адреса] Координаты подтверждены по справочнику и совпадению дома — {count}.")
            except Exception as error:
                print(f"[Адреса] Локальная сверка не завершена ({type(error).__name__}).")
                results["Адреса"] = 6
        if os.getenv("REMA_GEOAPIFY_API_KEY", "").strip():
            with measurements.time("geocode"):
                results["Geoapify"] = _geocode(config, args.geocode_limit)
        else:
            print("[Geoapify] Ключ не задан. Геокодирование пропущено.")
        if args.market_status:
            from . import cadastre
            try:
                with measurements.time("cadastre"):
                    pins = cadastre.complete(config)
                print(f"[Кадастр] Справочник {pins['csv']}, подтверждены в базе {pins['confirmed']}, "
                      f"конфликтов {pins['conflicts']}, некорректных записей {pins['invalid']}.")
            except Exception as error:
                print(f"[Кадастр] Сверка не завершена ({type(error).__name__}). Проверьте REMA_CADASTRE_CSV.")
                results["Кадастр"] = 6
    if args.market_status and args.log and not getattr(args, "recovery", False):
        if os.getenv("REMA_VISION_MODEL","").strip():
            from .vision import process
            with measurements.time("vision"):
                results["Фотоанализ"] = process(config,PROJECT_ROOT/(args.media_dir or "media"),args.vision_limit)
        notices = []
        if replay_result.get("regressions"):
            notices.append(f"проверить разбор сохранённых примеров · расхождений {replay_result['regressions']}")
        for key, code in results.items():
            label = SOURCES[key].SOURCE_NAME if key in SOURCES else key
            if args.market_status.get(key):
                notices.append(f"{label} · {args.market_status[key]}")
            elif code:
                notices.append(f"{label} · проверьте журнал")
        if (args.service and os.getenv("REMA_SERVICE_ROOT") and os.getenv("REMA_DAILY_BACKUP","1") != "0"
                and config == DB_CONFIG):
            phase = "проверка записи и переименования в каталоге"
            try:
                from .verified_backup import daily, service_directory
                with measurements.time("backup_restore"):
                    destination = service_directory(PROJECT_ROOT)
                    phase = "создание или проверка дампа"
                    saved = daily(config, destination)
                print(f"[Копия] Восстановление проверено за {saved['day']}. Объявлений {saved['listings']}.")
            except Exception as error:
                notices.append(f"проверьте резервное копирование ({type(error).__name__})")
                stage = str(error) if type(error) is RuntimeError else type(error).__name__
                if isinstance(error, PermissionError):
                    code = getattr(error,"winerror",None) or error.errno
                    print(f"[Копия] Отказ доступа (код {code}), этап — {phase}. Проверьте права службы на папку копий и утилиты PostgreSQL. Можно задать REMA_BACKUP_DIR.")
                else:
                    print(f"[Копия] Проверка не завершена ({stage}). Проверьте REMA_PG_BIN и место.")
        with measurements.time("market_report"):
            _market(config, Path(args.log).parent, notices, media_dir=PROJECT_ROOT/(args.media_dir or "media"),
                    schedule=True, audit_limit=budget.foreground if budget else 1200)
    if plan:
        plan.finish()
        args.collection_plan = None
    print("Результат:", ", ".join(f"{name}={code}" for name, code in results.items()))
    return max(results.values())


def _market(config, logs, notices=(), **options):
    from .market import generate
    try:
        generate(config, logs / "market", notices, **options)
        return 0
    except Exception as error:
        print(f"[Рынок] Отчёт не обновлён ({type(error).__name__}). Проверьте доступ к БД и каталогу отчётов.")
        return 6
    finally:
        try:
            from .market_health import refresh
            refresh(config, logs / "market", notices, media_dir=options.get("media_dir"))
        except Exception as error:
            print(f"[Состояние] Диагностика недоступна ({type(error).__name__}).")


def _retry_photos(args, source, *, scan=False, exclude=()):
    try:
        return retry_photos(PROJECT_ROOT / (args.media_dir or "media"), PROJECT_ROOT, source,
                            (args.limit or 20) if scan else 10, scan=scan, exclude=exclude)
    except OSError as error:
        print(f"[{source}/фото] Ошибка чтения очереди: {error}")
        return 6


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
        with measurements.time("qwen"):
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
    live = bool(db and args.full and args.pages is None and not args.limit and not args.ids and candidates is None)
    quality = CollectionQuality(name, root=PROJECT_ROOT, scope=collection_scope(name, args, config) if live else None)
    args = argparse.Namespace(**vars(args))
    args.coverage = quality if live else None
    plan = getattr(args,"collection_plan",None) if live else None
    args.catalog_signals = args.page_samples = None
    if plan:
        from .collection_plan import Signals
        from .page_replay import Samples
        args.catalog_signals = Signals(plan.folder/(name+"-signals.json"),plan.scopes[name])
        args.page_samples = Samples(plan.folder,name)
    args.cian_recent = None
    offline = paused = False
    attention = ""
    network_failures = 0
    result = 0
    media_saved = media_existing = media_errors = 0
    media_failed_ids = set()
    refresh_jobs = []
    progress = None
    recent = None
    completed = False
    try:
        with ExitStack() as stack:
            audit_vat = stack.enter_context(collection_vat_audit(name, getattr(args, "log", None)))
            archive = None
            collect_media = name == "ru09" and (args.media or args.media_dir)
            if candidates is not None:
                listings = candidates
            elif (name == "ru09" and args.service and args.full and db and collect_media
                  and args.ru09_recheck_hours and not args.ids and not args.limit and args.pages is None
                  and not args.export and not args.refresh_media and not args.no_removal_check):
                recent = RecentRu09(PROJECT_ROOT, args, config)
                args.ru09_cache = recent
                listings = source.collect(args, db, recent=recent.take())
            else:
                progress = service_progress(PROJECT_ROOT, name, args, config)
                if (name == "cian" and live and progress and args.cian_recheck_hours
                        and not args.refresh_media and not args.no_removal_check):
                    args.cian_recent = RecentCian(PROJECT_ROOT, args, config)
                listings = source.collect(args, db, progress=progress) if progress else source.collect(args, db)
            if hasattr(listings, "close"):
                # При остановке закрываем браузер или отменяем задания очереди ru09.
                stack.callback(listings.close)
            for record in listings:
                if plan:
                    plan.progress(record)
                page = record.pop("_screenshot_page", None)
                photos_only = record.pop("_avito_photos_only", False)
                if args.export:
                    records.append(record)
                status = record["check_status"]
                by_status[status] = by_status.get(status, 0) + 1
                audit_vat(record)
                if status in (STATUS_FAILED, STATUS_MAYBE_REMOVED) and recovery.network_failure(record.get("notes")):
                    offline = True
                    network_failures += 1
                else:
                    network_failures = 0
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
                quality.observe(record, getattr(db, "previous_values", None))
                if (args.catalog_signals and status==STATUS_FOUND and not record.get("_skip_media")
                        and not record.get("cian_auth_required") and not record.get("archive_snapshot")):
                    args.catalog_signals.confirm(record["external_id"])
                if network_failures >= 3 and live and args.service:
                    raise SourcePaused("Три сетевые ошибки подряд. Проверка площадки прервана.")
                skip_media = db and track_price and (
                    record.pop("_skip_media", False) or (record.get("price") is not None and price_version is None))
                if not skip_media and (page is not None or photos_only):
                    if page is not None and name in ("avito", "cian"):
                        number = sum(by_status.values())
                        detail(f"[{name}] Карточка {number}, ID {record['external_id']}: сохраняю снимок и фото.",
                               show=number == 1 or number % 10 == 0)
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
                            progress.mark_saved(record["external_id"])
                            if args.cian_recent and record.get("area_m2") and (record.get("price") or 0) > 1:
                                args.cian_recent.confirm(record["external_id"])
                    except media.MediaError as error:
                        print(f"[{name}/медиа] {record['external_id']}: {error}")
                        media_failed_ids.add(record["external_id"])
                        media_errors += 1
                elif reuse_media:
                    media_existing += 1
                elif capture_media and not skip_media:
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
                            if recent and record.get("area_m2") and record.get("price") is not None:
                                recent.saved.add(record["external_id"])
                    except media.MediaError as error:
                        print(f"[ru09/медиа] {record['external_id']}: {error}")
                        media_failed_ids.add(record["external_id"])
                        media_errors += 1
                # Последняя запись партии может быть отклонена или остаться без фото.
                if progress and db.pending == 0:
                    progress.checkpoint()
            if refresh_jobs:
                if db:
                    db.commit()
                media_saved, media_existing, media_errors = media.refresh_many(
                    PROJECT_ROOT / (args.media_dir or 'media'), refresh_jobs, getattr(args, 'media_workers', 3))
    except SourceError as error:
        paused = isinstance(error, SourcePaused)
        offline = offline or recovery.network_failure(error)
        if name == "cian" and ("cookie" in str(error).lower() or "для гостей" in str(error)):
            attention = "обновите вход в разделе «Доступ к сайтам»"
        elif name == "cian" and paused and "HTTP 429" in str(error):
            if "Уменьшенная порция" in str(error):
                attention = "плановая пауза · уменьшенная порция после HTTP 429"
            else:
                attention = ("плановая пауза · " if error.planned else "") + "ограничение частоты (HTTP 429)"
        elif paused and error.planned:
            attention = "плановая пауза"
        elif offline:
            attention = "нет соединения"
        elif paused:
            attention = "проверка доступа, см. журнал"
        elif any(fragment in str(error).casefold() for fragment in
                 ("разметк", "заголовок карточки", "не найдены ссылки", "не найдено объявлений",
                  "не распознан", "отсутствует площадь", "счётчик")):
            quality.layout.append("изменились или отсутствуют обязательные блоки страницы")
        if isinstance(error, SourcePaused) and error.planned:
            print(f"[{name}/пауза] {error}")
        else:
            print(f"[{name}] {error}")
            result = 3
        if not paused and not offline:
            # При ошибке разметки оставляем последнюю подтверждённую партию.
            progress = None
    except Exception:
        # После сбоя commit повторный commit при закрытии может уже быть пустым.
        progress = None
        raise
    else:
        completed = True
    finally:
        if db:
            with measurements.time("db_close"):
                db.close()
            print(f"[{name}/БД] {db.stats}")
            if args.catalog_signals and not db.stats.get("errors"):
                args.catalog_signals.finish()
            reasons = getattr(db, "skip_reasons", None)
            if isinstance(reasons, dict) and reasons:
                print(f"[{name}/пропуски] " + ", ".join(f"{key} — {n}" for key, n in reasons.items()))
            if progress:
                progress.finish(paused=not completed)
            if recent and completed and not db.stats.get("errors"):
                recent.finish()
            if args.cian_recent and completed and not db.stats.get("errors"):
                args.cian_recent.finish()
    if live and args.service:
        recovery.record_result(PROJECT_ROOT, name, offline=offline, paused=paused)
        if name == "cian" and attention.startswith("обновите вход"):
            recovery.wait_for_login(PROJECT_ROOT, args.cian_cookies)
        elif name == "cian" and completed:
            from .cian_cookies import expiry_notice
            attention = expiry_notice(args.cian_cookies)
            try:
                (PROJECT_ROOT / "logs/cian-login-wait.json").unlink(missing_ok=True)
            except OSError:
                print("[cian] Не удалось убрать отметку ожидания входа.")
    print(f"[{name}] {time.time() - start:.1f} сек. Статусы: {by_status}")
    if any(by_status.get(status) for status in (STATUS_FAILED, STATUS_MAYBE_REMOVED, STATUS_UNAVAILABLE)):
        result = 3
    try:
        partial = bool((progress and progress.skipped) or (recent and recent.previous)
                       or (args.cian_recent and args.cian_recent.deferred))
        if args.page_samples:
            for (kind,op,field),count in args.page_samples.failures.items():
                quality.broken_fields.append(dict(section=kind+"/"+op,field=field,failures=count))
                if count>=3:
                    quality.layout.append(f"{kind}/{op} · поле {field} · ошибок {count}")
        quality.finish(PROJECT_ROOT, getattr(args, "log", None),
                       completed=bool(completed and not result and not (db and db.stats.get("errors"))),
                       live=live, partial=partial)
    except OSError as error:
        print(f"[{name}/качество] Ошибка записи отчёта: {error}")
    if live and hasattr(args, "market_status"):
        if db and hasattr(args,"source_writes"):
            skips = getattr(db,"skip_reasons",None)
            args.source_writes[name] = dict(db.stats, partial=partial,
                missing_area=skips.get("нет площади",0) if isinstance(skips,dict) else 0)
        issues = quality.layout_alerts()
        args.market_status[name] = " · ".join(filter(None, (attention, *issues)))
        if attention:
            print(f"[{name}/внимание] {attention}")
    if media_saved or media_existing or media_errors or (name == "ru09" and (args.media or args.media_dir)):
        print(f"[{name}/медиа] обновлено карточек {media_saved}, уже в архиве {media_existing}, ошибок {media_errors}")
    if (completed and not result and args.service and args.full and db and not db.stats.get("errors")
            and not args.refresh_media):
        result = _retry_photos(args, name, exclude=media_failed_ids)
    if media_errors and not result:
        result = 6
    return 4 if db and db.stats.get("errors") else result
