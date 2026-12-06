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
