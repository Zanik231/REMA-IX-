-- Отдельные точки объектов. Адрес может быть общим для нескольких участков.
CREATE TABLE IF NOT EXISTS profile_cadastre_pin (
    id_profile BIGINT PRIMARY KEY REFERENCES object_profile(id_profile) ON DELETE CASCADE,
    latitude NUMERIC(9,6) NOT NULL CHECK (latitude BETWEEN -85 AND 85),
    longitude NUMERIC(9,6) NOT NULL CHECK (longitude BETWEEN -180 AND 180),
    provider TEXT NOT NULL CHECK (provider IN ('cadastre_csv', 'cadastre_confirmed')),
    revision TEXT NOT NULL,
    calculated_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()
);
