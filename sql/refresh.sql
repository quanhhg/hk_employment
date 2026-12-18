-- Run from the project root with psql --single-transaction -v ON_ERROR_STOP=1.
SELECT pg_advisory_xact_lock(65582101, 21006306);
CREATE SCHEMA IF NOT EXISTS hk;
SET LOCAL search_path = hk, pg_catalog;
\ir 00_load.sql
\ir 01_industry.sql
\ir 02_workforce.sql
\ir 03_outlook.sql
\ir 04_checks.sql
\ir 05_forecast_release.sql
