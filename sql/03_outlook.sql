-- Four transparent candidates. Only quarterly observations enter a forecast.
CREATE TEMP TABLE fc_history ON COMMIT DROP AS
SELECT year * 4 + quarter AS t,
       CASE WHEN age_group <> 'ALL_AGES' THEN 'age' WHEN sex_group <> 'BOTH_SEXES' THEN 'sex'
            ELSE 'total' END AS axis,
       CASE WHEN age_group <> 'ALL_AGES' THEN age_group WHEN sex_group <> 'BOTH_SEXES' THEN sex_group
            ELSE 'total' END AS series, employed_k
FROM hk.workforce_profile
WHERE frequency = 'quarterly' AND (age_group = 'ALL_AGES' OR sex_group = 'BOTH_SEXES');
ALTER TABLE fc_history ADD PRIMARY KEY (t, series);
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM fc_history GROUP BY t HAVING count(employed_k) <> 6)
       OR (SELECT max(t) - min(t) + 1 <> count(DISTINCT t) OR count(DISTINCT t) < 48 FROM fc_history)
    THEN RAISE EXCEPTION 'Forecast requires complete quarterly totals, ages and sexes and at least 48 quarters'; END IF;
END $$;

-- Reserve the last eight quarters. No target from a development fold can enter that holdout.
CREATE TEMP TABLE fc_origins ON COMMIT DROP AS
WITH bounds AS (SELECT min(t) AS first_t, max(t) AS last_t FROM fc_history)
SELECT 'development' AS phase, generate_series(first_t + 31, last_t - 16) AS origin FROM bounds
UNION ALL SELECT 'holdout', last_t - 8 FROM bounds
UNION ALL SELECT 'outlook', last_t FROM bounds;

CREATE TEMP TABLE fc_candidates ON COMMIT DROP AS
WITH fit AS (
    SELECT o.phase, o.origin, s.axis, s.series,
           max(s.employed_k) FILTER (WHERE s.t = o.origin) AS last_k,
           avg(s.employed_k) FILTER (WHERE s.t > o.origin - 4) AS mean4_k,
           regr_intercept(s.employed_k, s.t - o.origin)::numeric AS fitted_level,
           regr_slope(s.employed_k, s.t - o.origin)::numeric AS slope
    FROM fc_origins o JOIN fc_history s ON s.t BETWEEN o.origin - 11 AND o.origin
    GROUP BY o.phase, o.origin, s.axis, s.series
)
SELECT f.phase, f.origin, h, f.axis, f.series, m.model, m.point_k
FROM fit f CROSS JOIN generate_series(1,8) h
JOIN fc_history season ON season.series = f.series AND season.t = f.origin - 3 + mod(h - 1, 4)
CROSS JOIN LATERAL (VALUES
    ('last', f.last_k), ('seasonal', season.employed_k), ('mean4', f.mean4_k),
    ('trend12', greatest(0, f.fitted_level + h * f.slope))
) AS m(model, point_k);

-- Pick a total model on development origins alone. Prefer seasonality on an exact tie.
CREATE TEMP TABLE fc_total_model ON COMMIT DROP AS
SELECT c.model
FROM fc_candidates c JOIN fc_history y ON y.t = c.origin + c.h AND y.series = c.series
WHERE c.phase = 'development' AND c.axis = 'total'
GROUP BY c.model ORDER BY avg(abs(c.point_k - y.employed_k)),
    array_position(ARRAY['seasonal','last','mean4','trend12'], c.model) LIMIT 1;

