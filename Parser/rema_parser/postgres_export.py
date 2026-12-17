"""Отдельный согласованный экспорт PostgreSQL; существующие файлы не заменяются."""
import argparse
import csv
from datetime import date, datetime
from decimal import Decimal
import json
from pathlib import Path
import uuid

from .export import EXPORT_FIELDS, exclude_unverified_ruble, export_rows, export_xlsx_sheets
from .records import TOMSK_TIMEZONE
from .settings import DB_CONFIG, PROJECT_ROOT
from .property_types import normalize_object_type


LISTING_LABELS_RU = {
    'source_platform.name': 'Имя платформы',
    'market_supply.external_obj_id': 'ID объявления на платформе',
    'market_supply.link_url': 'Ссылка на объявление',
    'market_supply.title': 'Заголовок объявления',
    'market_supply.operation_kind': 'Вид операции',
    'market_supply.date_publication': 'Дата публикации',
    'market_supply.date_last': 'Дата последней проверки',
    'market_supply.verification_status': 'Статус проверки',
    'market_supply.source_area_unit': 'Единица площади в источнике',
    'market_supply.floor_number': 'Этаж',
    'market_supply.is_active': 'Объявление активно',
    'market_supply.delisted_at': 'Дата снятия объявления',
    'object_type.name': 'Тип объекта',
    'object_profile.total_area': 'Общая площадь, м²',
    'region.name': 'Регион',
    'district_or_okrug.name': 'Район или округ',
    'settlement.name': 'Населённый пункт',
    'address.street': 'Улица',
    'address.house_number': 'Номер дома',
    'address.latitude': 'Широта',
    'address.longitude': 'Долгота',
    'price_history.date_recording': 'Дата записи цены',
    'price_history.price_amount': 'Цена',
    'current_listing_prices.price_status': 'Статус цены',
    'current_listing_prices.auction_start_price': 'Начальная цена торгов, ₽',
    'price_history.price_basis': 'Основа цены',
    'price_history.rent_period': 'Период оплаты аренды',
    'price_history.source_price_per_m2': 'Цена за м² с сайта, ₽',
    'price_history.source_price_per_m2_rent_period': 'Период цены за м² с сайта',
    'wall_material.name': 'Материал стен',
    'spec_building.total_floors': 'Этажность здания',
    'spec_market_deal.renovation_state': 'Состояние отделки',
    'spec_market_deal.renovation_state_raw': 'Отделка — исходное значение',
    'spec_market_deal.has_nds': 'НДС включён в цену',
    'object_view.name': 'Вид недвижимости',
}


TABLES = (
    'market_supply', 'object_profile', 'address', 'settlement', 'district_or_okrug',
    'region', 'object_type', 'object_view', 'source_platform', 'seller_profile',
    'type_seller', 'spec_building', 'wall_material', 'spec_market_deal', 'deal_types',
    'renovation_types', 'price_history', 'object_rooms', 'room_type', 'spec_land',
    'land_vri_types',
)

# Одна строка на объявление. Таблицы 1:N остаются полностью в отдельных листах.
JOINS = (
    ('object_profile', 'object_profile.id_profile=market_supply.id_profile', None),
    ('address', 'address.id_address=object_profile.id_address', None),
    ('settlement', 'settlement.id_settlement=address.id_settlement', None),
    ('district_or_okrug', 'district_or_okrug.id_district_or_okrug=settlement.id_district_or_okrug', None),
    ('region', 'region.id_region=district_or_okrug.id_region', None),
    ('object_type', 'object_type.id_type=object_profile.id_type', None),
    ('object_view', 'object_view.id_view=object_type.id_view', None),
    ('source_platform', 'source_platform.id_source=market_supply.id_source', None),
    ('seller_profile', 'seller_profile.id_seller=market_supply.id_seller', None),
    ('type_seller', 'type_seller.id_type_seller=seller_profile.id_type_seller', None),
    ('spec_building', 'spec_building.id_profile=object_profile.id_profile', 'id_building'),
    ('wall_material', 'wall_material.id_material=spec_building.id_material', None),
    ('spec_market_deal', 'spec_market_deal.id_supply=market_supply.id_supply', 'id_market_deal'),
    ('deal_types', 'deal_types.id_deal_type=spec_market_deal.id_deal_type', None),
    ('renovation_types', 'renovation_types.id_renovation=spec_market_deal.id_renovation', None),
    ('price_history', 'price_history.id_supply=market_supply.id_supply', 'date_recording DESC NULLS LAST, id_history DESC'),
    ('spec_land', 'spec_land.id_profile=object_profile.id_profile', 'id_land'),
    ('land_vri_types', 'land_vri_types.id_vri=spec_land.id_vri', None),
)


def export_value(value):
    """Точные NUMERIC/даты — строки; JSON сохраняет NULL отдельно от пустой строки."""
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, memoryview):
        return value.hex()
    if isinstance(value, (list, tuple)):
        return [export_value(item) for item in value]
    if isinstance(value, dict):
        return {key: export_value(item) for key, item in value.items()}
    return value


