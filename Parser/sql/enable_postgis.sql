-- Run in the REMA database after installing PostGIS on the PostgreSQL server.
BEGIN;
CREATE EXTENSION IF NOT EXISTS postgis;
SELECT PostGIS_Full_Version();
COMMIT;
