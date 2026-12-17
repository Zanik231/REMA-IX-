"""Контрольный прогон 25 объявлений ru09 через PostgreSQL, медиа и очередь Qwen."""
import json
import sys
from argparse import ArgumentParser, Namespace
from contextlib import closing, contextmanager, redirect_stderr, redirect_stdout
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

import psycopg2
import requests
from psycopg2 import sql

from . import ru09
from .cli import _collect, _enrich_descriptions
from .description_ai import ollama_session, ollama_settings
from .export import export_records
from .postgres_export import read_snapshot, write_snapshot
from .qwen_sample import SAMPLE_SIZE, _candidates
from .records import STATUS_FOUND, TOMSK_TIMEZONE, SourceError, price_terms
from .settings import DB_CONFIG, PROJECT_ROOT


@contextmanager
def _isolated_schema():
    name = "rema_test_" + uuid4().hex
    schema = sql.Identifier(name)
    config = {**DB_CONFIG, "options": f"-c search_path={name}"}
    with closing(psycopg2.connect(**DB_CONFIG)) as admin, admin.cursor() as cur:
        admin.autocommit = True
        cur.execute(sql.SQL("CREATE SCHEMA {}").format(schema))
        try:
            with closing(psycopg2.connect(**config)) as setup, setup.cursor() as setup_cur:
                setup.autocommit = True
                setup_cur.execute((PROJECT_ROOT / "sql/DB.sql").read_text(encoding="utf-8"))
            yield config, name
        finally:
            cur.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(schema))


def _check_ollama():
    url, model, _ = ollama_settings()
    endpoint = url.rsplit("/", 1)[0] + "/tags"
    try:
        with ollama_session(url) as session:
            response = session.get(endpoint, timeout=5)
            response.raise_for_status()
            models = {item["name"] for item in response.json()["models"]}
    except (requests.RequestException, KeyError, TypeError) as error:
        raise ValueError(f"Ollama недоступна по адресу {endpoint}. Проверьте службу и REMA_OLLAMA_URL. "
                         f"Подробности: {error}") from error
    if model not in models and f"{model}:latest" not in models:
        raise ValueError(f"На {endpoint} нет модели {model}. Проверьте REMA_OLLAMA_MODEL.")


def _read_candidates(previous):
    if previous is None:
        return _candidates(lambda record: record["area_m2"] is not None and record.get("price") is not None)
    ids = json.loads((previous / "report.json").read_text(encoding="utf-8")).get("ids")
    if not isinstance(ids, list) or len(ids) != SAMPLE_SIZE or any(
            not isinstance(item, str) or not item.isascii() or not item.isdecimal() for item in ids
    ) or len(set(ids)) != SAMPLE_SIZE:
        raise ValueError("В исходном отчёте должны быть 25 уникальных ID ru09.")
    args = Namespace(ids=",".join(ids), operation="both", property_type="commercial",
                     no_details=False, threads=ru09.DETAIL_THREADS)
    return [record for record in ru09.collect(args, db=None)
            if record["check_status"] == STATUS_FOUND and record.get("area_m2") is not None
            and record.get("price") is not None]


def _reusable_media(previous, candidates):
    if previous is None:
        return set()
    media_dir = previous / "media" / "ru09"
    records = {record["external_id"]: record for record in candidates}
    reusable = set()
    for run in (previous, *sorted(previous.glob("retry_*"))):
        export = run / "before_qwen.json"
        if not export.is_file():
            continue
        for row in json.loads(export.read_text(encoding="utf-8")):
            external_id = row["market_supply.external_obj_id"]
            if external_id not in records or external_id in reusable:
                continue
            recorded_at = row["price_history.date_recording"]
            if not recorded_at or row["price_history.price_amount"] is None:
                continue
            previous_terms = {
                "operation_kind": row["market_supply.operation_kind"],
                "price": row["price_history.price_amount"],
                "price_basis": row["price_history.price_basis"],
                "rent_period": row["price_history.rent_period"],
                "source_price_per_m2": row["price_history.source_price_per_m2"],
                "source_price_per_m2_rent_period": row["price_history.source_price_per_m2_rent_period"],
            }
            if price_terms(previous_terms) != price_terms(records[external_id]):
                continue
            stamp = datetime.fromisoformat(recorded_at).astimezone(timezone.utc).strftime("%Y%m%d%H%M%S%f")
            folder = media_dir / external_id[-2:].zfill(2) / external_id
            latest = max((path.name for path in [*folder.glob("screenshot-price-*.png"),
                                                *(folder / 'history').glob("screenshot-price-*.png")] if path.is_file()),
                         default="")
            if (folder / "manifest.json").is_file() and (folder / 'screenshot.png').is_file() and latest.startswith(f"screenshot-price-{stamp}-"):
                reusable.add(external_id)
    return reusable