def _read_table(cursor, query):
    cursor.execute(query)
    columns = [item.name for item in cursor.description]
    rows = [dict(zip(columns, map(export_value, row))) for row in cursor]
    return {'columns': columns, 'rows': rows}


def _read_objects(cursor, schema, columns):
    from psycopg2 import sql

    cursor.execute("SELECT to_regclass(format('%%I.current_listing_prices', %s::text)) IS NOT NULL", (schema,))
    reviewed = cursor.fetchone()[0]
    source_rate_types = {'source_price_per_m2': sql.SQL('numeric'),
                         'source_price_per_m2_rent_period': sql.SQL('text')}
    fields = sql.SQL(', ').join(
        (sql.SQL('(to_jsonb({})->>{})::{} AS {}').format(
            sql.Identifier(table), sql.Literal(column), source_rate_types[column],
            sql.Identifier(table + '.' + column))
         if table == 'price_history' and column in source_rate_types else
         sql.SQL('{}.{} AS {}').format(sql.Identifier(table), sql.Identifier(column),
                                      sql.Identifier(table + '.' + column)))
        for table, column in columns)
    joins = []
    if reviewed:
        fields += sql.SQL(', price_history.price_status AS "current_listing_prices.price_status", '
                          'price_history.auction_start_price AS "current_listing_prices.auction_start_price"')
    selected_tables = {table for table, _ in columns}
    for table, condition, order in JOINS:
        if table not in selected_tables:
            continue
        if reviewed and table == 'price_history':
            joins.append(sql.SQL('LEFT JOIN {}.current_listing_prices AS price_history ON {}').format(
                sql.Identifier(schema), sql.SQL(condition)))
        elif order:
            joins.append(sql.SQL('LEFT JOIN LATERAL (SELECT * FROM {}.{} WHERE {} '
                                 'ORDER BY {} LIMIT 1) AS {} ON TRUE').format(
                sql.Identifier(schema), sql.Identifier(table), sql.SQL(condition),
                sql.SQL(order), sql.Identifier(table)))
        else:
            joins.append(sql.SQL('LEFT JOIN {}.{} ON {}').format(
                sql.Identifier(schema), sql.Identifier(table), sql.SQL(condition)))
    result = _read_table(cursor, sql.SQL('SELECT {} FROM {}.market_supply {} '
                                      'ORDER BY market_supply.id_supply').format(
        fields, sql.Identifier(schema), sql.SQL(' ').join(joins)))
    if not reviewed:
        for row in result['rows']:
            exclude_unverified_ruble(row)
    return result


def read_listings(config, schema='public'):
    import psycopg2

    conn = psycopg2.connect(**config)
    try:
        conn.set_session(readonly=True)
        with conn.cursor() as cur:
            cur.execute("SET LOCAL TIME ZONE 'Asia/Tomsk'")
            columns = [tuple(field.split('.', 1)) for field in EXPORT_FIELDS]
            rows = _read_objects(cur, schema, columns)['rows']
        for row in rows:
            for field in ('region.name', 'district_or_okrug.name', 'settlement.name'):
                if row[field] == 'Не указан':
                    row[field] = None
            row['object_type.name'] = normalize_object_type(row['object_type.name'], row.get('object_view.name'))
            if row['object_type.name'] == 'Не указано':
                row['object_type.name'] = None
            for field in ('object_profile.total_area', 'price_history.price_amount',
                          'current_listing_prices.auction_start_price',
                          'price_history.source_price_per_m2', 'address.latitude', 'address.longitude'):
                if row.get(field) is not None:
                    number = Decimal(row[field])
                    if number.is_finite():
                        row[field] = float(number)
        return rows
    finally:
        conn.close()


def read_snapshot(config, schema='public'):
    import psycopg2
    from psycopg2 import sql

    conn = psycopg2.connect(**config)
    try:
        conn.set_session(isolation_level='REPEATABLE READ', readonly=True)
        with conn.cursor() as cur:
            cur.execute('SELECT current_database(), transaction_timestamp()')
            database, snapshot_at = cur.fetchone()
            cur.execute('SELECT table_name, column_name, data_type FROM information_schema.columns '
                        'WHERE table_schema=%s AND table_name=ANY(%s) ORDER BY table_name, ordinal_position',
                        (schema, list(TABLES)))
            columns, types = {}, {}
            for table, column, datatype in cur.fetchall():
                columns.setdefault(table, []).append(column)
                types[table + '.' + column] = datatype
            missing = set(TABLES) - columns.keys()
            if missing:
                raise ValueError('В схеме отсутствуют таблицы REMA: ' + ', '.join(sorted(missing)))
            tables = {}
            for table in TABLES:
                tables[table] = _read_table(cur, sql.SQL('SELECT * FROM {}.{} ORDER BY 1').format(
                    sql.Identifier(schema), sql.Identifier(table)))
            main_tables = ['market_supply', *(table for table, _, _ in JOINS)]
            object_columns = [(table, column) for table in main_tables for column in columns[table]]
            objects = _read_objects(cur, schema, object_columns)
            return {'metadata': {'database': database, 'schema': schema,
                                 'snapshot_at': snapshot_at.isoformat(), 'column_types': types},
                    'objects': objects, 'tables': tables}
    finally:
        conn.rollback()
        conn.close()


