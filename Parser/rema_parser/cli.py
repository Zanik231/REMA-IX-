"""Аргументы командной строки и управление сбором."""
import argparse
import time

from . import avito, cian, ru09
from .settings import DB_CONFIG, PROJECT_ROOT
from .performance import measurements
from .database import DbWriter
from .description_ai import process_queue
from .export import export_records
from .records import SourceError

SOURCES = {"ru09": ru09, "avito": avito, "cian": cian}


def parse_args():
    ap = argparse.ArgumentParser(description="REMA: продажа и аренда коммерческой недвижимости")
    ap.add_argument("--source", choices=(*SOURCES, "all"), default="ru09",
                    help="площадка для сбора (по умолчанию ru09)")
    ap.add_argument("--operation", choices=("sale", "rent", "both"), default="both",
                    help="sale — продажа, rent — аренда, both — оба раздела (по умолчанию)")
    ap.add_argument("--pages", type=int, default=ru09.PAGES_RU09, help="макс. страниц каждого раздела")
    ap.add_argument("--limit", type=int, default=None, help="не больше N объявлений из каждого раздела")
    ap.add_argument("--ids", default=None, help="только эти ID через запятую (отладка)")
    ap.add_argument("--no-details", action="store_true",
                    help="устарело: отдельные поля доступны только на детальных страницах")
    ap.add_argument("--no-db", action="store_true", help="не писать в БД")
    ai = ap.add_mutually_exclusive_group()
    ai.add_argument("--enrich-descriptions", action="store_true",
                    help="после сбора обработать очередь новых описаний через Ollama")
    ai.add_argument("--ai-only", action="store_true",
                    help="обработать очередь новых описаний без сбора с площадок")
    ap.add_argument("--ai-limit", type=int, help="максимум заданий Qwen за запуск")
    ap.add_argument("--ai-debug", action="store_true", help="показывать ход обработки очереди Qwen")
    ap.add_argument("--export", default=None, metavar="PREFIX",
                    help="сохранить CSV, JSON и XLSX в exports/ (или по абсолютному пути)")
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
    args = ap.parse_args()
    if args.ids and args.source != "ru09":
        ap.error("--ids поддерживается только с --source ru09")
    if args.ai_only and args.no_db:
        ap.error("--ai-only требует подключения к БД")
    for option in ("pages", "limit", "ai_limit"):
        value = getattr(args, option)
        if value is not None and value < 1:
            ap.error(f"--{option.replace('_', '-')} должен быть больше нуля")
    return args


def main():
    args = parse_args()
    measurements.reset(enabled=args.profile is not None)
    try:
        return _main(args)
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

    if args.ai_only:
        return _enrich_descriptions(config, args.ai_limit, debug=args.ai_debug)

    sources = SOURCES if args.source == "all" else (args.source,)
    records = []
    results = {}
    try:
        for name in sources:
            results[name] = _collect(name, args, config, records)
    except KeyboardInterrupt:
        print("\nСбор прерван. Уже собранные объявления будут сохранены.")
        return 130
    finally:
        if args.export and (records or 0 in results.values()):
            with measurements.time("export"):
                export_records(records, args.export)
    print("Результат:", ", ".join(f"{name}={code}" for name, code in results.items()))
    if args.enrich_descriptions and not args.no_db and any(code != 2 for code in results.values()):
        if _enrich_descriptions(config, args.ai_limit, debug=args.ai_debug) == 130:
            return 130
    return max(results.values())


def _enrich_descriptions(config, limit, *, debug=False):
    from psycopg2 import Error

    try:
        return process_queue(config, limit, debug=debug)
    except KeyboardInterrupt:
        print("\n[Qwen] Обработка прервана. Незавершённое задание осталось в очереди.")
        return 130
    except (Error, ValueError) as error:
        print(f"[Qwen] Обработка очереди остановлена: {error}")
        return 5


def _collect(name, args, config, records):
    start = time.time()
    source = SOURCES[name]
    print(f"REMA — {name} — коммерческая недвижимость — {args.operation}")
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
    try:
        for record in source.collect(args, db):
            if args.export:
                records.append(record)
            status = record["check_status"]
            by_status[status] = by_status.get(status, 0) + 1
            if db:
                with measurements.time("db_save"):
                    db.save(record)
    except SourceError as error:
        print(f"[{name}] {error}")
        result = 3
    finally:
        if db:
            with measurements.time("db_close"):
                db.close()
            print(f"[{name}/БД] {db.stats}")
    print(f"[{name}] {time.time() - start:.1f} сек. Статусы: {by_status}")
    return 4 if db and db.stats.get("errors") else result
