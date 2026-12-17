CREATE TABLE IF NOT EXISTS listing_address_review (
    id_supply bigint PRIMARY KEY REFERENCES market_supply ON DELETE CASCADE,
    status text NOT NULL CHECK (status IN ('partial','ambiguous','conflict','invalid','validated')),
    reason text NOT NULL,
    evidence jsonb NOT NULL,
    checked_address jsonb NOT NULL
);
CREATE TABLE IF NOT EXISTS gar_object (
    object_id bigint PRIMARY KEY,
    object_guid uuid NOT NULL UNIQUE,
    parent_id bigint,
    level int NOT NULL,
    name text NOT NULL,
    type_name text NOT NULL
);
CREATE INDEX IF NOT EXISTS gar_name_idx ON gar_object(lower(name), level);
ALTER TABLE listing_address_review ADD COLUMN IF NOT EXISTS gar_street_id bigint REFERENCES gar_object;
CREATE OR REPLACE FUNCTION match_gar_street(addr jsonb) RETURNS bigint
LANGUAGE sql STABLE AS $$
WITH RECURSIVE tree(street_id, object_id, parent_id, level, name, type_name, depth) AS (
    SELECT object_id, object_id, parent_id, level, name, type_name, 0
    FROM gar_object WHERE level=8 AND lower(name)=lower(addr->>'street')
    UNION ALL
    SELECT t.street_id, g.object_id, g.parent_id, g.level, g.name, g.type_name, depth+1
    FROM tree t JOIN gar_object g ON g.object_id=t.parent_id WHERE depth<20
), matches AS (
    SELECT street_id FROM tree GROUP BY street_id HAVING
    bool_or(level=1 AND lower(addr->>'region') IN (lower(name),lower(name||' '||type_name),
        lower(name||' '||CASE type_name WHEN 'обл' THEN 'область' WHEN 'Респ' THEN 'Республика' ELSE type_name END)))
    AND bool_or(level IN (5,6) AND lower(addr->>'settlement') IN
        (lower(type_name||'. '||name),lower(type_name||' '||name),lower(type_name||'.'||name)))
)
SELECT CASE WHEN count(*)=1 THEN min(street_id) END FROM matches
$$;
CREATE OR REPLACE VIEW verified_listing_streets AS
SELECT r.id_supply,g.object_guid AS gar_guid,g.name AS street,g.type_name AS street_type
FROM listing_address_review r JOIN gar_object g ON g.object_id=match_gar_street(r.checked_address)
WHERE r.status IN ('partial','validated');
