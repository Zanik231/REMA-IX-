"""Запись в PostgreSQL по sql/DB.sql."""
from datetime import date, datetime

from .description_ai import FIELDS, enqueue, ensure_queue, is_blank
from .records import (
    DB_COMMIT_EVERY,
    DEAL_UNKNOWN,
    RU09_SOURCE,
    STATUS_DB_CODE,
    STATUS_FAILED,
    STATUS_FOUND,
    STATUS_MAYBE_REMOVED,
    STATUS_REMOVED,
    STATUS_UNAVAILABLE,
    VIEW_COMMERCIAL,
    TYPE_UNKNOWN,
    area_unit_code,
    clip,
)

class ListingReferences:
    """Справочники и общие записи, используемые парсером и обработчиком описаний."""

    def __init__(self, cursor):
        self.cur = cursor
        self._cache = {}

    # ── справочники ──
    def _lookup(self, table, id_col, name, extra=None):
        """SELECT … WHERE lower(name)=lower(%s); если нет — INSERT."""
        if name is None:
            return None
        extra = extra or {}
        key = (table, name.lower(), tuple(sorted(extra.items())))
        if key in self._cache:
            return self._cache[key]
        name_len = {"source_platform": 50, "land_vri_types": 150,
                    "region": 150, "district_or_okrug": 150, "settlement": 150}.get(table, 100)
        name = clip(name, name_len)
        where = " AND ".join(["lower(name) = lower(%s)"] + [f"{k} = %s" for k in extra])
        self.cur.execute(f"SELECT {id_col} FROM {table} WHERE {where} ORDER BY {id_col} LIMIT 1",
                         [name, *extra.values()])
        row = self.cur.fetchone()
        if row:
            val = row[0]
        else:
            cols = ["name", *extra]
            self.cur.execute(
                f"INSERT INTO {table} ({', '.join(cols)}) VALUES "
                f"({', '.join(['%s'] * len(cols))}) RETURNING {id_col}",
                [name, *extra.values()])
            val = self.cur.fetchone()[0]
        self._cache[key] = val
        return val

    def _address(self, rec):
        id_region = self._lookup("region", "id_region", rec.get("region") or "Не указан")
        id_district = self._lookup("district_or_okrug", "id_district_or_okrug",
                                   rec.get("district_or_okrug") or "Не указан", {"id_region": id_region})
        id_settlement = self._lookup("settlement", "id_settlement", rec.get("settlement") or "Не указан",
                                     {"id_district_or_okrug": id_district})
        values = (id_settlement, clip(rec.get("microdistrict_or_zone"), 150),
                  clip(rec.get("street") or None, 255), clip(rec.get("house_number"), 30))
        key = ("address", *values)
        # save() восстанавливает этот же кеш при откате неудачной записи.
        if key in self._cache:
            return self._cache[key]
        self.cur.execute(
            "SELECT id_address FROM address WHERE id_settlement=%s "
            "AND microdistrict_or_zone IS NOT DISTINCT FROM %s "
            "AND street IS NOT DISTINCT FROM %s AND house_number IS NOT DISTINCT FROM %s "
            "ORDER BY id_address LIMIT 1", values)
        row = self.cur.fetchone()
        if row:
            result = row[0]
        else:
            self.cur.execute(
                "INSERT INTO address (id_settlement, microdistrict_or_zone, street, house_number) "
                "VALUES (%s,%s,%s,%s) RETURNING id_address", values)
            result = self.cur.fetchone()[0]
        self._cache[key] = result
        return result

    def _seller(self, seller_type, name=None, phone=None):
        """Контактные данные хранятся отдельно от общих записей по типу продавца."""
        if not (seller_type or name or phone):
            return None
        id_type = self._lookup("type_seller", "id_type_seller", seller_type or "Не указан")
        phone = int(phone) if phone else None
        key = ("seller", id_type, name, phone)
        if key in self._cache:
            return self._cache[key]
        self.cur.execute(
            "SELECT id_seller FROM seller_profile WHERE name IS NOT DISTINCT FROM %s "
            "AND phone IS NOT DISTINCT FROM %s AND id_type_seller=%s ORDER BY id_seller LIMIT 1",
            (name, phone, id_type))
        row = self.cur.fetchone()
        if row:
            val = row[0]
        else:
            self.cur.execute(
                "INSERT INTO seller_profile (name, phone, id_type_seller) "
                "VALUES (%s, %s, %s) RETURNING id_seller", (name, phone, id_type))
            val = self.cur.fetchone()[0]
        self._cache[key] = val
        return val


