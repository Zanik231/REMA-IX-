"""Проверка справочника на сохранённых реальных карточках, без обращения к сети."""
from collections import Counter
from contextlib import redirect_stdout, redirect_stderr
import io
import json
from pathlib import Path
import sys
from urllib.parse import urlsplit, parse_qs

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'Parser'))
from rema_parser import cian_public, parsing
from rema_parser.export import db_export_row
from rema_parser.property_types import normalize_object_type
from rema_parser.records import STATUS_FOUND


def verify():
    audit = json.loads((ROOT / 'outputs/property-types-dry-run.json').read_text(encoding='utf-8'))
    examples, errors = [], []
    seen = Counter()
    for row in audit['changes']:
        if seen[row['source'], row['object_type']] >= 2:
            continue
        if row['source'] == 'Циан':
            filename = urlsplit(row['url']).path.strip('/').replace('/', '_') + '.html'
            path = ROOT / 'Parser/logs/cian-pages' / filename
        elif row['source'] == 'Ру09':
            ident = parse_qs(urlsplit(row['url']).query)['id'][0]
            path = ROOT / 'Parser/logs/manual_audit' / (ident + '.html')
        else:
            continue
        if not path.exists():
            continue
        try:
            with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                html = path.read_text(encoding='utf-8')
                if row['source'] == 'Циан':
                    rec = cian_public.detail(html, row['operation_kind'], url=row['url'])
                else:
                    rec = parsing.new_record(ident, row['operation_kind'])
                    rec.update(parsing.parse_detail_html(html), check_status=STATUS_FOUND)
                    rec = parsing.finalize(rec)
            raw = rec['object_type_raw']
            expected = normalize_object_type(raw, rec.get('object_view'))
            assert rec['object_type'] == expected
            assert db_export_row(rec)['object_type.name'] == expected
            examples.append({'source': row['source'], 'url': row['url'], 'snapshot': str(path.relative_to(ROOT)),
                             'raw': raw, 'normalized': expected, 'parser_export_match': True})
            seen[row['source'], row['object_type']] += 1
        except Exception as exc:
            errors.append({'url': row['url'], 'error': str(exc)})
    assert {'Циан', 'Ру09'} <= {row['source'] for row in examples}
    result = {'kind': 'saved_real_listing_snapshots', 'examples': examples, 'errors': errors,
              'not_found_in_available_snapshots': ['Бытовые услуги', 'Залы', 'Автосервис', 'Общепит']}
    output = ROOT / 'outputs/property-types-real-listings.json'
    output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps({'examples': len(examples), 'errors': len(errors), 'sources': sorted({row['source'] for row in examples})}, ensure_ascii=False))


if __name__ == '__main__':
    verify()