def write_snapshot(snapshot, output=None):
    # mkdir(exist_ok=False) защищает предыдущие выгрузки даже при явном имени.
    if output is None:
        stamp = datetime.now(TOMSK_TIMEZONE).strftime('%Y-%m-%d_%H-%M-%S')
        output = Path('postgresql') / (stamp + '_' + uuid.uuid4().hex[:8])
    output = Path(output)
    if not output.is_absolute():
        output = PROJECT_ROOT / 'exports' / output
    output.mkdir(parents=True, exist_ok=False)
    manifest = dict(snapshot['metadata'])
    manifest['row_counts'] = {name: len(table['rows']) for name, table in snapshot['tables'].items()}
    manifest['objects_count'] = len(snapshot['objects']['rows'])
    manifest['notes'] = ('objects: одна строка на объявление, последняя цена и первые строки характеристик. '
                         'Исходные таблицы содержат все строки, ID и полную историю. '
                         'NUMERIC и даты — строки; ID в XLSX — текст. JSON различает NULL и пустую строку.')
    with (output / 'database.json').open('x', encoding='utf-8') as stream:
        json.dump(snapshot, stream, ensure_ascii=False, indent=2)
    csv_dir = output / 'csv'
    csv_dir.mkdir()
    sheets = [('objects', snapshot['objects']), *snapshot['tables'].items()]
    for name, table in sheets:
        with (csv_dir / (name + '.csv')).open('x', encoding='utf-8-sig', newline='') as stream:
            writer = csv.DictWriter(stream, fieldnames=table['columns'], delimiter=';')
            writer.writeheader()
            writer.writerows(table['rows'])
    excel_sheets = [(name, table['columns'], table['rows']) for name, table in sheets]
    text_columns = {key for _, columns, _ in excel_sheets for key in columns
                    if key.split('.')[-1].startswith('id_') or key.split('.')[-1] == 'phone'}
    try:
        export_xlsx_sheets(excel_sheets, output / 'database.xlsx', text_columns=text_columns)
        manifest['xlsx'] = 'database.xlsx'
    except ValueError as error:
        # Все данные остаются в CSV/JSON даже за пределами возможностей Excel.
        manifest['xlsx'] = None
        manifest['xlsx_error'] = str(error)
        print('[XLSX]', error)
    with (output / 'manifest.json').open('x', encoding='utf-8') as stream:
        json.dump(manifest, stream, ensure_ascii=False, indent=2)
    return output


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--listings', action='store_true',
                      help='одна таблица объявлений с колонками обычной выгрузки')
    mode.add_argument('--listings-ru', action='store_true',
                      help='одна таблица объявлений с русскими названиями колонок')
    parser.add_argument('--output', help='папка полной выгрузки или префикс файлов выгрузки объявлений')
    parser.add_argument('--schema', default='public')
    parser.add_argument('--db-host')
    parser.add_argument('--db-port', type=int)
    parser.add_argument('--db', dest='database')
    parser.add_argument('--db-user')
    args = parser.parse_args()
    config = dict(DB_CONFIG)
    for name, value in (('host', args.db_host), ('port', args.db_port),
                        ('database', args.database), ('user', args.db_user)):
        if value is not None:
            config[name] = value
    try:
        if args.listings or args.listings_ru:
            rows = read_listings(config, args.schema)
            fields = list(rows[0]) if rows else EXPORT_FIELDS
            if args.listings_ru:
                statuses = {'listed': 'Указана', 'confirmed': 'Подтверждена', 'missing': 'Не указана',
                            'auction_start': 'Торги', 'unverified': 'Требует уточнения',
                            'on_request': 'По запросу', 'negotiable': 'Договорная'}
                key = 'current_listing_prices.price_status'
                for row in rows:
                    if key in row:
                        row[key] = statuses.get(row[key], row[key])
                export_rows(rows, args.output or 'postgresql_listings_ru/listings_ru',
                            labels=LISTING_LABELS_RU, fields=fields)
            else:
                export_rows(rows, args.output or 'postgresql_listings/listings', fields=fields)
            return 0
        snapshot = read_snapshot(config, args.schema)
        output = write_snapshot(snapshot, args.output)
    except Exception as error:
        print('Экспорт PostgreSQL не выполнен:', error)
        return 1
    print(f"[PostgreSQL] {len(snapshot['tables'])} таблиц, "
          f"{len(snapshot['objects']['rows'])} объявлений; {output}")
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
