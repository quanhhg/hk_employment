-- Seal the verified forecast results after all checks, in the same refresh transaction.
-- JSONB gives canonical field names and ordering. The primary keys (or their
-- equivalent for a view) give stable row ordering independent of query plans.
CREATE OR REPLACE VIEW hk.forecast_digest AS
WITH results (result_name, row_count, rows) AS (
    SELECT 'forecast_choice', count(*), jsonb_agg(to_jsonb(r) ORDER BY axis)
    FROM hk.forecast_choice r
    UNION ALL
    SELECT 'forecast_path', count(*), jsonb_agg(to_jsonb(r) ORDER BY phase, h, series)
    FROM hk.forecast_path r
    UNION ALL
    SELECT 'forecast_robustness', count(*), jsonb_agg(to_jsonb(r) ORDER BY axis, scenario, model)
    FROM hk.forecast_robustness r
    UNION ALL
    SELECT 'forecast_series_validation', count(*), jsonb_agg(to_jsonb(r) ORDER BY axis, series)
    FROM hk.forecast_series_validation r
    UNION ALL
    SELECT 'forecast_validation', count(*), jsonb_agg(to_jsonb(r) ORDER BY phase, axis, series, model)
    FROM hk.forecast_validation r
    UNION ALL
    SELECT 'forecast_sex_gap', count(*), jsonb_agg(to_jsonb(r) ORDER BY phase, h)
    FROM hk.forecast_sex_gap r
    UNION ALL
    SELECT 'forecast_stability', count(*), jsonb_agg(to_jsonb(r) ORDER BY axis, scenario)
    FROM hk.forecast_stability r
    UNION ALL
    SELECT 'total_outlook', count(*), jsonb_agg(to_jsonb(r) ORDER BY phase, h)
    FROM hk.total_outlook r
), inputs AS (
    SELECT jsonb_agg(to_jsonb(r) - 'processed_at' ORDER BY r.table_id) AS rows
    FROM hk.data_release r
    JOIN hk.observation_digest d USING (table_id, row_count, loaded_hash)
    HAVING count(*) = 2
)
SELECT result_name, row_count,
       encode(sha256(convert_to(coalesce(results.rows, '[]'::jsonb)::text, 'UTF8')), 'hex') AS result_hash,
       encode(sha256(convert_to(inputs.rows::text, 'UTF8')), 'hex') AS input_release_hash
FROM results CROSS JOIN inputs;

CREATE TABLE IF NOT EXISTS hk.forecast_release (
    result_name text PRIMARY KEY,
    row_count bigint NOT NULL CHECK (row_count >= 0),
    result_hash text NOT NULL CHECK (result_hash ~ '^[0-9a-f]{64}$'),
    input_release_hash text NOT NULL CHECK (input_release_hash ~ '^[0-9a-f]{64}$')
);

-- With changed observations in a SQL-only run, 00_load invalidates data_release.
-- In that case keep analysis queryable but leave forecast_release empty.
DELETE FROM hk.forecast_release;
INSERT INTO hk.forecast_release (result_name, row_count, result_hash, input_release_hash)
SELECT result_name, row_count, result_hash, input_release_hash
FROM hk.forecast_digest;
