"""Обновить учебный пример из HTML-фикстуры, без сети и PostgreSQL.

Пример синтетический: это проверка формата, не реальное объявление.
Архивные выгрузки с неподтверждённым происхождением полей не используются.
"""
from datetime import datetime
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from rema_parser.export import export_records
from rema_parser.parsing import STATUS_FOUND, finalize, new_record, parse_detail_html
from rema_parser.settings import PROJECT_ROOT


def main():
    html = (PROJECT_ROOT / 'tests/fixtures/ru09_detail.html').read_text(encoding='utf-8')
    rec = new_record('example')
    rec.update(parse_detail_html(html))
    if rec.pop('page_state') != 'ok':
        raise ValueError('Учебная HTML-фикстура не распознана')
    rec['checked_at'] = datetime.fromisoformat('2026-11-01T12:00:00+07:00')
    rec['check_status'] = STATUS_FOUND
    export_records([finalize(rec)], PROJECT_ROOT / 'examples/sample')


if __name__ == '__main__':
    main()
