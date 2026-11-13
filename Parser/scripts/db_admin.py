"""Создание базы, атомарное пересоздание таблиц и сводка."""
import argparse
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import psycopg2
from psycopg2 import sql
from rema_parser.settings import DB_CONFIG, PROJECT_ROOT


def initialize(config, recreate=False):
    schema = (PROJECT_ROOT / 'sql' / 'DB.sql').read_text(encoding='utf-8')
    conn = psycopg2.connect(**dict(config, database='postgres'))
    try:
        conn.autocommit = True
        with conn.cursor() as cur:
            cur.execute('SELECT 1 FROM pg_database WHERE datname=%s', (config['database'],))
            if cur.fetchone() is None:
                cur.execute(sql.SQL("CREATE DATABASE {} ENCODING 'UTF8' TEMPLATE template0")
                            .format(sql.Identifier(config['database'])))
                print('База создана:', config['database'])
    finally:
        conn.close()
    conn = psycopg2.connect(**config)
    try:
        conn.autocommit = True
        with conn.cursor() as cur:
            cur.execute("SELECT tablename FROM pg_tables WHERE schemaname='public'")
            if cur.fetchall() and not recreate:
                print('В базе уже есть таблицы. Данные сохранены; схема не загружалась.')
                print('Для новой схемы: scripts\\init.bat recreate (удаляет данные таблиц REMA).')
                return
            cur.execute(schema)
            print('Схема sql/DB.sql загружена. Справочники заполнены, объявлений нет.')
    finally:
        conn.close()


def summary(config):
    conn = psycopg2.connect(**config)
    try:
        with conn.cursor() as cur:
            cur.execute('SELECT count(*), count(*) FILTER (WHERE is_active), '
                        '(SELECT count(*) FROM price_history), max(date_last) FROM market_supply')
            total, active, prices, checked = cur.fetchone()
            print(f'Объявлений: {total}; активных: {active}; цен: {prices}; проверка: {checked}')
    finally:
        conn.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--recreate', action='store_true', help='удалить данные таблиц REMA и создать их заново')
    parser.add_argument('--summary', action='store_true')
    args = parser.parse_args()
    try:
        if args.summary:
            summary(DB_CONFIG)
        else:
            initialize(DB_CONFIG, args.recreate)
    except Exception as exc:
        print(f'Ошибка БД: {exc}', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
