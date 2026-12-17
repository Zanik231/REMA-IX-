"""Read-only verification of the parser VAT field on the configured database."""
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'Parser'))
import psycopg2
from psycopg2.extras import RealDictCursor
from rema_parser.settings import DB_CONFIG

with psycopg2.connect(**DB_CONFIG) as conn:
    conn.set_session(readonly=True)
    with conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute('''SELECT s.name AS source, count(*) AS total,
            count(*) FILTER (WHERE d.has_nds IS TRUE) AS included,
            count(*) FILTER (WHERE d.has_nds IS FALSE) AS excluded,
            count(*) FILTER (WHERE d.has_nds IS NULL) AS unknown
            FROM market_supply m JOIN source_platform s USING(id_source)
            LEFT JOIN LATERAL (SELECT has_nds FROM spec_market_deal
                WHERE id_supply=m.id_supply ORDER BY id_market_deal DESC LIMIT 1) d ON TRUE
            GROUP BY s.name ORDER BY s.name''')
        counts = [dict(row) for row in cur]
        cur.execute('''SELECT DISTINCT ON (s.name, d.has_nds)
            s.name AS source, m.link_url AS url, d.has_nds
            FROM market_supply m JOIN source_platform s USING(id_source)
            JOIN spec_market_deal d USING(id_supply)
            WHERE d.has_nds IS NOT NULL
            ORDER BY s.name, d.has_nds, m.id_supply''')
        examples = [dict(row) for row in cur]
report = {'counts': counts, 'examples': examples, 'readonly': True}
path = ROOT / 'outputs' / 'vat-database-verification.json'
path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
print(json.dumps(report, ensure_ascii=False))