def _run(output, report, previous=None):
    _check_ollama()
    with _isolated_schema() as (config, schema):
        candidates = _read_candidates(previous)
        report["ids"] = [record["external_id"] for record in candidates]
        if len(candidates) != SAMPLE_SIZE:
            raise ValueError(f"Найдено подходящих объявлений: {len(candidates)} из {SAMPLE_SIZE}.")

        media_dir = (previous if previous is not None else output) / "media"
        reusable = _reusable_media(previous, candidates)
        report["screenshots_reused"] = len(reusable)
        args = Namespace(no_db=False, property_type="commercial", operation="both",
                         export=True, media=True, media_dir=media_dir)
        records = []
        report["collection_exit_code"] = _collect(
            "ru09", args, config, records, candidates=candidates, reuse_media_for=reusable)
        export_records(records, output / "before_qwen")
        report["qwen_exit_code"] = _enrich_descriptions(config, SAMPLE_SIZE, debug=True)
        if report["qwen_exit_code"] == 130:
            raise KeyboardInterrupt

        snapshot = read_snapshot(config, schema)
        write_snapshot(snapshot, output / "database")
        report["saved_listings"] = len(snapshot["objects"]["rows"])
        report["price_entries"] = len(snapshot["tables"]["price_history"]["rows"])
        report["screenshots"] = len({path.parent.name for path in media_dir.glob("ru09/*/*/screenshot.png")
                                    if path.parent.name in report["ids"]})
        report["photos"] = sum(1 for _ in media_dir.glob("ru09/*/*/photo-*.webp"))
        with closing(psycopg2.connect(**config)) as conn, conn.cursor() as cur:
            cur.execute("""
                SELECT s.external_obj_id, j.completed_at IS NOT NULL, j.model, j.applied_values
                FROM description_ai_job AS j JOIN market_supply AS s USING (id_supply)
                ORDER BY s.id_supply
            """)
            report["qwen"] = [
                {"id": external_id, "completed": completed, "model": model,
                 "applied_fields": sorted(applied)}
                for external_id, completed, model, applied in cur.fetchall()
            ]
        report["qwen_completed"] = sum(job["completed"] for job in report["qwen"])
        return (
            not report["collection_exit_code"] and not report["qwen_exit_code"]
            and all(report[field] == SAMPLE_SIZE for field in
                    ("saved_listings", "price_entries", "screenshots", "qwen_completed"))
            and (output / "database" / "database.xlsx").is_file()
        )


class _Log:
    def __init__(self, console, file):
        self.console = console
        self.file = file

    def write(self, message):
        self.console.write(message)
        return self.file.write(message)

    def flush(self):
        self.console.flush()
        self.file.flush()


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("resume", nargs="?", help="имя папки прогона внутри exports/test_runs")
    args = parser.parse_args()
    stamp = datetime.now(TOMSK_TIMEZONE).strftime("%Y%m%d_%H%M%S_%f")
    root = PROJECT_ROOT / "exports" / "test_runs"
    previous = None
    if args.resume:
        if Path(args.resume).name != args.resume or not args.resume.startswith(f"ru09_{SAMPLE_SIZE}_"):
            parser.error("Укажите имя исходной папки ru09_25_... без пути.")
        previous = root / args.resume
        if not (previous / "report.json").is_file():
            parser.error(f"Отчёт исходного прогона не найден в {previous}.")
    output = root / f"ru09_{SAMPLE_SIZE}_{stamp}" if previous is None else previous / f"retry_{stamp}"
    output.mkdir(parents=True)
    print(f"[Тест] {output}", flush=True)
    report = {"target": SAMPLE_SIZE, "success": False}
    exit_code = 1
    with (output / "run.log").open("w", encoding="utf-8", buffering=1) as log, \
            redirect_stdout(_Log(sys.stdout, log)), redirect_stderr(_Log(sys.stderr, log)):
        try:
            report["success"] = _run(output, report, previous)
            exit_code = 0 if report["success"] else 1
        except (OSError, psycopg2.Error, SourceError, ValueError) as error:
            report["error"] = str(error)
            print(f"[Тест] {error}", file=sys.stderr)
        except KeyboardInterrupt:
            report["error"] = "Тест прерван."
            exit_code = 130
        finally:
            (output / "report.json").write_text(
                json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"[Тест] {'Пройден' if report['success'] else 'Не пройден'}. Отчёт: {output / 'report.json'}")
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
