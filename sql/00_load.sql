-- Keep the CSV field order and the nullable source codes. HEADER MATCH also checks names.
CREATE TABLE IF NOT EXISTS hk.industry_observation (
    statistical_variable_code text NOT NULL, statistical_variable text NOT NULL,
    presentation_code text NOT NULL, presentation text NOT NULL, metric text NOT NULL,
    industry_code text NOT NULL, industry_name_official text NOT NULL, industry_name text NOT NULL,
    industry_level text NOT NULL, parent_industry_code text, year integer NOT NULL,
    observation_value numeric, status_code integer, status_note text, has_special_status boolean NOT NULL,
    PRIMARY KEY (industry_code, year, metric),
    CHECK (has_special_status = (status_code IS NOT NULL))
);
CREATE TABLE IF NOT EXISTS hk.workforce_observation (
    statistical_variable_code text NOT NULL, statistical_variable text NOT NULL,
    presentation_code text NOT NULL, presentation text NOT NULL, metric text NOT NULL, unit text NOT NULL,
    industry_code text NOT NULL CHECK (industry_code = '6'), industry_name text NOT NULL,
    year integer NOT NULL, quarter integer CHECK (quarter BETWEEN 1 AND 4),
    frequency text NOT NULL, period_id text NOT NULL, age_code text, age_group text NOT NULL,
    age_label text NOT NULL, sex_code text, sex_group text NOT NULL, sex_label text NOT NULL,
    observation_value numeric, status_code integer, status_note text, has_special_status boolean NOT NULL,
    PRIMARY KEY (industry_code, period_id, age_group, sex_group, metric),
    CHECK (has_special_status = (status_code IS NOT NULL)),
    CHECK ((frequency = 'annual' AND quarter IS NULL) OR
           (frequency = 'quarterly' AND quarter IS NOT NULL))
);
-- Readers keep the previous committed version if a later stage fails.
DELETE FROM hk.industry_observation;
DELETE FROM hk.workforce_observation;
\copy hk.industry_observation FROM 'data/processed/key_industries_clean.csv' WITH (FORMAT csv, HEADER MATCH, ENCODING 'UTF8')
\copy hk.workforce_observation FROM 'data/processed/workforce_demographics_clean.csv' WITH (FORMAT csv, HEADER MATCH, ENCODING 'UTF8')

-- Validate observations before the pivot. A missing measure can leave a complete
-- industry-year row with a null value, even if all 16 main rows still exist.
DO $$
BEGIN
    -- The primary key enforces uniqueness. Restrict the full domain independently
    -- so a new, misspelled key cannot replace a missing one in the row count.
    IF (SELECT count(*) FROM hk.industry_observation) <> 448
       OR EXISTS (
          SELECT 1 FROM hk.industry_observation
          WHERE year NOT BETWEEN 2021 AND 2024
             OR industry_code NOT IN (
                 SELECT 'ind_KEY_IND_' || suffix FROM unnest(ARRAY[
                     '1','2','3','4','1-4','1A','1B','1C','2A','2B','3A','3B','4A','4B',
                     '2A1','2A2','2A3','2A4','2A5','2B1','2B2','3A1','3A2','3B1','3B2','4A1','4A2','4A3'
                 ]) suffix)
             OR (metric, statistical_variable_code, presentation_code) NOT IN (
                 ('value_added','VA_KEY_AND_SELECTED_IND','Raw_M_hkd_d'),
                 ('gdp_share','VA_KEY_AND_SELECTED_IND','Prop_1dp_%_n'),
                 ('employment','EMPLOY_KEY_AND_SELECTED_IND','Raw_per_n'),
                 ('employment_share','EMPLOY_KEY_AND_SELECTED_IND','Prop_1dp_%_n'))
       ) OR EXISTS (
          SELECT 1 FROM hk.industry_observation
          GROUP BY industry_code, year, industry_level, parent_industry_code, industry_name
          HAVING count(*) <> 4
       ) OR EXISTS (
          -- The hierarchy comes from metadata. A code must keep one parent
          -- across years and a child must reference the next level up.
          SELECT 1 FROM hk.industry_observation
          GROUP BY industry_code, industry_level, parent_industry_code HAVING count(*) <> 16
       ) OR EXISTS (
          SELECT 1 FROM hk.industry_observation c
          LEFT JOIN hk.industry_observation p ON p.industry_code = c.parent_industry_code
               AND p.year = c.year AND p.metric = c.metric
          WHERE NOT CASE c.industry_level
              WHEN 'aggregate' THEN c.industry_code = 'ind_KEY_IND_1-4' AND c.parent_industry_code IS NULL
              WHEN 'main' THEN c.industry_code ~ '_[1-4]$' AND c.parent_industry_code IS NULL
              WHEN 'subindustry' THEN p.industry_level IS NOT DISTINCT FROM 'main'
              WHEN 'detail' THEN p.industry_level IS NOT DISTINCT FROM 'subindustry'
              ELSE false END
       ) THEN
        RAISE EXCEPTION 'Expected 28 industry codes x 4 years x 4 matching metrics (448 observations)';
    END IF;

    -- Status 84 represents an unpublished small amount. Status 208 describes
    -- a displayed zero share. Preserve ordinary reported zeros without a flag.
    IF EXISTS (
        SELECT 1 FROM hk.industry_observation
        WHERE (observation_value IS NULL) <> (status_code IS NOT DISTINCT FROM 84)
           OR has_special_status <> (status_note IS NOT NULL)
           OR status_code NOT IN (84, 208)
           OR (status_code = 84 AND metric <> 'value_added')
           OR (status_code = 208 AND (metric NOT IN ('gdp_share','employment_share') OR observation_value <> 0))
           OR observation_value IN ('NaN','Infinity','-Infinity')
           OR (metric IN ('gdp_share','employment_share') AND observation_value NOT BETWEEN 0 AND 100)
           OR (metric = 'employment' AND (observation_value < 0 OR observation_value <> trunc(observation_value)))
    ) THEN RAISE EXCEPTION 'Invalid industry value, unit or publication status'; END IF;

    -- The period_id must agree with its calendar fields. Annual and quarterly
    -- observations use separate keys, including the final, partial year.
    IF (SELECT count(*) FROM hk.workforce_observation) <> 2184
       OR EXISTS (
          SELECT 1 FROM hk.workforce_observation
          WHERE (frequency = 'annual' AND year NOT BETWEEN 2008 AND 2025)
             OR (frequency = 'quarterly' AND (year, quarter) NOT BETWEEN (2008, 1) AND (2026, 1))
             OR period_id <> year::text || coalesce('Q' || quarter, '')
             OR age_group NOT IN ('ALL_AGES','15-24','25-39','40_and_over')
             OR sex_group NOT IN ('BOTH_SEXES','M','F')
             OR age_code IS DISTINCT FROM nullif(age_group, 'ALL_AGES')
             OR sex_code IS DISTINCT FROM nullif(sex_group, 'BOTH_SEXES')
             OR statistical_variable_code <> 'EM'
             OR (metric, presentation_code, unit) NOT IN (
                 ('employed_thousands','Raw_K_1dp_per_n','thousand persons'),
                 ('industry_share_pct','Prop_1dp_sex_%_n','percent'))
       ) OR EXISTS (
          SELECT 1 FROM hk.workforce_observation
          GROUP BY period_id, age_group, sex_group HAVING count(*) <> 2
       ) THEN
        RAISE EXCEPTION 'Expected 91 periods x 4 age scopes x 3 sex scopes x 2 metrics (2,184 observations)';
    END IF;
    IF EXISTS (
        SELECT 1 FROM hk.workforce_observation
        WHERE (observation_value IS NULL) <> (status_code IS NOT DISTINCT FROM 6)
           OR has_special_status <> (status_note IS NOT NULL) OR status_code <> 6
           OR observation_value IN ('NaN','Infinity','-Infinity') OR observation_value < 0
           OR (metric = 'industry_share_pct' AND observation_value > 100)
    ) THEN RAISE EXCEPTION 'Invalid workforce value or publication status'; END IF;
