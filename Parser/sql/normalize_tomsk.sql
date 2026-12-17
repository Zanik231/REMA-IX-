-- Выполнять одной транзакцией (psql -1 -v ON_ERROR_STOP=1).
SET LOCAL lock_timeout = '10s';
LOCK TABLE settlement, address IN SHARE ROW EXCLUSIVE MODE;

CREATE TEMP TABLE tomsk_settlement_map ON COMMIT DROP AS
WITH candidates AS (
    SELECT id_settlement, id_district_or_okrug, name,
           lower(btrim(name)) = 'черемошники' AS is_microdistrict
    FROM settlement
    WHERE lower(btrim(name)) ~ '^(г[.][[:space:]]*)?томск$'
       OR lower(btrim(name)) = 'черемошники'
)
SELECT id_settlement, name, is_microdistrict,
       first_value(id_settlement) OVER (
           PARTITION BY id_district_or_okrug
           ORDER BY is_microdistrict, (name = 'г.Томск') DESC, (name = 'г. Томск') DESC, id_settlement
       ) AS target_id
FROM candidates;

WITH moved AS (
    UPDATE address a
    SET id_settlement = m.target_id,
        microdistrict_or_zone = CASE
            WHEN m.is_microdistrict AND NOT EXISTS (
                SELECT FROM regexp_split_to_table(a.microdistrict_or_zone, '[[:space:]]*[|][[:space:]]*') AS zone(part)
                WHERE lower(btrim(part)) ~ '^((микрорайон|мкр(-н)?)[.]?[[:space:]]*)?черемошники$'
            ) THEN concat_ws(' | ', nullif(btrim(a.microdistrict_or_zone), ''), 'Черемошники')
            ELSE a.microdistrict_or_zone
        END
    FROM tomsk_settlement_map m
    WHERE a.id_settlement = m.id_settlement AND (m.id_settlement <> m.target_id OR m.is_microdistrict)
    RETURNING m.is_microdistrict
)
SELECT count(*) AS moved_addresses, count(*) FILTER (WHERE is_microdistrict) AS microdistrict_addresses
FROM moved;

DELETE FROM settlement s
USING tomsk_settlement_map m
WHERE s.id_settlement = m.id_settlement AND m.id_settlement <> m.target_id;

UPDATE settlement s
SET name = 'г.Томск'
FROM tomsk_settlement_map m
WHERE s.id_settlement = m.id_settlement AND m.id_settlement = m.target_id AND s.name <> 'г.Томск';
