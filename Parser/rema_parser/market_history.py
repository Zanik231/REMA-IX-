"""Изменения объявления записываются в одной транзакции с самой карточкой."""
from pathlib import Path


def ensure_history(cur):
    cur.execute("SELECT to_regclass('listing_change') IS NOT NULL AND to_regclass('listing_repost') IS NOT NULL "
                "AND to_regclass('listing_diagnostic') IS NOT NULL AND to_regclass('listing_decision') IS NOT NULL "
                "AND to_regclass('listing_priority') IS NOT NULL")
    if cur.fetchone()[0]:
        return
    cur.execute("SELECT pg_advisory_xact_lock(184617560, 2)")
    cur.execute((Path(__file__).resolve().parents[1] / 'sql/add_market_history.sql').read_text(encoding="utf-8"))


def snapshot(cur, key):
    """Только поля объекта. Не записываем контакты продавца или служебные отметки времени."""
    cur.execute("""
        SELECT jsonb_build_object(
            'active',s.is_active, 'title',s.title, 'description',s.description_text, 'operation',s.operation_kind,
            'object_type',t.name, 'view',v.name, 'area',p.total_area, 'floor',s.floor_number,
            'ceiling',p.ceiling_height, 'cadastral',p.cadastral_number, 'entrance',p.has_separate_entrance,
            'address',concat_ws(', ',r.name,d.name,l.name,a.microdistrict_or_zone,a.street,a.house_number),
            'vat',m.has_nds, 'finish',m.renovation_state, 'income',m.monthly_income, 'gab',m.is_gab,
            'year',b.building_year, 'power',b.power_kwt, 'floors',b.total_floors, 'security',b.is_has_security,
            'latitude',p.latitude, 'longitude',p.longitude, 'date',s.date_publication,
            'form',p.object_form, 'material',b.id_material, 'deal',m.id_deal_type,
            'price',h.price_amount, 'basis',h.price_basis, 'period',h.rent_period, 'rate',h.source_price_per_m2,
            'rate_period',h.source_price_per_m2_rent_period)
        FROM market_supply s JOIN object_profile p USING(id_profile)
        JOIN object_type t USING(id_type) JOIN object_view v USING(id_view)
        JOIN address a USING(id_address) JOIN settlement l USING(id_settlement)
        JOIN district_or_okrug d USING(id_district_or_okrug) JOIN region r USING(id_region)
        LEFT JOIN LATERAL (SELECT * FROM spec_building WHERE id_profile=p.id_profile
                           ORDER BY id_building LIMIT 1) b ON true
        LEFT JOIN LATERAL (SELECT * FROM spec_market_deal WHERE id_supply=s.id_supply
                           ORDER BY id_market_deal LIMIT 1) m ON true
        LEFT JOIN LATERAL (SELECT * FROM price_history WHERE id_supply=s.id_supply
                           ORDER BY date_recording DESC NULLS LAST, id_history DESC LIMIT 1) h ON true
        WHERE s.id_supply=%s
    """, (key,))
    return cur.fetchone()[0]


def event(cur, key, kind, changes):
    from psycopg2.extras import Json
    cur.execute("INSERT INTO listing_change(id_supply,kind,changes) VALUES (%s,%s,%s)",
                (key, kind, Json(changes)))


def record_changes(cur, key, before, kind="edit"):
    if before is None:
        event(cur, key, "new", {})
        return
    after = snapshot(cur, key)
    changes = {field: [old, after[field]] for field, old in before.items() if old != after[field]}
    if changes:
        event(cur, key, "returned" if changes.get("active") == [False, True] else kind, changes)
