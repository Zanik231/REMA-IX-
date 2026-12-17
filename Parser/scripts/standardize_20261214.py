"""Разовая миграция REMA от 14.12.2026. По умолчанию моделирует и откатывает изменения."""
from collections import Counter, defaultdict
from decimal import Decimal, ROUND_HALF_UP
import hashlib
import json

from rema_parser.description_ai import checked_fact, LAND_FIELDS
from rema_parser.materials import wall_material
from rema_parser.quality import cadastral_number, land_use
from rema_parser.standards import key, room_name, deal_name, finish_material, SALE


def ensure(predicate, message):
    if not predicate:
        raise RuntimeError(message)


def checksum(cur):
    class Stream:
        def __init__(self):
            self.digest = hashlib.sha256()
        def write(self, data):
            self.digest.update(data)
    stream = Stream()
    cur.copy_expert("COPY (SELECT * FROM public.price_history ORDER BY id_history) TO STDOUT WITH (FORMAT binary)", stream)
    cur.execute("SELECT count(*) FROM price_history")
    return cur.fetchone()[0], stream.digest.hexdigest()


def migrate(db, approval=None):
    cur = db.cursor()

    def rows(query, params=None):
        cur.execute(query, params)
        return cur.fetchall()

    def one(query):
        return rows(query)[0][0]

    cur.execute("SET LOCAL search_path=pg_catalog,public")
    cur.execute("SET LOCAL lock_timeout='3s'")
    cur.execute("SET LOCAL statement_timeout='60s'")
    tables = dict(address="id_address",object_profile="id_profile",market_supply="id_supply",
                  spec_building="id_building",spec_market_deal="id_market_deal",spec_land="id_land",
                  object_rooms="id_room",description_ai_job="id_supply",wall_material="id_material",
                  renovation_types="id_renovation",deal_types="id_deal_type",room_type="id_room_type",
                  land_vri_types="id_vri")
    cur.execute("LOCK TABLE price_history IN SHARE MODE NOWAIT")
    cur.execute("LOCK TABLE "+",".join(tables)+" IN SHARE ROW EXCLUSIVE MODE NOWAIT")
    ensure(one("select current_database()")=="land_plots_db","Wrong target")
    ensure(one("select count(*)=5867 and count(distinct id_profile)=5867 from market_supply"),"Unexpected listing snapshot")
    ensure(not one("select to_regclass('rema_migration.quality_20261214')"),"Already applied")
    before=checksum(cur)
    ensure(before[0]==8065,"History changed since backup")
    cur.execute("""CREATE TABLE rema_migration.quality_20261214 (
        relation_name text, row_key bigint, old_row jsonb not null, new_row jsonb,
        PRIMARY KEY(relation_name,row_key))""")
    cur.execute("REVOKE ALL ON rema_migration.quality_20261214 FROM PUBLIC")
    for table, pk in tables.items():
        fields = {"market_supply":"id_supply,id_profile,source_area_unit,floor_number",
                  "description_ai_job":"id_supply,applied_values"}.get(table,"*")
        cur.execute(f"create temp table prev_{table} on commit drop as select {fields} from {table}")
    tally=Counter()
    # Заведомо ошибочные факты модели исключаются и из кэша, чтобы они не вернулись при сборе.
    def update(table, column, value, pk):
        cur.execute(f"UPDATE {table} SET {column}=%s WHERE {tables[table]}=%s AND {column} IS DISTINCT FROM %s",
                    (value,pk,value))
        tally[table+"."+column]+=cur.rowcount

    def execute(title, sql):
        cur.execute(sql)
        tally[title]+=cur.rowcount

    execute("hectares","update market_supply set source_area_unit='hectare' where source_area_unit='gectare'")
    execute("zero_pins","update object_profile set latitude=null,longitude=null where latitude=0 and longitude=0")
    execute("zero_addresses","update address set latitude=null,longitude=null where latitude=0 and longitude=0")
    for pk, old in rows("select id_profile,cadastral_number from object_profile where cadastral_number is not null"):
        new=cadastral_number(old)
        if old!=new:
            update("object_profile","cadastral_number",new,pk)
            tally["cadastre_formatted" if new else "cadastre_ambiguous"]+=1

    # Связанные с другими видами объектов характеристики участков найдены только в выводе модели.
    execute("misclassified_land","""delete from spec_land z using object_profile o,object_type t,market_supply m,description_ai_job j
        where z.id_profile=o.id_profile and t.id_type=o.id_type and t.id_view<>3 and m.id_profile=o.id_profile
        and m.id_supply=j.id_supply and j.applied_values ?| array['land_vri','land_fenced','land_relief','land_road_access','land_communications']""")
    execute("oversized_rooms","""delete from object_rooms r using object_profile o,market_supply m,description_ai_job j
        where o.id_profile=r.id_profile and r.area>o.total_area and m.id_profile=o.id_profile
        and j.id_supply=m.id_supply and j.applied_values?'rooms'""")

    # Не используем догадки о цене, сроке аренды и площади объекта.
    data=rows("""select m.id_supply,m.id_profile,m.operation_kind,m.description_text,m.floor_number,
        b.id_building,b.total_floors,b.building_year,b.power_kwt,b.floor_load,o.ceiling_height,
        o.total_area,t.id_view,d.id_market_deal,dt.name,j.applied_values
        from market_supply m join object_profile o using(id_profile) join object_type t using(id_type)
        join spec_building b using(id_profile) join spec_market_deal d using(id_supply)
        join deal_types dt using(id_deal_type) left join description_ai_job j using(id_supply)""")
    ensure(len(data)==5867,"Expected one row per listing")
    for sid,pid,op,text,floor,bid,total,year,power,load,height,area,view,did,deal,original in data:
        ai=dict(original or {})
        text=text or ""
        if height is not None and height<=0:
            update("object_profile","ceiling_height",None,pid)
        if floor is not None and total is not None and floor>total:
            if ai.get("floors_total")==total and ai.get("floor")!=floor:
                update("spec_building","total_floors",None,bid)
                ai.pop("floors_total")
            elif ai.get("floor")==floor and ai.get("floors_total")!=total:
                update("market_supply","floor_number",None,sid)
                ai.pop("floor")
            else:
                raise RuntimeError("Ambiguous conflicting floors")
        for field,column,v in (("power_kw","power_kwt",power),("building_year","building_year",year),
                               ("floor_load_t_m2","floor_load",load)):
            value=ai.get(field)
            invalid=(v is not None and (v<=0 or (field=="building_year" and v>2036)
                                         or (field=="power_kw" and v==2147483647)))
            if value is not None and checked_fact(field,value,text) is None:
                # Только совпадающие с ответом модели поля. Не затираем иное значение площадки.
                same=v is not None and Decimal(str(value)).quantize(Decimal("0.01"),rounding=ROUND_HALF_UP)==v
                unsupported=(field=="floor_load_t_m2" or (text and str(value) not in text))
                if same and unsupported:
                    invalid=True
                if invalid or unsupported or not same:
                    ai.pop(field)
            if invalid:
                update("spec_building",column,None,bid)
        if deal_name(deal,op) is None and ai.get("deal_type")==deal:
            update("spec_market_deal","id_deal_type",1,did)
            ai.pop("deal_type")
        if "ceiling_height_m" in ai and not 0<ai["ceiling_height_m"]<100:
            ai.pop("ceiling_height_m")
        if ai.get("floor") is not None and total and ai["floor"]>total:
            ai.pop("floor")
        if ai.get("floors_total") and floor is not None and ai["floors_total"]<floor:
            ai.pop("floors_total")
        if view!=3:
            for field in LAND_FIELDS:
                ai.pop(field,None)
        for field,canonical in (("land_vri",land_use),("wall_material",lambda x:wall_material(x,strict=True)),
                                 ("deal_type",lambda x:deal_name(x,op)),("finish_type",finish_material),
                                 ("cadastral_number",cadastral_number)):
            if field in ai:
                formatted=canonical(ai[field])
                if formatted:
                    ai[field]=formatted
                else:
                    ai.pop(field)
        if "rooms" in ai:
            valid=[]
            for room in ai["rooms"]:
                name=room_name(room["name"])
                if name and 0<Decimal(str(room["area"]))<=area:
                    valid.append(dict(room,name=name))
            if valid:
                ai["rooms"]=valid
            else:
                ai.pop("rooms")
        if original and ai!=original:
            remove=list(original.keys()-ai.keys())
            add={k:v for k,v in ai.items() if original.get(k)!=v}
            cur.execute("update description_ai_job set applied_values=(applied_values-%s::text[])||%s::jsonb where id_supply=%s",
                        (remove,json.dumps(add,ensure_ascii=False),sid))
            tally["ai_cache"]+=1

    # Переиспользуем существующие ID. Не объединяем разные юридические виды сделок.
    for ref,child,func in (
          ("wall_material","spec_building",lambda x:wall_material(x,strict=True)),
          ("land_vri_types","spec_land",land_use),("renovation_types","spec_market_deal",finish_material),
          ("deal_types","spec_market_deal",lambda x:deal_name(x,None)),("room_type","object_rooms",room_name)):
        pk=tables[ref]
        groups=defaultdict(list)
        for rid,name in rows(f"select {pk},name from {ref} order by {pk}"):
            target=func(name)
            if target:
                groups[key(target)].append((rid,name,target))
            else:
                if child=="object_rooms":
                    cur.execute("""delete from object_rooms r using market_supply m,prev_description_ai_job j
                        where r.id_profile=m.id_profile and j.id_supply=m.id_supply and j.applied_values?'rooms'
                        and r.id_room_type=%s""",(rid,))
                else:
                    cur.execute(f"update {child} set {pk}=null where {pk}=%s",(rid,))
                tally[ref+".excluded"]+=cur.rowcount
                cur.execute(f"delete from {ref} where {pk}=%s",(rid,))
                tally[ref+".invalid_labels"]+=1
        for group in groups.values():
            keep,_,target=min(group,key=lambda item:(item[1]!=item[2],item[0]))
            for rid,name,_ in group:
                if rid==keep:
                    continue
                cur.execute(f"update {child} set {pk}=%s where {pk}=%s",(keep,rid))
                tally[ref+".moved"]+=cur.rowcount
                cur.execute(f"delete from {ref} where {pk}=%s",(rid,))
                tally[ref+".merged"]+=1
            update(ref,"name",target,keep)

    for table,pk in tables.items():
        fields = {"market_supply":"id_supply,id_profile,source_area_unit,floor_number",
                  "description_ai_job":"id_supply,applied_values"}.get(table,"*")
        cur.execute(f"""insert into rema_migration.quality_20261214
            select %s, b.{pk},to_jsonb(b), case when a.{pk} is not null then to_jsonb(a) end
            from prev_{table} b left join (select {fields} from {table}) a using({pk})
            where to_jsonb(a) is distinct from to_jsonb(b)""",(table,))
    after=checksum(cur)
    ensure(before==after,"Price history changed")
    ensure(one("select count(*)=5867 and count(distinct id_profile)=5867 from market_supply"),"Listing lost")
    ensure(one("select count(*)=5867 from object_profile"),"Profile lost")
    ensure(one("select count(*)=0 from object_rooms join object_profile using(id_profile) where area>total_area"),"Room area")
    ensure(one("""select count(*)=0 from market_supply join spec_building using(id_profile) join object_profile using(id_profile)
        where building_year>2036 or floor_load<=0 or power_kwt<=0 or power_kwt>=2147483647 or ceiling_height<=0 or
        floor_number>total_floors or (latitude=0 and longitude=0) or source_area_unit='gectare'"""),"Physical consistency")
    ensure(one("select count(*)=0 from spec_land join object_profile using(id_profile) join object_type using(id_type) where id_view<>3"),"Unexpected land records")
    cur.execute("SET CONSTRAINTS ALL IMMEDIATE")
    archive=rows("""select relation_name,count(*),count(*) filter(where new_row is null)
         from rema_migration.quality_20261214 group by 1 order by 1""")
    signature=one("""select encode(sha256(convert_to(string_agg(to_jsonb(x)::text,chr(10)
        order by relation_name,row_key),'UTF8')),'hex') from rema_migration.quality_20261214 x""")
    result={"changes":dict(tally),"archive":archive,"signature":signature,"price_before":before,"price_after":after}
    if approval:
        ensure(signature==approval,"Different change set, aborting")
        db.commit()
    else:
        db.rollback()
    return result
