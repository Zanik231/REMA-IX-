"""Проверить/применить нормализацию существующей БД с отчётом и резервной копией ссылок."""
import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from rema_parser.property_types import normalize_object_type
from rema_parser.settings import DB_CONFIG


def local_config():
    """Читаем только буквальные DB_* из локального BAT, не запускаем его."""
    config = dict(DB_CONFIG)
    keys = {'HOST': 'host', 'PORT': 'port', 'NAME': 'database', 'USER': 'user', 'PASSWORD': 'password'}
    for line in (ROOT / 'config/rema_config.bat').read_text(encoding='utf-8-sig').splitlines():
        command, _, assignment = line.strip().partition(' ')
        name, sep, value = assignment.strip().strip('"').partition('=')
        key = name.upper().removeprefix('DB_')
        if command.lower() == 'set' and sep and name.upper().startswith('DB_') and key in keys:
            if '%' in value:
                raise ValueError('Для DB_* нужны буквальные значения или переменные REMA_DB_* без --local-config')
            config[keys[key]] = value
    return config


SELECT = '''SELECT m.id_supply, p.id_profile, p.id_type, v.name AS object_view,
 t.name AS object_type, s.name AS source, m.link_url AS url, m.operation_kind, m.title
 FROM market_supply m JOIN object_profile p USING(id_profile)
 JOIN object_type t USING(id_type) JOIN object_view v USING(id_view)
 JOIN source_platform s USING(id_source) ORDER BY m.id_supply'''


def run(config, output, *, apply=False):
    import psycopg2
    from psycopg2.extras import RealDictCursor

    with psycopg2.connect(**config) as conn:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ')
            cur.execute(SELECT)
            before = [dict(row) for row in cur.fetchall()]
            cur.execute('SELECT * FROM object_type ORDER BY id_type')
            types_before = [dict(row) for row in cur.fetchall()]
            changes = [{**row, 'expected': normalize_object_type(row['object_type'], row['object_view'])}
                       for row in before if normalize_object_type(row['object_type'], row['object_view']) != row['object_type']]
            # Сохранить исходные id_type и справочник до любой записи в БД.
            report = {'checked_at': datetime.now(timezone.utc).isoformat(), 'applied': False,
                      'listings_checked': len(before), 'profiles_to_change': len({row['id_profile'] for row in changes}),
                      'listings_to_change': len(changes), 'changes': changes, 'types_before': types_before}
            output.parent.mkdir(parents=True, exist_ok=True)
            output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
            migration = (ROOT / 'sql/normalize_property_types.sql').read_text(encoding='utf-8')
            cur.execute(migration)
            cur.execute(SELECT)
            after = {row['id_supply']: dict(row) for row in cur.fetchall()}
            assert len(before) == len(after), 'Изменилось число объявлений'
            for row in before:
                saved = after[row['id_supply']]
                assert saved['id_profile'] == row['id_profile'], 'Изменился объект объявления'
                assert saved['object_type'] == normalize_object_type(row['object_type'], row['object_view']), row
            # Повторное применение не должно менять идентификаторы.
            cur.execute('DROP TABLE rema_type_mapping, rema_type_ids')
            cur.execute(migration)
            cur.execute(SELECT)
            assert {row['id_supply']: dict(row) for row in cur.fetchall()} == after, 'Миграция не идемпотентна'
            if apply:
                conn.commit()
            else:
                conn.rollback()
            report.update(applied=apply, verified=True, idempotent=True)
            output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps({key: value for key, value in report.items() if key not in ('changes', 'types_before')}, ensure_ascii=False))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--apply', action='store_true', help='Сохранить изменения; по умолчанию откат')
    parser.add_argument('--local-config', action='store_true')
    parser.add_argument('--output', type=Path, required=True, help='Новый файл отчёта и исходных ссылок')
    args = parser.parse_args()
    if args.output.exists():
        parser.error('Файл отчёта уже существует; выберите новое имя')
    run(local_config() if args.local_config else DB_CONFIG, args.output, apply=args.apply)
