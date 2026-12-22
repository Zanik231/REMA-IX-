"""Запись в PostgreSQL по sql/DB.sql."""
import json
from collections import Counter
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

from .description_ai import LAND_FIELDS, _apply_land_and_rooms, _current_fields, FIELDS, SOURCE_ONLY_FIELDS, enqueue, ensure_queue, is_blank, schema_options
from .renovation import normalize_renovation_state
from .geography import ADDRESS_COMPONENTS, address_review, validated_address
from .materials import wall_material
from . import market_history
from .quality import normalize_fields
from .standards import compatible_floors, deal_name
from .description_ai import checked_fact
from .rent_evidence import infer as infer_ru09_period
from .property_types import normalize_object_type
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
    TOMSK_TIMEZONE,
    VIEW_COMMERCIAL, VIEW_LAND,
    TYPE_UNKNOWN,
    area_unit_code,
    clip,
    coordinate_pair,
    price_terms,
    publication_timestamp,
)


def _coordinates_for_storage(latitude, longitude):
    """Сравниваем с той же точностью и округлением, что у NUMERIC(9,6)."""
    lat, lon = coordinate_pair(latitude, longitude)
    if lat is None:
        return None, None
    return tuple(Decimal(str(value)).quantize(Decimal("0.000001"), rounding=ROUND_HALF_UP)
                 for value in (lat, lon))


def _unchanged(previous, values):
    # PostgreSQL читает NUMERIC как Decimal, парсер отдаёт в том числе float.
    return all(previous[key] == (Decimal(str(value)) if isinstance(value, float) else value)
               for key, value in values.items())


def _matching_price_details(record, previous_price, source=None):
    """Условия из первого описания применимы, пока последняя цена и её условия совпадают."""
    _, _, amount, basis, period, _, _ = previous_price
    terms = price_terms(record)
    if terms is None or amount != Decimal(str(terms[0])):
        return {}
    if (source or record.get("source")) == RU09_SOURCE and record.get("operation_kind") == "rent":
        if record.get("price_basis") and record["price_basis"] != basis:
            return {}
        # При чтении новой цены с единицей перепроверяем старый вывод Qwen.
        # Если вся единица пропущена, старые записи сохраняют прежнюю пару условий.
        if record.get("price_basis") and not record.get("rent_period") and period != infer_ru09_period(record)[0]:
            period = None
    return {"price_basis": basis, "rent_period": period}


def ensure_address_coordinates(conn):
    with conn, conn.cursor() as cur:
        cur.execute(
            "SELECT count(*) FROM pg_attribute WHERE attrelid='address'::regclass "
            "AND attnum > 0 AND NOT attisdropped AND attname IN ('latitude', 'longitude')"
        )
        if cur.fetchone()[0] != 2:
            migration = Path(__file__).resolve().parents[1] / 'sql/add_address_coordinates.sql'
            cur.execute(migration.read_text(encoding='utf-8'))


def ensure_source_price_columns(conn):
    with conn, conn.cursor() as cur:
        cur.execute(
            "SELECT count(*) FROM pg_attribute WHERE attrelid='price_history'::regclass "
            "AND attnum > 0 AND NOT attisdropped "
            "AND attname IN ('source_price_per_m2', 'source_price_per_m2_rent_period')"
        )
        if cur.fetchone()[0] != 2:
            cur.execute("""
                ALTER TABLE price_history
                    ADD COLUMN IF NOT EXISTS source_price_per_m2 NUMERIC(15,2)
                        CHECK (source_price_per_m2 >= 0),
                    ADD COLUMN IF NOT EXISTS source_price_per_m2_rent_period TEXT
                        CHECK (source_price_per_m2_rent_period IN ('month', 'year'))
            """)