-- Scale age and sex as separate partitions to the same total at every origin and horizon.
-- Apply this step during backtesting too. Keep the unscaled seasonal counts as a comparator.
CREATE TEMP TABLE fc_paths ON COMMIT DROP AS
WITH margins AS (
    SELECT c.*, sum(c.point_k) OVER (PARTITION BY c.origin, c.h, c.axis, c.model) AS sum_k
    FROM fc_candidates c WHERE c.axis <> 'total'
), totals AS (
    SELECT c.* FROM fc_candidates c JOIN fc_total_model m USING (model) WHERE c.axis = 'total'
)
SELECT phase, origin, h, axis, series, model, point_k FROM fc_candidates WHERE axis = 'total'
UNION ALL
SELECT g.phase, g.origin, g.h, g.axis, g.series, g.model, t.point_k * g.point_k / nullif(g.sum_k, 0)
FROM margins g JOIN totals t USING (origin, h)
UNION ALL
SELECT phase, origin, h, axis, series, 'seasonal_direct', point_k
FROM margins WHERE model = 'seasonal';

CREATE TEMP TABLE fc_errors ON COMMIT DROP AS
SELECT p.*, y.employed_k AS actual_k, p.point_k - y.employed_k AS error_k
FROM fc_paths p JOIN fc_history y ON y.t = p.origin + p.h AND y.series = p.series
WHERE p.phase IN ('development', 'holdout');

CREATE TABLE IF NOT EXISTS hk.forecast_validation (
    phase text, axis text, series text, model text, origins integer, predictions integer,
    mae_k numeric, rmse_k numeric, mape_pct numeric,
    PRIMARY KEY (phase, axis, series, model)
);
DELETE FROM hk.forecast_validation;
INSERT INTO hk.forecast_validation
SELECT phase, axis, coalesce(series, 'pooled'), model, count(DISTINCT origin), count(*),
       avg(abs(error_k)), sqrt(avg(error_k * error_k)), 100 * avg(abs(error_k) / nullif(actual_k, 0))
FROM fc_errors GROUP BY GROUPING SETS ((phase, axis, series, model), (phase, axis, model));

-- Stress-test the ranking on development data only. For age and sex, keep the
-- same total model in every scenario so the comparison isolates the breakdown.
CREATE TABLE IF NOT EXISTS hk.forecast_robustness (
    axis text, scenario text, model text, origins integer NOT NULL, predictions integer NOT NULL,
    mae_k numeric NOT NULL, mae_rank integer NOT NULL,
    PRIMARY KEY (axis, scenario, model), UNIQUE (axis, scenario, mae_rank)
);
DELETE FROM hk.forecast_robustness;
INSERT INTO hk.forecast_robustness
WITH origins AS (
    SELECT origin, (origin - 1) / 4 AS origin_year, ntile(2) OVER (ORDER BY origin) AS half
    FROM fc_origins WHERE phase = 'development'
), samples AS (
    -- Split by cutoff date or forecast horizon. Overlapping targets can occur in both halves.
    SELECT o.origin, s.scenario, s.first_h, s.last_h
    FROM origins o CROSS JOIN LATERAL (VALUES
        ('full', 1, 8), (CASE WHEN o.half = 1 THEN 'early' ELSE 'late' END, 1, 8),
        ('h1_4', 1, 4), ('h5_8', 5, 8)
    ) AS s(scenario, first_h, last_h)
    UNION ALL
    -- Omit the cutoffs in one calendar year at a time. Keep all observed history for each fit.
    SELECT o.origin, 'omit_' || y.origin_year, 1, 8
    FROM origins o CROSS JOIN (SELECT DISTINCT origin_year FROM origins) y
    WHERE o.origin_year <> y.origin_year
), scores AS (
    SELECT e.axis, s.scenario, e.model, count(DISTINCT e.origin) AS origins,
           count(*) AS predictions, avg(abs(e.error_k)) AS mae_k
    FROM samples s JOIN fc_errors e USING (origin)
    WHERE e.phase = 'development' AND e.h BETWEEN s.first_h AND s.last_h
          AND e.model <> 'seasonal_direct'
    GROUP BY e.axis, s.scenario, e.model
)
SELECT *, row_number() OVER (PARTITION BY axis, scenario ORDER BY mae_k,
       array_position(ARRAY['seasonal','last','mean4','trend12'], model)) AS mae_rank
FROM scores;