END $$;

-- A digest of the typed rows also detects manual SQL edits. Sorting by the
-- primary key makes the digest independent of CSV order and query plans.
CREATE OR REPLACE VIEW hk.observation_digest AS
SELECT '655-82101' AS table_id, count(*) AS row_count,
       encode(sha256(convert_to(string_agg(to_jsonb(i)::text, E'\n'
           ORDER BY industry_code, year, metric), 'UTF8')), 'hex') AS loaded_hash
FROM hk.industry_observation i
UNION ALL
SELECT '210-06306', count(*),
       encode(sha256(convert_to(string_agg(to_jsonb(w)::text, E'\n'
           ORDER BY period_id, age_group, sex_group, metric), 'UTF8')), 'hex')
FROM hk.workforce_observation w;

CREATE TABLE IF NOT EXISTS hk.data_release (
    table_id text PRIMARY KEY, source_file text NOT NULL, source_hash text NOT NULL,
    metadata_hash text NOT NULL, processed_hash text NOT NULL, loaded_hash text NOT NULL,
    row_count integer NOT NULL, processed_at timestamptz NOT NULL DEFAULT transaction_timestamp()
);
-- Only the full runner can link a cleaned export to its raw file and codebook.
-- A native psql refresh in DBeaver can reuse that link for identical observations.
\if :{?release_json}
DELETE FROM hk.data_release;
INSERT INTO hk.data_release (table_id, source_file, source_hash, metadata_hash, processed_hash, loaded_hash, row_count)
SELECT r.table_id, r.source_file, r.source_hash, r.metadata_hash, r.processed_hash, d.loaded_hash, d.row_count
FROM jsonb_to_recordset(:'release_json'::jsonb) AS r(
    table_id text, source_file text, source_hash text, metadata_hash text, processed_hash text
) JOIN hk.observation_digest d USING (table_id);
DO $$
BEGIN
    IF (SELECT count(*) FROM hk.data_release) <> 2 THEN
        RAISE EXCEPTION 'The release must identify both source tables';
    END IF;
END $$;
\else
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM hk.observation_digest d LEFT JOIN hk.data_release r USING (table_id)
               WHERE d.loaded_hash IS DISTINCT FROM r.loaded_hash) THEN
        DELETE FROM hk.data_release;
        RAISE NOTICE 'SQL-only load without matching source hashes. Run python3 scripts/project.py run before publishing.';
    END IF;
END $$;
\endif
