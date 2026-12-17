"""Загрузка распакованного регионального каталога XML ГАР в PostgreSQL."""
import argparse
from pathlib import Path
import sys
import xml.etree.ElementTree as ET

import psycopg2
from psycopg2.extras import execute_values

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from rema_parser.settings import DB_CONFIG


def rows(path):
    events = ET.iterparse(path, events=("start", "end"))
    _, root = next(events)
    for event, elem in events:
        if event == "end" and elem is not root:
            yield elem.attrib
            root.clear()


def load(cur, folder):
    objects, = folder.glob("AS_ADDR_OBJ_[0-9]*.XML")
    hierarchy, = folder.glob("AS_ADM_HIERARCHY_[0-9]*.XML")
    parents = {int(r["OBJECTID"]): r.get("PARENTOBJID") for r in rows(hierarchy) if r.get("ISACTIVE") == "1"}
    cur.execute("CREATE TEMP TABLE incoming (LIKE gar_object) ON COMMIT DROP")
    execute_values(cur, "INSERT INTO incoming VALUES %s", (
        (int(r["OBJECTID"]), r["OBJECTGUID"], parents[int(r["OBJECTID"])], int(r["LEVEL"]), r["NAME"], r["TYPENAME"])
        for r in rows(objects) if r.get("ISACTIVE") == r.get("ISACTUAL") == "1" and int(r["OBJECTID"]) in parents
    ), page_size=5000)
    cur.execute("INSERT INTO gar_object SELECT * FROM incoming ON CONFLICT (object_id) DO UPDATE SET "
                "parent_id=excluded.parent_id, level=excluded.level, name=excluded.name, type_name=excluded.type_name")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    folder = parser.parse_args().folder
    with psycopg2.connect(**DB_CONFIG) as conn, conn.cursor() as cur:
        cur.execute((Path(__file__).resolve().parents[1] / "sql/add_address_review.sql").read_text(encoding="utf-8"))
        load(cur, folder)