-- Only the full development ranking selects the published model. The test set
-- determines the interpretation of the fixed choice, never the choice itself.
CREATE TABLE IF NOT EXISTS hk.forecast_choice (
    axis text PRIMARY KEY, model text NOT NULL, development_mae_k numeric NOT NULL,
    holdout_mae_k numeric NOT NULL, seasonal_holdout_mae_k numeric NOT NULL, status text NOT NULL
);
DELETE FROM hk.forecast_choice;
INSERT INTO hk.forecast_choice
SELECT d.axis, d.model, d.mae_k, test.mae_k, baseline.mae_k,
       CASE WHEN test.mae_k <= baseline.mae_k THEN 'Meets seasonal benchmark'
            WHEN d.axis = 'total' THEN 'Above seasonal benchmark error'
            ELSE 'Conditional scenario' END
FROM hk.forecast_robustness d JOIN hk.forecast_validation test USING (axis, model)
JOIN hk.forecast_validation baseline ON baseline.axis = d.axis AND baseline.series = 'pooled'
     AND baseline.phase = 'holdout'
     AND baseline.model = CASE WHEN d.axis = 'total' THEN 'seasonal' ELSE 'seasonal_direct' END
WHERE d.scenario = 'full' AND d.mae_rank = 1 AND test.phase = 'holdout' AND test.series = 'pooled';

-- Read the winning margin in thousands of people. A tie has a zero margin.
CREATE OR REPLACE VIEW hk.forecast_stability AS
SELECT w.axis, w.scenario, w.origins, w.model, w.mae_k, r.model AS runner_up,
       r.mae_k AS runner_up_mae_k, r.mae_k - w.mae_k AS margin_k,
       c.model AS selected_model, w.model = c.model AS same_winner
FROM hk.forecast_robustness w JOIN hk.forecast_robustness r USING (axis, scenario)
JOIN hk.forecast_choice c USING (axis)
WHERE w.mae_rank = 1 AND r.mae_rank = 2;

-- Score every published series against its own direct seasonal baseline.
-- Keep the pooled status for context. The gap has two units and two separate tests.
CREATE TABLE IF NOT EXISTS hk.forecast_series_validation (
    axis text, series text, model text NOT NULL, holdout_mae_k numeric NOT NULL,
    seasonal_holdout_mae_k numeric NOT NULL, status text NOT NULL, pooled_status text NOT NULL,
    holdout_mae_pp numeric, seasonal_holdout_mae_pp numeric, status_pp text,
    PRIMARY KEY (axis, series),
    CHECK (series <> 'gap' OR (holdout_mae_pp IS NOT NULL AND seasonal_holdout_mae_pp IS NOT NULL
                              AND status_pp IS NOT NULL))
);
DELETE FROM hk.forecast_series_validation;
INSERT INTO hk.forecast_series_validation
WITH gap_errors AS (
    -- Subtract the male forecast from the female forecast before taking the absolute error.
    -- Use the matching observed total for actual shares and the matching seasonal total
    -- for the reference shares. Published counts can differ from their sum due to rounding.
    SELECT f.model,
           (f.point_k - m.point_k) - (f.actual_k - m.actual_k) AS error_k,
           100 * (f.point_k - m.point_k) / nullif(t.point_k, 0)
             - 100 * (f.actual_k - m.actual_k) / nullif(t.actual_k, 0) AS error_pp
    FROM fc_errors f JOIN fc_errors m USING (phase, origin, h, model)
    JOIN fc_errors t USING (phase, origin, h)
    JOIN fc_total_model selected ON t.model = CASE WHEN f.model = 'seasonal_direct'
                                                  THEN 'seasonal' ELSE selected.model END
    WHERE f.phase = 'holdout' AND f.series = 'F' AND m.series = 'M' AND t.series = 'total'
), scores AS (
    SELECT axis, series, model, mae_k, NULL::numeric AS mae_pp
    FROM hk.forecast_validation WHERE phase = 'holdout' AND series <> 'pooled'
    UNION ALL
    SELECT 'sex', 'gap', model, avg(abs(error_k)),
           CASE WHEN count(error_pp) = count(*) THEN avg(abs(error_pp)) END
    FROM gap_errors GROUP BY model
)
SELECT s.axis, s.series, s.model, s.mae_k, b.mae_k,
       CASE WHEN s.mae_k <= b.mae_k THEN 'Meets seasonal benchmark'
            WHEN s.axis = 'total' THEN 'Above seasonal benchmark error'
            ELSE 'Conditional scenario' END,
       c.status, s.mae_pp, b.mae_pp,
       CASE WHEN s.mae_pp <= b.mae_pp THEN 'Meets seasonal benchmark'
            WHEN s.mae_pp > b.mae_pp THEN 'Conditional scenario' END
