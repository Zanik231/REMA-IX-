BEGIN;

-- Geography expression index used by the commercial radius search.
-- Idempotent so the migration can be replayed safely.
CREATE INDEX IF NOT EXISTS object_profile_geog_gix
    ON public.object_profile
    USING gist (
        (
            ST_SetSRID(
                ST_MakePoint(longitude::float8, latitude::float8),
                4326
            )::geography
        )
    )
    WHERE latitude IS NOT NULL AND longitude IS NOT NULL;

COMMIT;