def ensure_source_renovation(conn):
    """Отдельное поле исходной отделки; старые значения копируются до нормализации."""
    with conn, conn.cursor() as cur:
        cur.execute("""
            SELECT EXISTS (SELECT 1 FROM pg_attribute
                WHERE attrelid='spec_market_deal'::regclass
                AND attname='renovation_state_raw' AND NOT attisdropped)
        """)
        if not cur.fetchone()[0]:
            cur.execute("ALTER TABLE spec_market_deal ADD COLUMN renovation_state_raw TEXT")
            cur.execute("UPDATE spec_market_deal SET renovation_state_raw=renovation_state")
        cur.execute("""
            SELECT EXISTS (
                SELECT 1 FROM pg_constraint
                WHERE conrelid='spec_market_deal'::regclass
                  AND conname='spec_market_deal_renovation_state_check'
            ) OR EXISTS (
                SELECT 1 FROM pg_attribute
                WHERE attrelid='spec_market_deal'::regclass AND attname='renovation_state'
                  AND NOT attisdropped AND atttypid <> 'text'::regtype
            )
        """)
        if cur.fetchone()[0]:
            migration = Path(__file__).resolve().parents[1] / 'sql/preserve_cian_renovation.sql'
            cur.execute(migration.read_text(encoding='utf-8'))


class ListingReferences:
    """Справочники и общие записи, используемые парсером и обработчиком описаний."""

    def __init__(self, cursor, options):
        self.cur = cursor
        self.options = options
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

    def _address(self, rec, checked=None):
        rec = {**rec, **(validated_address(rec) if checked is None else checked)}
        id_region = self._lookup("region", "id_region", rec.get("region") or "Не указан")
        id_district = self._lookup("district_or_okrug", "id_district_or_okrug",
                                   rec.get("district_or_okrug") or "Не указан", {"id_region": id_region})
        id_settlement = self._lookup("settlement", "id_settlement", rec.get("settlement") or "Не указан",
                                     {"id_district_or_okrug": id_district})
        values = (id_settlement, clip(rec.get("microdistrict_or_zone"), 150),
                  clip(rec.get("street") or None, 255), clip(rec.get("house_number"), 30))
        latitude, longitude = coordinate_pair(rec.get('latitude'), rec.get('longitude'))
        # В одном СНТ или квартале разные участки могут иметь одинаковый неполный адрес.
        incomplete = not (values[2] and values[3])
        pin = (latitude, longitude) if incomplete else ()
        key = ("address", *values, *pin)
        # При откате save() сбрасывает кеш идентификаторов.
        if key in self._cache:
            result = self._cache[key]
        else:
            pin_filter = (
                "AND latitude IS NOT DISTINCT FROM round(%s::numeric,6) "
                "AND longitude IS NOT DISTINCT FROM round(%s::numeric,6) "
            ) if incomplete else ""
            self.cur.execute(
                "SELECT id_address FROM address WHERE id_settlement=%s "
                "AND microdistrict_or_zone IS NOT DISTINCT FROM %s "
                "AND street IS NOT DISTINCT FROM %s AND house_number IS NOT DISTINCT FROM %s "
                + pin_filter + "ORDER BY id_address LIMIT 1", values + pin)
            row = self.cur.fetchone()
            if row:
                result = row[0]
            else:
                self.cur.execute(
                    "INSERT INTO address (id_settlement, microdistrict_or_zone, street, house_number) "
                    "VALUES (%s,%s,%s,%s) RETURNING id_address", values)
                result = self.cur.fetchone()[0]
        if latitude is not None:
            self.cur.execute(
                "UPDATE address SET latitude=%s, longitude=%s WHERE id_address=%s "
                "AND (latitude, longitude) IS DISTINCT FROM (round(%s::numeric,6), round(%s::numeric,6))",
                (latitude, longitude, result, latitude, longitude))
        self._cache[key] = result
        return result

    def _seller(self, seller_type, name=None, phone=None):
        phone = int(phone) if phone and "phone" in self.options else None
        if not (seller_type or name or phone):
            return None
        id_type = self._lookup("type_seller", "id_type_seller", seller_type or "Не указан")
        key = ("seller", id_type, name, phone)
        if key in self._cache:
            return self._cache[key]
        columns = {"name": name, "id_type_seller": id_type}
        if "phone" in self.options:
            columns["phone"] = phone
        predicates = " AND ".join(f"{column} IS NOT DISTINCT FROM %s" for column in columns)
        self.cur.execute(
            f"SELECT id_seller FROM seller_profile WHERE {predicates} ORDER BY id_seller LIMIT 1",
            tuple(columns.values()))
        row = self.cur.fetchone()
        if row:
            val = row[0]
        else:
            placeholders = ", ".join(["%s"] * len(columns))
            self.cur.execute(
                f"INSERT INTO seller_profile ({', '.join(columns)}) VALUES ({placeholders}) RETURNING id_seller",
                tuple(columns.values()))
            val = self.cur.fetchone()[0]
        self._cache[key] = val
        return val


