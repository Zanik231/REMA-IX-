-- Дополняет существующую БД без удаления данных. Выполнять в транзакции.
ALTER TABLE address
    ADD COLUMN IF NOT EXISTS latitude NUMERIC(9,6) CHECK (latitude BETWEEN -90 AND 90),
    ADD COLUMN IF NOT EXISTS longitude NUMERIC(9,6) CHECK (longitude BETWEEN -180 AND 180);

-- Переносим только однозначные полные пары из паспортов объектов.
-- Различающиеся точки одного адреса требуют отдельного уточнения.
WITH points AS (
    SELECT id_address, min(latitude) AS latitude, min(longitude) AS longitude
    FROM object_profile
    WHERE latitude BETWEEN -90 AND 90 AND longitude BETWEEN -180 AND 180
    GROUP BY id_address
    HAVING count(DISTINCT (latitude, longitude)) = 1
)
UPDATE address a SET latitude=p.latitude, longitude=p.longitude
FROM points p WHERE a.id_address=p.id_address
    AND a.latitude IS NULL AND a.longitude IS NULL;

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint
                   WHERE conrelid='address'::regclass AND conname='address_coordinates_pair') THEN
        ALTER TABLE address ADD CONSTRAINT address_coordinates_pair
            CHECK ((latitude IS NULL) = (longitude IS NULL));
    END IF;
END $$;
