"""Проверка REMA в одном снимке PostgreSQL. Отчёт не содержит сырых строк БД."""
import json
from pathlib import Path
import sys
from psycopg2 import sql


def audit(conn):
    if not conn.readonly:
        raise ValueError("Для аудита требуется соединение только для чтения")
    cur = conn.cursor()

    def rows(query, params=None):
        cur.execute(query, params)
        return cur.fetchall()

    def ident(name):
        return sql.Identifier(name).as_string(conn)

    rows("select set_config('statement_timeout','120s',true)")
    rows("select set_config('lock_timeout','3s',true)")
    db, timestamp, isolation = rows("select current_database(),now(),current_setting('transaction_isolation')")[0]
    if isolation not in ('repeatable read', 'serializable'):
        raise ValueError("Требуется стабильный снимок БД")
    result = dict(database=db, time=timestamp.isoformat(), tables=[], checks=[], links=[], sources=[], categories={})
    # Все пользовательские таблицы, включая архив миграций. Для служебных полей только агрегаты.
    for schema, table in rows("select schemaname,tablename from pg_tables where schemaname not in "
                              "('pg_catalog','information_schema') and schemaname not like 'pg_%' order by 1,2"):
        full = ident(schema) + "." + ident(table)
        columns = rows("""select column_name,data_type,is_nullable from information_schema.columns
                          where table_schema=%s and table_name=%s order by ordinal_position""", (schema, table))
        expr = ["count(*)"]
        for col, typ, _ in columns:
            x = ident(col)
            expr += [f"count({x})", f"count(distinct {x}::text)"]
            if typ in ("text", "character varying", "character"):
                expr += [f"count(*) filter(where {x} ~ '^[[:space:]]*$')",
                         f"count(*) filter(where {x} ~ '^[[:space:]]|[[:space:]]$')",
                         f"count(*) filter(where {x} ~* '^(null|none|nan|undefined|n/a)$' or position('�' in {x})>0)"]
            else:
                expr += ["0","0","0"]
            if typ in ("smallint","bigint","integer","numeric","double precision","real","date",
                       "timestamp with time zone","timestamp without time zone") and schema=="public" and table in (
                           "address","object_profile","market_supply","spec_building","spec_market_deal","price_history","object_rooms"):
                expr += [f"min({x})::text", f"max({x})::text"]
            else:
                expr += ["null","null"]
        values = rows("select "+",".join(expr)+" from "+full)[0]
        fields = [[name, typ, null, *values[1+i*7:8+i*7]] for i,(name,typ,null) in enumerate(columns)]
        result["tables"].append(dict(name=schema+"."+table, count=values[0], columns=fields))

    for name, child, parent, keys, refs in rows("""
        select c.conname,c.conrelid::regclass::text,c.confrelid::regclass::text,
        array(select attname from unnest(c.conkey) k join pg_attribute a on a.attrelid=c.conrelid and attnum=k),
        array(select attname from unnest(c.confkey) k join pg_attribute a on a.attrelid=c.confrelid and attnum=k)
        from pg_constraint c where contype='f' order by 2,1"""):
        condition = " AND ".join(f"b.{ident(y)}=a.{ident(x)}" for x,y in zip(keys,refs))
        required = " AND ".join(f"a.{ident(x)} is not null" for x in keys)
        n = rows(f"select count(*) from {child} a where {required} and not exists "
                 f"(select 1 from {parent} b where {condition})")[0][0]
        result["links"].append([name, child, parent, n])

    def check(group, title, query, unit="объявления"):
        ids = sorted(set(r[0] for r in rows(query)))
        result["checks"].append([group,title,unit,ids])

    for title, query in [
        ("Невалидные индексы","select indexrelid::regclass::text from pg_index where not indisvalid or not indisready"),
        ("Непроверенные ограничения","select conrelid::regclass::text||'.'||conname from pg_constraint where not convalidated"),
        ("Отключённые триггеры связей","select tgrelid::regclass::text||'.'||tgname from pg_trigger where tgisinternal and tgenabled='D'")]:
        check("Структура",title,query,"объекты БД")

    result["sources"] = rows("""select name,count(*),count(*) filter(where is_active),
        count(*) filter(where operation_kind='sale'),count(*) filter(where operation_kind='rent'),
        count(*) filter(where not exists(select 1 from price_history ph where ph.id_supply=m.id_supply))
        from market_supply m join source_platform using(id_source) group by name order by 1""")
    base = """select s.id_supply from market_supply s join object_profile o using(id_profile)
        join object_type t using(id_type) join object_view v using(id_view)
        join address a using(id_address) join settlement l using(id_settlement)
        left join spec_building b using(id_profile) left join spec_market_deal d using(id_supply)
        left join spec_land z using(id_profile) left join land_vri_types w using(id_vri)
        left join description_ai_job j using(id_supply) left join listing_address_review ar using(id_supply)
        left join lateral (select * from price_history where id_supply=s.id_supply
                           order by date_recording desc,id_history desc limit 1) h on true where """
    checks = {
        "Целостность": [
            ("Дубликат площадки и внешнего ID","(s.id_source,s.external_obj_id) in (select id_source,external_obj_id from market_supply group by 1,2 having count(*)>1)"),
            ("Нет записи сделки или характеристик","d.id_supply is null or b.id_profile is null"),
            ("Дата проверки раньше первой или в будущем","date_last<date_first or date_last>now()+interval '5 minutes'"),
            ("Активность противоречит дате снятия","s.is_active=(s.delisted_at is not null) or delisted_at>now() or delisted_at<date_first"),
            ("Активность противоречит проверке","(is_active and verification_status='removed_confirmed') or (not is_active and verification_status='found')"),
            ("Недопустимый вид сделки","operation_kind is null or operation_kind not in ('sale','rent')"),
            ("Внешний ID или URL нестандартны","external_obj_id !~ '^[0-9]+$' or link_url !~ '^https?://[^[:space:]]+$'"),
            ("Неположительная площадь","total_area<=0 or total_area::text in ('NaN','Infinity')"),
            ("Нулевая или отрицательная высота","ceiling_height<=0"),
            ("Неположительная мощность или предел int32","power_kwt<=0 or power_kwt=2147483647"),
            ("Год постройки более чем на 10 лет вперёд","building_year>extract(year from now())+10"),
            ("Нарушена парность или диапазон координат","(o.latitude is null)<>(o.longitude is null) or abs(o.latitude)>90 or abs(o.longitude)>180"),
            ("Координаты объекта 0, 0","o.latitude=0 and o.longitude=0"),
            ("Этаж выше этажности","s.floor_number>b.total_floors"),
            ("Отрицательное значение дохода, нагрузки или этажности","monthly_income<0 or floor_load<=0 or total_floors<=0"),
            ("Адрес с непарными координатами или вне диапазона","(a.latitude is null)<>(a.longitude is null) or abs(a.latitude)>90 or abs(a.longitude)>180"),
        ],
        "Проверить": [
            ("Нет цены","h.id_history is null"),
            ("Аренда без периода у последней цены","operation_kind='rent' and h.id_history is not null and rent_period is null"),
            ("Активная аренда без периода","s.is_active and operation_kind='rent' and h.id_history is not null and rent_period is null"),
            ("Необычный код гектара gectare","source_area_unit='gectare'"),
            ("Период аренды у продажи","operation_kind='sale' and (rent_period is not null or source_price_per_m2_rent_period is not null)"),
            ("Ставка отличается от расчёта более чем на 20% и 2 руб./м²", """price_basis='total' and total_area>0 and source_price_per_m2>0 and
                abs(source_price_per_m2 - price_amount/nullif(total_area,0) * case
                 when rent_period='month' and source_price_per_m2_rent_period='year' then 12
                 when rent_period='year' and source_price_per_m2_rent_period='month' then 1.0/12 else 1 end)
                > greatest(2,source_price_per_m2*0.2)"""),
            ("Публикация позже проверки более чем на сутки","date_publication>date_last+interval '1 day'"),
            ("Площадь здания или помещения от 100 тыс. м²","v.name='Коммерческая' and total_area>=100000"),
            ("Мощность более 5000 кВт","power_kwt>5000"),
            ("Нагрузка более 20 т/м²","floor_load>20"),
            ("Нагрузка совпала с мощностью","floor_load=power_kwt and power_kwt>0"),
            ("Нагрузка от ИИ без упоминания нагрузки в текущем описании","floor_load is not null and j.applied_values ? 'floor_load_t_m2' and coalesce(s.description_text,'') !~* 'нагрузк'"),
            ("Год от ИИ отсутствует в текущем описании","building_year is not null and j.applied_values ? 'building_year' and position(building_year::text in coalesce(s.description_text,''))=0"),
            ("Высота вне 1,5–15 м","ceiling_height>15 or ceiling_height<1.5"),
            ("Год постройки в будущем","building_year>extract(year from now())"),
            ("Нестандартная запись кадастрового номера","cadastral_number !~ '^[0-9]{2}:[0-9]{2}:[0-9]{6,7}:[0-9]+$'"),
            ("Существенное расхождение координат объекта и адреса","abs(o.latitude-a.latitude)>0.01 or abs(o.longitude-a.longitude)>0.02"),
            ("Несколько названий населённых пунктов в адресе","ar.status='ambiguous'"),
            ("Нет распознанных компонентов адреса","ar.status='invalid'"),
            ("ВРИ содержит признаки постороннего текста",r"w.name ~* '(доставка суши|квт|выход к р\.|:[ ]*[0-9]+:|соток|коммуникации|свет, вода|дачный сезон|удобный подъезд|кадастровой карте)'"),
            ("Сведения об участке у другого вида недвижимости","z.id_land is not null and v.name<>'Земля'"),
            ("Задание ИИ содержит некорректный год, мощность или высоту", r"""(j.applied_values->>'building_year' ~ '^[0-9]{4}$' and
              (j.applied_values->>'building_year')::numeric>extract(year from now())+10)
              or j.applied_values->>'power_kw' in ('0','2147483647') or j.applied_values->>'ceiling_height_m' in ('0','0.0')"""),
        ],
        "Заполнение": [
            ("Нет заголовка","nullif(trim(title),'') is null"),("Нет описания","nullif(trim(description_text),'') is null"),
            ("Нет координат объекта","o.latitude is null"),("Нет кадастрового номера","o.cadastral_number is null"),
            ("Нет результата адресной проверки","ar.id_supply is null"),
            ("Нет подтверждения улицы в ГАР","ar.gar_street_id is null"),
            ("Не определён тип объекта","t.name='Не указано'"),
            ("Нет данных о состоянии отделки","d.renovation_state is null and v.name='Коммерческая'"),
            ("Нет признака НДС","has_nds is null"),("Нет ВРИ для земли","v.name='Земля' and z.id_vri is null"),
            ("Ожидают обработки ИИ","j.id_supply is not null and j.completed_at is null"),
        ],
    }
    reviewed = rows("select to_regclass('current_listing_prices') is not null")[0][0]
    if reviewed:
        check("Проверить", "Цена 1 ₽ требует подтверждения",
              "select id_supply from current_listing_prices where price_status='unverified'")
        check("Целостность", "Условная цена попала в расчёты",
              "select id_supply from current_listing_prices where price_status in "
              "('auction_start','negotiable','on_request','unverified') "
              "and (price_amount is not null or source_price_per_m2 is not null)")
    else:
        checks["Проверить"].append(("Цена 1 рубль в последней версии","price_amount=1"))
    for group, rules in checks.items():
        for title, clause in rules:
            check(group, title, base+clause)
    for title, query, unit in [
        ("Цена или ставка неположительна","select id_history from price_history where price_amount<=0 or source_price_per_m2<=0 or price_amount::text='NaN'","id_history"),
        ("Ошибки единиц или периода цены","select id_history from price_history where price_basis is null or price_basis not in ('total','per_sqm') or (source_price_per_m2 is null and source_price_per_m2_rent_period is not null)","id_history"),
        ("Цена вне периода наблюдений","select id_history from price_history join market_supply using(id_supply) where date_recording<date_first or date_recording>date_last+interval '1 minute'","id_history"),
        ("Площадь комнаты больше объекта или неположительна","select id_room from object_rooms join object_profile using(id_profile) where area>total_area or area<=0","id_room"),
        ("Адрес с нулевой парой координат","select id_address from address where latitude=0 and longitude=0","id_address"),
        ("Объекты без объявления","select id_profile from object_profile o where not exists(select from market_supply where id_profile=o.id_profile)","id_profile"),
        ("Адреса без объекта","select id_address from address a where not exists(select from object_profile where id_address=a.id_address)","id_address"),
        ("Состояние отделки вне словаря","select id_supply from spec_market_deal where renovation_state not in ('в хорошем состоянии','в отличном состоянии','требуется ремонт','черновая отделка')","объявления"),
        ("Необъектный JSON или пустое задание ИИ","select id_supply from description_ai_job where jsonb_typeof(applied_values)<>'object' or cardinality(fields)=0","объявления"),
        ("Соседние равные цены в истории","select id_history from (select *,lag(price_amount) over(partition by id_supply order by date_recording,id_history) prev from price_history) p where prev=price_amount","id_history"),
        ("Полное повторение суммы, ставки и условий предыдущей цены","""select id_history from
           (select id_history,terms,lag(terms) over(partition by id_supply order by date_recording,id_history) prev from
           (select id_supply,id_history,date_recording,row(price_amount,price_basis,rent_period,source_price_per_m2,source_price_per_m2_rent_period) terms
           from price_history) a) b where terms is not distinct from prev""","id_history"),
        ("Повтор адресных компонентов без учёта координат","select id_address from (select id_address,count(*) over(partition by id_settlement,lower(street),lower(house_number),lower(microdistrict_or_zone)) n from address where street is not null and house_number is not null) x where n>1","id_address"),
        ("Группа объединения из одного объявления","select id_supply from market_supply where dedup_group_id in (select dedup_group_id from market_supply where dedup_group_id is not null group by 1 having count(*)<2)","объявления"),
        ("Разная запись ИЖС, ЛПХ или садоводства","select id_supply from market_supply join spec_land using(id_profile) join land_vri_types using(id_vri) where lower(trim(name)) in ('для ижс','под ижс','(ижс)','для индивидуального жилищного строительства','ижс (индивидуальное жилищное строительство).','для ведения личного подсобного хозяйства','для садоводства','ведение садоводства','для ведения садоводства','для ведения гражданами садоводства')","объявления"),
    ]:
        check("Сопоставление", title, query, unit)
    for table,field in [("listing_address_review","status"),("address","geocode_status"),("market_supply","source_area_unit"),
                        ("market_supply","verification_status"),("spec_market_deal","renovation_state"),("price_history","price_basis"),
                        ("price_history","rent_period"),("object_profile","object_form")]:
        result["categories"][table+"."+field]=rows(f"select {field},count(*) from {table} group by 1 order by 2 desc")
    for table, parent in [("region",""),("settlement","id_district_or_okrug,"),
                          ("district_or_okrug","id_region,"),("object_type","id_view,"),
                          ("land_vri_types",""),("wall_material",""),("type_seller",""),
                          ("renovation_types",""),("source_platform",""),("deal_types",""),("room_type","")]:
        pk = ident(next(t for t in result["tables"] if t["name"]=="public."+table)["columns"][0][0])
        check("Справочники", "Повторы с учётом регистра, пробелов и ё/е · "+table,
              f"""select id from (select {pk} id, count(*) over (partition by {parent}
                replace(lower(trim(regexp_replace(name,'[[:space:]]+',' ','g'))),'ё','е')) n from {table}) a where n>1""",
              "ID справочника")
    result["service"] = {}
    for table, condition in [
        ("subscriptions","ends_at<starts_at"),("auth_links","expires_at<created_at or used_at<created_at"),
        ("landscope_sessions","expires_at<created_at"),("users","updated_at<created_at or demo_exports_left<0 or paid_exports_left<0"),
        ("plans","price_rub<0 or duration_days<=0 or max_users<1 or max_devices_per_user<1"),
        ("payment_orders","amount_rub<0 or confirmed_at<created_at"),
        ("export_logs","rows_count<0"),("user_devices","revoked_at<created_at"),
        ("utm_links","clicks_count<0 or logins_count<0 or expires_at<created_at")]:
        if any(t["name"]=="public."+table for t in result["tables"]):
            result["service"][table]=rows("select count(*) from "+table+" where "+condition)[0][0]
    price_source = "reviewed_price_history" if reviewed else "price_history"
    result["metrics"] = rows(f"""select s.id_supply, sp.name, s.is_active, s.operation_kind,
         o.total_area::text, s.floor_number, b.total_floors, b.building_year, o.ceiling_height::text,
         b.power_kwt, b.floor_load::text, h.price_amount::text, h.price_basis, h.rent_period,
         h.source_price_per_m2::text, h.source_price_per_m2_rent_period
         from market_supply s join source_platform sp using(id_source) join object_profile o using(id_profile)
         left join spec_building b using(id_profile)
         left join lateral (select * from {price_source} where id_supply=s.id_supply
             order by date_recording desc,id_history desc limit 1) h on true order by 1""")
    cur.close()
    return result


if __name__ == "__main__":
    from contextlib import closing
    import psycopg2
    sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
    from rema_parser.settings import DB_CONFIG

    with closing(psycopg2.connect(**DB_CONFIG)) as conn:
        conn.set_session(readonly=True,isolation_level="REPEATABLE READ")
        snapshot = audit(conn)
    print(json.dumps(snapshot,ensure_ascii=False))