class DbWriter(ListingReferences):
    """Сохраняет результаты проверки объявлений и историю цен."""

    def __init__(self, config, source_name=RU09_SOURCE):
        import psycopg2

        self.conn = psycopg2.connect(**config)
        try:
            ensure_address_coordinates(self.conn)
            with self.conn, self.conn.cursor() as cur:
                cur.execute((Path(__file__).resolve().parents[1] / 'sql/add_address_review.sql').read_text(encoding='utf-8'))
            ensure_source_price_columns(self.conn)
            ensure_source_renovation(self.conn)
            ensure_queue(self.conn)
            cursor = self.conn.cursor()
            super().__init__(cursor, schema_options(cursor))
            self.source_name = source_name
            self.cur.execute("SELECT pg_advisory_xact_lock(184617557, hashtext(lower(%s)))", (source_name,))
            self.id_source = self._lookup("source_platform", "id_source", source_name)
            self.commit()
        except Exception:
            self.conn.close()
            raise
        self.stats = {"inserted": 0, "updated": 0, "prices": 0,
                      "deactivated": 0, "skipped": 0, "errors": 0}
        self.skip_reasons = Counter()
        self.previous_values = None
        self._diagnostics = {}

    def find_supply(self, ext_id):
        state = self._supply_state(ext_id)
        return state[:2] if state else None

    def _supply_state(self, ext_id):
        self.cur.execute(
            "SELECT id_supply, id_profile, GREATEST(date_last, delisted_at), source_area_unit FROM market_supply "
            "WHERE id_source=%s AND external_obj_id=%s ORDER BY id_supply LIMIT 1",
            (self.id_source, str(ext_id)))
        return self.cur.fetchone()

    def known_ids(self):
        """Все ID площадки, включая неактивные и перешедшие в другой раздел."""
        self.cur.execute("SELECT external_obj_id, is_active FROM market_supply WHERE id_source=%s",
                         (self.id_source,))
        return dict(self.cur.fetchall())

    def priority_ids(self):
        """Порядок очереди фиксируем один раз на проход. Повторно проверяем только активные ID."""
        self.cur.execute("""
            SELECT s.external_obj_id, q.id_supply IS NOT NULL AS suspicious
            FROM market_supply s LEFT JOIN listing_priority q USING(id_supply)
            WHERE s.id_source=%s AND s.is_active AND
                  (q.id_supply IS NOT NULL OR s.date_last <= CURRENT_TIMESTAMP - interval '7 days')
            ORDER BY suspicious DESC, s.date_last, s.id_supply
        """,(self.id_source,))
        return dict(self.cur.fetchall())

    def active_listing_urls(self, operation_kind="sale", *, object_view=VIEW_COMMERCIAL):
        self.cur.execute(
            "SELECT s.external_obj_id, s.link_url FROM market_supply s JOIN object_profile p USING (id_profile) "
            "JOIN object_type t USING (id_type) JOIN object_view v USING (id_view) "
            "WHERE s.id_source=%s AND s.is_active AND s.operation_kind=%s AND v.name=%s "
            "ORDER BY s.date_last NULLS FIRST, s.id_supply",
            (self.id_source, operation_kind, object_view))
        return dict(self.cur.fetchall())

    def active_external_ids(self, operation_kind="sale", *, object_view=VIEW_COMMERCIAL):
        return set(self.active_listing_urls(operation_kind, object_view=object_view))

    # ── запись одной проверки ──
    def save(self, rec, *, track_price=False):
        self.previous_values = None
        if self.pending == 0:
            # Serialize batches for this source, including first sight of an external ID.
            self.cur.execute("SELECT pg_advisory_xact_lock(184617558, %s)", (self.id_source,))
        previous_stats = self.stats.copy()
        self.cur.execute("SAVEPOINT rec")
        try:
            self._diagnostic = None
            accepted, price_version = self._save(rec)
            self.cur.execute("RELEASE SAVEPOINT rec")
            if self._diagnostic:
                key, state = self._diagnostic
                self._diagnostics[key] = state
        except Exception as e:
            accepted, price_version = False, None
            self.previous_values = None
            self.cur.execute("ROLLBACK TO SAVEPOINT rec")
            self.cur.execute("RELEASE SAVEPOINT rec")
            self._cache.clear()
            self.stats = previous_stats
            self.stats["errors"] += 1
            rec["notes"].append(f"ошибка записи в БД: {e}")
            print(f"[БД] {rec['external_id']}: {e}")
        if track_price:
            # У принятой карточки без цены версия снимка тоже равна None.
            rec["_skip_media"] = not accepted
        self.pending += 1
        if self.pending >= DB_COMMIT_EVERY:
            self.commit()
        return price_version if track_price else None

    def _fetch_fields(self):
        return dict(zip((column.name for column in self.cur.description), self.cur.fetchone()))

    def _lock_profile(self, id_profile):
        # Обработчик описаний берёт ту же блокировку. Его дополнения читаем после неё.
        self.cur.execute("""
            SELECT p.id_address, p.latitude, p.longitude, p.id_type, p.cadastral_number,
                   p.total_area, p.ceiling_height, p.object_form, p.has_separate_entrance,
                   r.name AS region, d.name AS district_or_okrug, s.name AS settlement,
                   a.microdistrict_or_zone, a.street, a.house_number
            FROM object_profile p JOIN address a USING (id_address)
            JOIN settlement s USING (id_settlement)
            JOIN district_or_okrug d USING (id_district_or_okrug)
            JOIN region r USING (id_region)
            WHERE p.id_profile=%s FOR NO KEY UPDATE OF p
        """, (id_profile,))
        return self._fetch_fields()

    def _location(self, rec, address, previous):
        lat, lon = _coordinates_for_storage(rec.get("latitude"), rec.get("longitude"))
        if previous:
            old_pin = _coordinates_for_storage(previous["latitude"], previous["longitude"])
            # Если источник пропустил часть полей, оставляем более точный адрес этой карточки.
            if lat is None or (lat, lon) == old_pin:
                if all(not address.get(key) or address[key].casefold() == (previous[key] or "").casefold()
                       for key in ADDRESS_COMPONENTS):
                    return previous["id_address"], *old_pin
        return self._address(rec, address), lat, lon

    def _save(self, rec):
        """Вернуть признак принятой активной карточки и версию её цены."""
        status = rec["check_status"]
        code = STATUS_DB_CODE.get(status)
        existing = self._supply_state(rec["external_id"])
        checked = rec["checked_at"]
        if checked.tzinfo is None:
            checked = checked.replace(tzinfo=TOMSK_TIMEZONE)
        if existing:
            id_supply, id_profile, latest, previous_unit = existing
            if latest > checked or (rec.get("archive_snapshot") and latest == checked):
                self.skip_reasons["более свежая запись в БД"] += 1
                self.stats["skipped"] += 1
                return False, None

        if status == STATUS_REMOVED:
            # успешная проверка: объявления на сайте нет
            if existing:
                # delisted_at — момент, когда снятие подтверждено проверкой
                # (не точная дата снятия на сайте, ТЗ п.3); первый раз не перезаписывается
                self.cur.execute(
                    "UPDATE market_supply SET is_active=FALSE, verification_status=%s, "
                    "date_last=%s, delisted_at=COALESCE(delisted_at, %s) WHERE id_supply=%s AND is_active",
                    (STATUS_DB_CODE[STATUS_REMOVED], checked, checked, id_supply))
                if self.cur.rowcount:
                    market_history.event(self.cur, id_supply, "removed", {"active": [True, False]})
                    self.stats["deactivated"] += 1
                else:
                    self.cur.execute("UPDATE market_supply SET date_last=%s, verification_status=%s WHERE id_supply=%s",
                                     (checked, STATUS_DB_CODE[STATUS_REMOVED], id_supply))
            return False, None
        if status in (STATUS_FAILED, STATUS_MAYBE_REMOVED, STATUS_UNAVAILABLE):
            self.skip_reasons[status] += 1
            # сбой загрузки: о снятии ничего не говорит — меняем только статус
            if existing:
                self.cur.execute("UPDATE market_supply SET verification_status=%s "
                                 "WHERE id_supply=%s", (code, id_supply))
            self.stats["skipped"] += 1
            return False, None
        if status != STATUS_FOUND:
            self.skip_reasons[status or "без статуса"] += 1
            self.stats["skipped"] += 1
            return False, None

        if rec.get("area_m2") is None and not existing:
            self.skip_reasons["нет площади"] += 1
            rec["notes"].append("не записано в БД: нет площади (total_area NOT NULL)")
            self.stats["skipped"] += 1
            return False, None

        ai_values = {field: rec.get(field) for field in FIELDS}
        object_view = rec.get("object_view") or VIEW_COMMERCIAL
        ai_values["object_view"] = object_view
        ai_values["source"] = self.source_name
        ai_values["has_seller_phone_column"] = "phone" in self.options
        raw_finish = rec.get("finish_state_raw", rec.get("finish_state"))
        if not isinstance(raw_finish, str) or not raw_finish.strip():
            raw_finish = None
        ai_values["finish_state_raw"] = raw_finish
        ai_values["finish_state"] = normalize_renovation_state(
            raw_finish if raw_finish is not None else ai_values["finish_state"], self.source_name)
        for field, placeholder in (("object_type", TYPE_UNKNOWN), ("deal_type", DEAL_UNKNOWN),
                                   ("region", "Не указан"), ("district_or_okrug", "Не указан"),
                                   ("settlement", "Не указан"), ("seller_type", "Не указан")):
            if ai_values[field] == placeholder:
                ai_values[field] = None
        normalize_fields(ai_values)
        previous_profile = previous_price = None
        before = None
        changed_description = False
        previous = {}
        if existing:
            previous_profile = self._lock_profile(id_profile)
            before = market_history.snapshot(self.cur, id_supply)
            changed_description = " ".join((before["description"] or "").split()) != " ".join(
                (rec.get("description") or "").split())
            # Читаем характеристики после блокировки профиля и вместе с ценой.
            # В старых схемах может быть несколько строк, используем первую по ID.
            self.cur.execute("""
                SELECT s.operation_kind, j.applied_values, d.id_market_deal, d.id_deal_type, d.id_renovation,
                       d.has_nds, d.is_gab, d.monthly_income, d.renovation_state,
                       d.renovation_state_raw, d.encumbrances_legal,
                       b.id_building, b.id_material, b.building_year, b.power_kwt,
                       b.engineering_infrastructure, b.is_has_security, b.floor_load,
                       b.logistics_markers, b.total_floors,
                       ph.date_recording, ph.id_history, ph.price_amount, ph.price_basis,
                       ph.rent_period, ph.source_price_per_m2, ph.source_price_per_m2_rent_period
                FROM market_supply s
                LEFT JOIN description_ai_job j USING (id_supply)
                LEFT JOIN LATERAL (
                    SELECT * FROM spec_market_deal
                    WHERE id_supply=s.id_supply ORDER BY id_market_deal LIMIT 1
                ) d ON true
                LEFT JOIN LATERAL (
                    SELECT * FROM spec_building
                    WHERE id_profile=s.id_profile ORDER BY id_building LIMIT 1
                ) b ON true
                LEFT JOIN LATERAL (
                    SELECT * FROM price_history WHERE id_supply=s.id_supply
                    ORDER BY date_recording DESC NULLS LAST, id_history DESC LIMIT 1
                ) ph ON true
                WHERE s.id_supply=%s
            """, (id_supply,))
            previous = self._fetch_fields()
            applied = previous["applied_values"]
            previous_price = tuple(previous[name] for name in (
                "date_recording", "id_history", "price_amount", "price_basis", "rent_period",
                "source_price_per_m2", "source_price_per_m2_rent_period"))
            if raw_finish is None:
                ai_values["finish_state"] = normalize_renovation_state(previous["renovation_state"])
                ai_values["finish_state_raw"] = previous["renovation_state_raw"]
            if applied and not changed_description:
                price_details = _matching_price_details(rec, previous_price, self.source_name)
                for field, value in applied.items():
                    # Эти значения уже хранятся в БД. Повтор первого описания может
                    # откатить более свежие данные сайта при пропуске поля.
                    if field in SOURCE_ONLY_FIELDS or field in ("price", "area_m2", "date_published"):
                        continue
                    if field in ("price_basis", "rent_period") and price_details.get(field) != value:
                        continue
                    if field == "wall_material":
                        value = wall_material(value, strict=True)
                    if self.source_name == "Циан" and field in ("finish_state", "finish_type"):
                        continue
                    if field == "finish_state" and ai_values["finish_state_raw"] is not None:
                        continue
                    if field in ai_values and is_blank(ai_values[field]):
                        value = checked_fact(field, value, rec.get("description"))
                        ai_values[field] = normalize_renovation_state(value) if field == "finish_state" else value
        added_floors = {k: ai_values[k] for k in ("floor", "floors_total") if rec.get(k) is None}
        compatible_floors(added_floors, rec)
        for field in ("floor", "floors_total"):
            if rec.get(field) is None:
                ai_values[field] = added_floors.get(field)
        ai_values["deal_type"] = deal_name(ai_values["deal_type"], rec.get("operation_kind"))
        rec = {**rec, **ai_values}
        rec["object_type"] = normalize_object_type(rec.get("object_type"), object_view)
        id_view = self._lookup("object_view", "id_view", object_view)
        id_type = self._lookup("object_type", "id_type", rec.get("object_type") or TYPE_UNKNOWN,
                               {"id_view": id_view})
        checked_address = validated_address(rec)
        id_address, latitude, longitude = self._location(rec, checked_address, previous_profile)
        id_seller = self._seller(rec.get("seller_type"), rec.get("seller_name"), rec.get("seller_phone"))
        operation = rec.get("operation_kind") or "sale"
        ceiling, entrance = rec["ceiling_height_m"], rec["has_separate_entrance"]

        area_unit = area_unit_code(rec.get("area_unit_raw")) or "sq_m"
        if existing and rec.get("area_m2") is None:
            area_unit = previous_unit
        supply_vals = (
            rec.get("title"), rec.get("description"), rec["url"], id_seller,
            publication_timestamp(rec.get("date_published")),
            checked, rec.get("exposure_months"), STATUS_DB_CODE[STATUS_FOUND],
            area_unit, rec["floor"],
        )

        profile = dict(id_type=id_type, id_address=id_address, cadastral_number=clip(rec.get("cadastral_number"), 50),
                       latitude=latitude, longitude=longitude, total_area=rec.get("area_m2"),
                       ceiling_height=ceiling, object_form=rec.get("object_form"), has_separate_entrance=entrance)
        if existing:
            if profile["total_area"] is None:
                profile["total_area"] = previous_profile["total_area"]
            if not _unchanged(previous_profile, profile):
                self._update_row("object_profile", "id_profile", id_profile, profile)
            self.cur.execute(
                "UPDATE market_supply SET title=%s, description_text=%s, link_url=%s, "
                "id_seller=%s, date_publication=COALESCE(%s, date_publication), date_last=%s, exposure_months=%s, "
                "verification_status=%s, source_area_unit=%s, floor_number=%s, "
                "operation_kind=%s, is_active=TRUE, delisted_at=NULL WHERE id_supply=%s",
                (*supply_vals, operation, id_supply))
            self.stats["updated"] += 1
            if changed_description:
                enqueue(self.cur, id_supply, rec.get("description"), ai_values, replace=True)
        else:
            self._insert_row("object_profile", profile, returning="id_profile")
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

        status, reason, evidence = rec.get("_address_review") or address_review(rec)
        street_id = None
        if status == "partial" and checked_address.get("street"):
            self.cur.execute("SELECT match_gar_street(%s::jsonb)", (json.dumps(checked_address),))
            street_id = self.cur.fetchone()[0]
            if street_id:
                reason = "Регион, населённый пункт и улица подтверждены ГАР"
                if not any(checked_address.get(k) for k in ("district_or_okrug", "house_number", "microdistrict_or_zone")):
                    status = "validated"
        self.cur.execute("""
            INSERT INTO listing_address_review (id_supply, status, reason, evidence, checked_address, gar_street_id)
            VALUES (%s,%s,%s,%s::jsonb,%s::jsonb,%s)
            ON CONFLICT (id_supply) DO UPDATE SET status=EXCLUDED.status, reason=EXCLUDED.reason,
                evidence=EXCLUDED.evidence, checked_address=EXCLUDED.checked_address, gar_street_id=EXCLUDED.gar_street_id
            WHERE (listing_address_review.status, listing_address_review.reason, listing_address_review.evidence,
                   listing_address_review.checked_address, listing_address_review.gar_street_id)
              IS DISTINCT FROM (EXCLUDED.status, EXCLUDED.reason, EXCLUDED.evidence,
                                EXCLUDED.checked_address, EXCLUDED.gar_street_id)
        """, (id_supply, status, reason, json.dumps(evidence), json.dumps(checked_address), street_id))

        price_version = self._save_price(id_supply, checked, price_terms(rec), previous_price)

        self._upsert_building(id_profile, rec, previous)
        self._upsert_deal(id_supply, rec, previous)
        extra_values = {key: rec[key] for key in LAND_FIELDS
                        if object_view == VIEW_LAND and not is_blank(rec.get(key))}
        if rec.get("rooms"):
            extra_values["rooms"] = rec["rooms"]
        if extra_values:
            current = _current_fields(self.cur, id_supply, {}, self.options)
            _apply_land_and_rooms(self.cur, self, current, extra_values, self.options)
        if existing:
            self.previous_values = dict(operation_kind=previous["operation_kind"],
                                        area_m2=previous_profile["total_area"], price=previous["price_amount"],
                                        price_basis=previous["price_basis"], rent_period=previous["rent_period"],
                                        source_price_per_m2=previous["source_price_per_m2"],
                                        source_price_per_m2_rent_period=previous["source_price_per_m2_rent_period"])
        from .collection_quality import price_state
        self._diagnostic = (id_supply, rec.get("_price_state") or price_state(rec))
        market_history.record_changes(self.cur, id_supply, before)
        return True, price_version

    def _save_price(self, id_supply, checked, terms, previous):
        if terms is None:
            return None
        price, basis, period, rate, rate_period = terms
        # PostgreSQL возвращает NUMERIC как Decimal. Сравнение с float теряет копейки.
        price = Decimal(str(price))
        rate = Decimal(str(rate)) if rate is not None else None
        if previous:
            recorded, history_id, amount, *details = previous
            if amount == price:
                # Уточнение условий сохраняет дату изменения цены и версию снимка.
                if details != [basis, period, rate, rate_period]:
                    self.cur.execute(
                        "UPDATE price_history SET price_basis=%s, rent_period=%s, "
                        "source_price_per_m2=%s, source_price_per_m2_rent_period=%s "
                        "WHERE id_history=%s", (basis, period, rate, rate_period, history_id))
                return recorded, history_id
        self.cur.execute(
            "INSERT INTO price_history (id_supply, date_recording, price_basis, "
            "rent_period, price_amount, source_price_per_m2, source_price_per_m2_rent_period) "
            "VALUES (%s,%s,%s,%s,%s,%s,%s) RETURNING date_recording, id_history",
            (id_supply, checked, basis, period, price, rate, rate_period))
        self.stats["prices"] += 1
        return self.cur.fetchone()

    # Имена таблиц и полей задаются только кодом ниже. Данные идут параметрами.
    def _insert_row(self, table, values, *, returning=None):
        placeholders = ", ".join(["%s"] * len(values))
        clause = f" RETURNING {returning}" if returning else ""
        self.cur.execute(
            f"INSERT INTO {table} ({', '.join(values)}) VALUES ({placeholders}){clause}",
            tuple(values.values()))

    def _update_row(self, table, pk, row_id, values):
        assignments = ", ".join(f"{key}=%s" for key in values)
        self.cur.execute(f"UPDATE {table} SET {assignments} WHERE {pk}=%s", (*values.values(), row_id))

    def _save_spec(self, table, pk, owner, values, previous):
        if previous.get(pk) is None:
            self._insert_row(table, {**owner, **values})
        elif not _unchanged(previous, values):
            self._update_row(table, pk, previous[pk], values)

    def _upsert_building(self, id_profile, rec, previous):
        material = wall_material(rec.get("wall_material"), strict=True)
        has_security = rec.get("has_security")
        if has_security is None and self.options["is_has_security"]:
            has_security = False
        self._save_spec("spec_building", "id_building", {"id_profile": id_profile}, {
            "id_material": self._lookup("wall_material", "id_material", material),
            "building_year": rec.get("building_year"), "power_kwt": rec.get("power_kw"),
            "engineering_infrastructure": rec.get("engineering"), "is_has_security": has_security,
            "floor_load": rec.get("floor_load_t_m2"), "logistics_markers": rec.get("logistics"),
            "total_floors": rec.get("floors_total"),
        }, previous)

    def _upsert_deal(self, id_supply, rec, previous):
        self._save_spec("spec_market_deal", "id_market_deal", {"id_supply": id_supply}, {
            "id_deal_type": self._lookup("deal_types", "id_deal_type", rec.get("deal_type") or DEAL_UNKNOWN),
            "id_renovation": self._lookup("renovation_types", "id_renovation", rec.get("finish_type")),
            "has_nds": rec.get("has_nds"), "is_gab": rec.get("is_gab"),
            "monthly_income": rec.get("monthly_income"), "renovation_state": rec.get("finish_state"),
            "encumbrances_legal": rec.get("encumbrances"), "renovation_state_raw": rec.get("finish_state_raw"),
        }, previous)

    def commit(self):
        pending = getattr(self, "_diagnostics", None)
        if pending:
            from psycopg2.extras import execute_values
            execute_values(self.cur, """INSERT INTO listing_diagnostic(id_supply,price_state) VALUES %s
                ON CONFLICT(id_supply) DO UPDATE SET price_state=excluded.price_state
                WHERE listing_diagnostic.price_state IS DISTINCT FROM excluded.price_state""",
                list(pending.items()))
        self.conn.commit()
        if pending:
            pending.clear()
        self.pending = 0

    def close(self):
        try:
            self.commit()
        finally:
            self.conn.close()