class DbWriter(ListingReferences):
    """Сохраняет результаты проверки объявлений и историю цен."""

    def __init__(self, config, source_name=RU09_SOURCE):
        import psycopg2

        self.conn = psycopg2.connect(**config)
        try:
            ensure_queue(self.conn)
        except Exception:
            self.conn.close()
            raise
        super().__init__(self.conn.cursor())
        self.pending = 0
        self.stats = {"inserted": 0, "updated": 0, "prices": 0,
                      "deactivated": 0, "skipped": 0, "errors": 0}
        self.id_source = self._lookup("source_platform", "id_source", source_name)
        self.id_view = self._lookup("object_view", "id_view", VIEW_COMMERCIAL)

    def find_supply(self, ext_id):
        self.cur.execute(
            "SELECT id_supply, id_profile FROM market_supply "
            "WHERE id_source=%s AND external_obj_id=%s ORDER BY id_supply LIMIT 1",
            (self.id_source, str(ext_id)))
        return self.cur.fetchone()

    def active_external_ids(self, operation_kind="sale"):
        self.cur.execute(
            "SELECT external_obj_id FROM market_supply WHERE id_source=%s AND is_active "
            "AND operation_kind=%s", (self.id_source, operation_kind))
        return {r[0] for r in self.cur.fetchall()}

    # ── запись одной проверки ──
    def save(self, rec):
        previous_cache = self._cache.copy()
        previous_stats = self.stats.copy()
        self.cur.execute("SAVEPOINT rec")
        try:
            self._save(rec)
            self.cur.execute("RELEASE SAVEPOINT rec")
        except Exception as e:
            self.cur.execute("ROLLBACK TO SAVEPOINT rec")
            self.cur.execute("RELEASE SAVEPOINT rec")
            self._cache = previous_cache
            self.stats = previous_stats
            self.stats["errors"] += 1
            rec["notes"].append(f"ошибка записи в БД: {e}")
            print(f"[БД] {rec['external_id']}: {e}")
        self.pending += 1
        if self.pending >= DB_COMMIT_EVERY:
            self.commit()

    def _save(self, rec):
        status = rec["check_status"]
        code = STATUS_DB_CODE.get(status)
        existing = self.find_supply(rec["external_id"])

        if status in (STATUS_UNAVAILABLE, STATUS_REMOVED):
            # успешная проверка: объявления на сайте нет
            if existing:
                # delisted_at — момент, когда снятие подтверждено проверкой
                # (не точная дата снятия на сайте, ТЗ п.3); первый раз не перезаписывается
                self.cur.execute(
                    "UPDATE market_supply SET is_active=FALSE, verification_status=%s, "
                    "delisted_at=COALESCE(delisted_at, %s) WHERE id_supply=%s",
                    (STATUS_DB_CODE[STATUS_REMOVED], rec["checked_at"], existing[0]))
                self.stats["deactivated"] += 1
            return
        if status in (STATUS_FAILED, STATUS_MAYBE_REMOVED):
            # сбой загрузки: о снятии ничего не говорит — меняем только статус
            if existing:
                self.cur.execute("UPDATE market_supply SET verification_status=%s "
                                 "WHERE id_supply=%s", (code, existing[0]))
            self.stats["skipped"] += 1
            return
        if status != STATUS_FOUND:
            self.stats["skipped"] += 1          # не коммерческая / не продажа
            return

        if rec.get("area_m2") is None and not existing:
            rec["notes"].append("не записано в БД: нет площади (total_area NOT NULL)")
            self.stats["skipped"] += 1
            return

        checked = rec["checked_at"]
        source_price = rec.get("price")

        ai_values = {field: rec.get(field) for field in FIELDS}
        for field, placeholder in (("object_type", TYPE_UNKNOWN), ("deal_type", DEAL_UNKNOWN),
                                   ("region", "Не указан"), ("district_or_okrug", "Не указан"),
                                   ("settlement", "Не указан"), ("seller_type", "Не указан")):
            if ai_values[field] == placeholder:
                ai_values[field] = None
        if ai_values["ceiling_height_m"] is not None and ai_values["ceiling_height_m"] >= 100:
            ai_values["ceiling_height_m"] = None     # NUMERIC(4,2)
        if ai_values["power_kw"] is not None and ai_values["power_kw"] >= 2_147_483_647:
            ai_values["power_kw"] = None
        if existing:
            id_supply, id_profile = existing
            self.cur.execute("SELECT id_profile FROM object_profile WHERE id_profile=%s "
                             "FOR NO KEY UPDATE", (id_profile,))
            self.cur.execute("SELECT applied_values FROM description_ai_job WHERE id_supply=%s",
                             (id_supply,))
            job = self.cur.fetchone()
            if job:
                for field, value in job[0].items():
                    if field in ai_values and is_blank(ai_values[field]):
                        ai_values[field] = value
        rec = {**rec, **ai_values}
        id_type = self._lookup("object_type", "id_type", rec.get("object_type") or TYPE_UNKNOWN,
                               {"id_view": self.id_view})
        id_address = self._address(rec)
        id_seller = self._seller(rec.get("seller_type"), rec.get("seller_name"), rec.get("seller_phone"))
        operation = rec.get("operation_kind") or "sale"
        ceiling, entrance = rec["ceiling_height_m"], rec["has_separate_entrance"]

        pub = rec.get("date_published")
        if isinstance(pub, str):
            pub = date.fromisoformat(pub)
        supply_vals = (
            rec.get("title"), rec.get("description"), rec["url"], id_seller,
            datetime.combine(pub, datetime.min.time()).astimezone() if pub else None,
            checked, rec.get("exposure_months"), STATUS_DB_CODE[STATUS_FOUND],
            area_unit_code(rec.get("area_unit_raw")) or "sq_m", rec["floor"],
        )

        if existing:
            self.cur.execute(
                "UPDATE object_profile SET id_type=%s, id_address=%s, "
                "cadastral_number=%s, latitude=COALESCE(%s, latitude), longitude=COALESCE(%s, longitude), "
                "total_area=COALESCE(%s, total_area), ceiling_height=%s, object_form=%s, "
                "has_separate_entrance=%s WHERE id_profile=%s",
                (id_type, id_address, clip(rec.get("cadastral_number"), 50),
                 rec["latitude"], rec["longitude"],
                 rec.get("area_m2"), ceiling, rec.get("object_form"), entrance, id_profile))
            self.cur.execute(
                "UPDATE market_supply SET title=%s, description_text=%s, link_url=%s, "
                "id_seller=%s, date_publication=%s, date_last=%s, exposure_months=%s, "
                "verification_status=%s, source_area_unit=%s, floor_number=%s, "
                "operation_kind=%s, is_active=TRUE, delisted_at=NULL WHERE id_supply=%s",
                (*supply_vals, operation, id_supply))
            self.stats["updated"] += 1
        else:
            self.cur.execute(
                "INSERT INTO object_profile (id_type, id_address, cadastral_number, latitude, longitude, "
                "total_area, ceiling_height, object_form, has_separate_entrance) "
                "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id_profile",
                (id_type, id_address, clip(rec.get("cadastral_number"), 50),
                 rec["latitude"], rec["longitude"],
                 rec["area_m2"], ceiling, rec.get("object_form"), entrance))
            id_profile = self.cur.fetchone()[0]
            self.cur.execute(
                "INSERT INTO market_supply (title, description_text, link_url, id_seller, "
                "date_publication, date_last, exposure_months, verification_status, "
                "source_area_unit, floor_number, id_profile, id_source, external_obj_id, "
                "date_first, operation_kind, is_active) "
                "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,TRUE) "
                "RETURNING id_supply",
                (*supply_vals, id_profile, self.id_source, rec["external_id"], checked, operation))
            id_supply = self.cur.fetchone()[0]
            enqueue(self.cur, id_supply, rec.get("description"), ai_values)
            self.stats["inserted"] += 1

        # история цен (DB.sql): первая цена и каждое изменение цены, основы
        # (total / per_sqm) или периода аренды. Неизвестный период остаётся NULL.
        if source_price is not None:
            price = round(float(source_price), 2)
            basis = rec.get("price_basis") or "total"
            period = rec.get("rent_period") if operation == "rent" else None
            # Сравнение с последней ценой и вставка выполняются одним запросом;
            # IS NOT DISTINCT FROM учитывает переходы NULL ↔ период аренды.
            self.cur.execute(
                "INSERT INTO price_history (id_supply, date_recording, price_basis, "
                "rent_period, price_amount) SELECT %s,%s,%s,%s,%s WHERE NOT EXISTS ("
                "SELECT 1 FROM (SELECT price_amount, price_basis, rent_period FROM price_history "
                "WHERE id_supply=%s ORDER BY date_recording DESC, id_history DESC LIMIT 1) AS last "
                "WHERE (last.price_amount, last.price_basis, last.rent_period) "
                "IS NOT DISTINCT FROM (%s::numeric,%s::text,%s::text))",
                (id_supply, checked, basis, period, price, id_supply, price, basis, period))
            if self.cur.rowcount:
                self.stats["prices"] += 1

        self._upsert_building(id_profile, rec)
        self._upsert_deal(id_supply, rec)

    def _upsert_building(self, id_profile, rec):
        # В схеме допускаются дубликаты: обновляем первую строку, как и прежде.
        id_material = self._lookup("wall_material", "id_material", rec.get("wall_material"))
        values = (
            id_material, rec.get("building_year"), rec.get("power_kw"),
            rec.get("engineering"), rec.get("has_security"),
            rec.get("floor_load_t_m2"), rec.get("logistics"), rec.get("floors_total"),
        )
        self.cur.execute(
            "WITH updated AS (UPDATE spec_building SET id_material=%s, building_year=%s, power_kwt=%s, "
            "engineering_infrastructure=%s, is_has_security=%s, floor_load=%s, "
            "logistics_markers=%s, total_floors=%s WHERE id_building=("
            "SELECT id_building FROM spec_building WHERE id_profile=%s "
            "ORDER BY id_building LIMIT 1) RETURNING id_building) "
            "INSERT INTO spec_building (id_material, building_year, power_kwt, "
            "engineering_infrastructure, is_has_security, floor_load, logistics_markers, "
            "total_floors, id_profile) SELECT %s,%s,%s,%s,%s,%s,%s,%s,%s "
            "WHERE NOT EXISTS (SELECT 1 FROM updated)", (*values, id_profile, *values, id_profile))

    def _upsert_deal(self, id_supply, rec):
        id_deal = self._lookup("deal_types", "id_deal_type", rec.get("deal_type") or DEAL_UNKNOWN)
        id_renov = self._lookup("renovation_types", "id_renovation", rec.get("finish_type"))
        values = (
            id_deal, id_renov, rec.get("has_nds"), rec.get("is_gab"),
            rec.get("monthly_income"), clip(rec.get("finish_state"), 150),
            rec.get("encumbrances"),
        )
        self.cur.execute(
            "WITH updated AS (UPDATE spec_market_deal SET id_deal_type=%s, id_renovation=%s, has_nds=%s, "
            "is_gab=%s, monthly_income=%s, renovation_state=%s, encumbrances_legal=%s "
            "WHERE id_market_deal=(SELECT id_market_deal FROM spec_market_deal WHERE id_supply=%s "
            "ORDER BY id_market_deal LIMIT 1) RETURNING id_market_deal) "
            "INSERT INTO spec_market_deal (id_deal_type, id_renovation, has_nds, is_gab, "
            "monthly_income, renovation_state, encumbrances_legal, id_supply) "
            "SELECT %s,%s,%s,%s,%s,%s,%s,%s WHERE NOT EXISTS (SELECT 1 FROM updated)",
            (*values, id_supply, *values, id_supply))

    def commit(self):
        self.conn.commit()
        self.pending = 0

    def close(self):
        try:
            self.commit()
        finally:
            self.conn.close()