FROM scores s JOIN hk.forecast_choice c USING (axis, model)
JOIN scores b ON b.axis = s.axis AND b.series = s.series
    AND b.model = CASE WHEN s.axis = 'total' THEN 'seasonal' ELSE 'seasonal_direct' END;

-- Horizon-specific 80th percentiles of absolute development errors form an empirical total band.
-- Rolling folds overlap, so achieved coverage is measured separately on the held-out quarters.
CREATE TEMP TABLE fc_band ON COMMIT DROP AS
SELECT e.h, percentile_disc(0.8) WITHIN GROUP (ORDER BY abs(e.error_k)) AS radius_k
FROM fc_errors e JOIN hk.forecast_choice c USING (axis, model)
WHERE e.axis = 'total' AND phase = 'development' GROUP BY e.h;

CREATE TABLE IF NOT EXISTS hk.forecast_path (
    phase text, period_id text, origin_id text, h integer, axis text, series text, model text,
    point_k numeric NOT NULL, actual_k numeric, lower80_k numeric, upper80_k numeric,
    share_pct numeric, status text NOT NULL, PRIMARY KEY (phase, h, series)
);
DELETE FROM hk.forecast_path;
INSERT INTO hk.forecast_path
WITH chosen AS (
    SELECT p.*, c.status, max(p.point_k) FILTER (WHERE p.axis = 'total')
               OVER (PARTITION BY phase, origin, h) AS sector_k
    FROM fc_paths p JOIN hk.forecast_series_validation c USING (axis, series, model)
    WHERE phase IN ('holdout','outlook')
)
SELECT p.phase, ((p.origin + p.h - 1) / 4)::text || 'Q' || (mod(p.origin + p.h - 1, 4) + 1),
       ((p.origin - 1) / 4)::text || 'Q' || (mod(p.origin - 1, 4) + 1),
       p.h, p.axis, p.series, p.model, p.point_k, y.employed_k,
       CASE WHEN p.axis = 'total' THEN greatest(0, p.point_k - b.radius_k) END,
       CASE WHEN p.axis = 'total' THEN p.point_k + b.radius_k END,
       100 * p.point_k / nullif(p.sector_k, 0), p.status
FROM chosen p LEFT JOIN fc_history y ON y.series = p.series AND y.t = p.origin + p.h
JOIN fc_band b USING (h);

CREATE OR REPLACE VIEW hk.forecast_sex_gap AS
SELECT f.phase, f.period_id, f.h, f.point_k - m.point_k AS female_minus_male_k,
       f.share_pct - m.share_pct AS female_minus_male_pp, v.status, v.status_pp
FROM hk.forecast_path f JOIN hk.forecast_path m USING (phase, h)
JOIN hk.forecast_series_validation v ON v.axis = f.axis AND v.series = 'gap' AND v.model = f.model
WHERE f.series = 'F' AND m.series = 'M';

-- Repeat the latest observed value for the matching quarter of the year as a reference.
CREATE OR REPLACE VIEW hk.total_outlook AS
SELECT f.*, ref.employed_k AS seasonal_reference_k
FROM hk.forecast_path f
JOIN hk.workforce_trend cut ON cut.period_id = f.origin_id AND cut.frequency = 'quarterly'
JOIN hk.workforce_trend ref ON ref.frequency = 'quarterly'
    AND 4 * ref.year + ref.quarter = 4 * cut.year + cut.quarter - 3 + mod(f.h - 1, 4)
WHERE f.axis = 'total';
