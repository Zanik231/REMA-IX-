"""Аудит и транзакционная правка адресов и материалов стен в настроенной БД."""
import argparse
from collections import defaultdict
from datetime import datetime
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from rema_parser.geography import normalized_address
from rema_parser.materials import wall_material
from rema_parser.settings import DB_CONFIG

FIELDS = ("region", "settlement", "district_or_okrug", "street", "house_number", "microdistrict_or_zone")
ADDRESS = """SELECT a.id_address, r.id_region, d.id_district_or_okrug, st.id_settlement,
 r.name AS region, d.name AS district_or_okrug, st.name AS settlement,
 a.street, a.house_number, a.microdistrict_or_zone FROM address a
 JOIN settlement st USING(id_settlement) JOIN district_or_okrug d USING(id_district_or_okrug)
 JOIN region r USING(id_region) ORDER BY a.id_address"""
LINKS = """SELECT p.id_address, s.id_supply, src.name AS source, s.external_obj_id AS external_id
 FROM object_profile p LEFT JOIN market_supply s USING(id_profile)
 LEFT JOIN source_platform src USING(id_source) ORDER BY p.id_address, s.id_supply"""
DISTRICTS = """SELECT d.*, r.name AS region FROM district_or_okrug d JOIN region r USING(id_region)"""
SETTLEMENTS = """SELECT st.*, d.name AS district_or_okrug, r.name AS region FROM settlement st
 JOIN district_or_okrug d USING(id_district_or_okrug) JOIN region r USING(id_region)"""


def plan(addresses, links, districts, settlements, materials):
    changes, review = [], []
    moved_settlements = set()
    by_address = defaultdict(list)
    for link in links:
        by_address[link["id_address"]].append(link)
    for row in addresses:
        before = {k: row[k] for k in FIELDS}
        references = by_address[row["id_address"]]
        ids = [r["id_supply"] for r in references if r["id_supply"] is not None]
        variants = [normalized_address({**row, **link}) for link in references or [{}]]
        after = variants[0]
        if any(v != after for v in variants) or len(after.get("microdistrict_or_zone") or "") > 150:
            review.append(dict(id_address=row["id_address"], listings=ids, reason="конфликт адреса", before=before))
            continue
        for field in ("region", "district_or_okrug", "settlement"):
            after[field] = after.get(field) or "Не указан"
        if before != after:
            if (before["settlement"], before["district_or_okrug"]) != (after["settlement"], after["district_or_okrug"]):
                moved_settlements.add(row["id_settlement"])
            changes.append(dict(id_address=row["id_address"], id_region=row["id_region"],
                                listings=ids, before=before, after=after))
        if ids and (not after["street"] or after["settlement"] == "Не указан"):
            review.append(dict(id_address=row["id_address"], listings=ids,
                               reason="улица или населённый пункт не установлены", address=after))
    old_districts = [r["id_district_or_okrug"] for r in districts if
                     (normalized_address(dict(region=r["region"], district_or_okrug=r["name"]))
                      .get("district_or_okrug") or "Не указан") != r["name"]]
    old_settlements = [r["id_settlement"] for r in settlements if r["id_district_or_okrug"] in old_districts
                       or (normalized_address(dict(r, settlement=r["name"])).get("settlement")
                           or "Не указан") != r["name"]]
    return dict(addresses_checked=len(addresses), listings_checked=sum(r["id_supply"] is not None for r in links), changes=changes,
                old_districts=old_districts, old_settlements=sorted(moved_settlements.union(old_settlements)), review=review,
                materials=[dict(r, target=wall_material(r["name"])) for r in materials
                           if wall_material(r["name"]) != r["name"]])


def read_plan(cur):
    def fetch(query):
        cur.execute(query)
        return list(cur.fetchall())
    return plan(fetch(ADDRESS), fetch(LINKS), fetch(DISTRICTS), fetch(SETTLEMENTS),
                fetch("SELECT id_material, name FROM wall_material ORDER BY id_material"))


def apply(cur, result):
    from psycopg2.extras import execute_values
    cur.execute("""CREATE TEMP TABLE geo_fix(id_address bigint PRIMARY KEY, region text,
        settlement text, district text, street text, house text, zone text) ON COMMIT DROP;
        CREATE TEMP TABLE material_fix(id_material int PRIMARY KEY, target text) ON COMMIT DROP""")
    execute_values(cur, "INSERT INTO geo_fix VALUES %s", [
        (r["id_address"], *(r["after"][k] for k in FIELDS)) for r in result["changes"]])
    execute_values(cur, "INSERT INTO material_fix VALUES %s",
                   [(r["id_material"], r["target"]) for r in result["materials"]])
    cur.execute((ROOT / "sql/normalize_addresses.sql").read_text(encoding="utf-8"))
    cur.execute("""DELETE FROM settlement s WHERE id_settlement = ANY(%s)
        AND NOT EXISTS (SELECT FROM address a WHERE a.id_settlement=s.id_settlement)""",
        (result["old_settlements"],))
    cur.execute("""DELETE FROM district_or_okrug d WHERE id_district_or_okrug = ANY(%s)
        AND NOT EXISTS (SELECT FROM settlement s WHERE s.id_district_or_okrug=d.id_district_or_okrug)""",
        (result["old_districts"],))


def main():
    import psycopg2
    from psycopg2.extras import RealDictCursor
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument("--apply", action="store_true")
    args = args.parse_args()
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    outfile = ROOT / "backup" / f"address_audit_{stamp}.json"
    outfile.parent.mkdir(exist_ok=True)
    with psycopg2.connect(**DB_CONFIG) as conn, conn.cursor(cursor_factory=RealDictCursor) as cur:
        if args.apply:
            cur.execute("SET LOCAL lock_timeout='10s'")
            cur.execute("""LOCK TABLE address, settlement, district_or_okrug, region, spec_building,
                wall_material, object_profile, market_supply IN SHARE ROW EXCLUSIVE MODE""")
        else:
            cur.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        result = read_plan(cur)
        outfile.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        if args.apply:
            apply(cur, result)
            check = read_plan(cur)
            if (check["changes"] or check["materials"] or check["listings_checked"] != result["listings_checked"]
                    or check["addresses_checked"] != result["addresses_checked"]):
                raise RuntimeError("Контрольная проверка не пройдена. Транзакция будет отменена.")
    print("Применено." if args.apply else "Предварительная проверка.")
    print(f"Адресов проверено: {result['addresses_checked']}, изменений: {len(result['changes'])}. "
          f"Материалов для исправления: {len(result['materials'])}. Отчёт: {outfile}")


if __name__ == "__main__":
    main()

