-- Геокодирование: результат и отрицательный кэш хранятся вместе с адресом.
ALTER TABLE address
    ADD COLUMN IF NOT EXISTS geocode_query TEXT,
    ADD COLUMN IF NOT EXISTS geocode_status TEXT
        CHECK (geocode_status IN ('confirmed', 'review', 'not_found')),
    ADD COLUMN IF NOT EXISTS geocode_result JSONB,
    ADD COLUMN IF NOT EXISTS geocoded_at TIMESTAMPTZ;
