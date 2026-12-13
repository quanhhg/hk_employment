-- A failed invariant rolls back the complete database refresh.
DO $$
BEGIN
    IF (SELECT count(*) FROM hk.industry_year WHERE industry_level = 'main') <> 16
       OR (SELECT count(*) FROM hk.industry_change WHERE industry_level = 'subindustry') <> 9
       OR (SELECT count(*) FROM hk.shared_years) <> 4
       OR (SELECT count(*) FROM hk.workforce_trend WHERE frequency = 'quarterly') <> 73
       OR (SELECT count(*) FROM hk.workforce_trend WHERE frequency = 'annual') <> 18 THEN
        RAISE EXCEPTION 'Unexpected extract coverage. Review notebook and analysis periods together.';
    END IF;
    IF EXISTS (SELECT 1 FROM hk.industry_year WHERE (gdp_share_below_threshold OR job_share_below_threshold)
               AND gdp_to_employment_share IS NOT NULL) THEN
        RAISE EXCEPTION 'Threshold-coded shares cannot give an exact share ratio';
    END IF;
    -- Direct CSV loads must meet the same rounding rules as notebook exports.
    -- Each component contributes a range, with an open upper bound for status 84.
    IF EXISTS (
        WITH amounts AS (
            SELECT industry_code, year, metric,
                   CASE WHEN industry_level = 'main' THEN 'ind_KEY_IND_1-4'
                        ELSE parent_industry_code END AS parent,
                   CASE WHEN status_code = 84 THEN 0
                        WHEN metric = 'employment' THEN greatest(0, observation_value - 50)
                        ELSE observation_value - 50 END AS lo,
                   CASE WHEN status_code = 84 THEN 50 ELSE observation_value + 50 END AS hi,
                   status_code IS NOT DISTINCT FROM 84 AS open_end
            FROM hk.industry_observation WHERE metric IN ('value_added','employment')
        ), groups AS (
            SELECT parent, year, metric, sum(lo) AS lo, sum(hi) AS hi, bool_or(open_end) AS open_end
            FROM amounts WHERE parent IS NOT NULL GROUP BY parent, year, metric
        )
        SELECT 1 FROM groups g LEFT JOIN amounts p
               ON p.industry_code = g.parent AND p.year = g.year AND p.metric = g.metric
        WHERE p.industry_code IS NULL OR p.lo > g.hi OR g.lo > p.hi
           OR (g.open_end AND p.lo = g.hi) OR (p.open_end AND g.lo = p.hi)
        UNION ALL
        SELECT 1 WHERE (SELECT count(*) FROM groups) <> 80
    ) THEN RAISE EXCEPTION 'Industry components disagree with their parent beyond rounding'; END IF;

    -- Four comparisons across sexes and three across ages per period.
    -- Withheld cells leave the relevant sum unavailable.
    IF EXISTS (
        SELECT 1 FROM hk.workforce_profile GROUP BY period_id, age_group
        HAVING count(employed_k) = 3 AND abs(sum(employed_k) FILTER (WHERE sex_group <> 'BOTH_SEXES')
              - max(employed_k) FILTER (WHERE sex_group = 'BOTH_SEXES')) > 0.15
        UNION ALL
        SELECT 1 FROM hk.workforce_profile GROUP BY period_id, sex_group
        HAVING count(employed_k) = 4 AND abs(sum(employed_k) FILTER (WHERE age_group <> 'ALL_AGES')
              - max(employed_k) FILTER (WHERE age_group = 'ALL_AGES')) > 0.20
    ) THEN RAISE EXCEPTION 'Age-by-sex counts disagree with the published margins'; END IF;
    IF EXISTS (SELECT 1 FROM hk.workforce_change WHERE age_group <> 'ALL_AGES' AND sex_group <> 'BOTH_SEXES'
               GROUP BY span HAVING count(*) <> 6)
       OR (SELECT count(*) FROM hk.workforce_change) <> 24 THEN
        RAISE EXCEPTION 'Cohort comparisons are incomplete';
    END IF;
    IF (SELECT count(*) FROM hk.forecast_path) <> 96
       OR (SELECT count(*) FROM hk.forecast_choice) <> 3
       OR EXISTS (SELECT 1 FROM hk.forecast_path WHERE (phase = 'holdout') <> (actual_k IS NOT NULL)
                  OR point_k < 0 OR share_pct IS NULL OR
                  (axis = 'total' AND (lower80_k IS NULL OR upper80_k IS NULL OR
                                       point_k NOT BETWEEN lower80_k AND upper80_k))) THEN
        RAISE EXCEPTION 'Missing or invalid forecast, holdout outcome or total band';
    END IF;
    -- The sensitivity runs diagnose the locked choice. Only the full sample
    -- can select a model, and its score must match the original pooled MAE.
    IF (SELECT count(*) FROM hk.forecast_series_validation) <> 7
       OR (SELECT count(*) FROM hk.forecast_sex_gap) <> 16
       OR (SELECT count(*) FROM hk.forecast_robustness) <> 156
       OR (SELECT count(*) FROM hk.forecast_stability) <> 39
       OR EXISTS (SELECT 1 FROM hk.forecast_robustness r
                  LEFT JOIN hk.forecast_validation v ON v.axis = r.axis AND v.model = r.model
                       AND v.phase = 'development' AND v.series = 'pooled'
                  WHERE r.scenario = 'full' AND r.mae_k IS DISTINCT FROM v.mae_k) THEN
        RAISE EXCEPTION 'Incomplete series validation or inconsistent development rankings';
    END IF;
    IF EXISTS (
        SELECT 1 FROM hk.forecast_path GROUP BY phase, h
        HAVING count(*) <> 6 OR abs(sum(point_k) FILTER (WHERE axis = 'age') -
                                       max(point_k) FILTER (WHERE axis = 'total')) > 0.000001
                             OR abs(sum(point_k) FILTER (WHERE axis = 'sex') -
                                       max(point_k) FILTER (WHERE axis = 'total')) > 0.000001
    ) THEN RAISE EXCEPTION 'Demographic forecasts do not reconcile to the total'; END IF;
    IF EXISTS (SELECT 1 FROM fc_errors WHERE error_k IS NULL)
       OR (SELECT max(origin + h) FROM fc_errors WHERE phase = 'development') >
          (SELECT min(origin) FROM fc_origins WHERE phase = 'holdout') THEN
        RAISE EXCEPTION 'Invalid development errors or data leakage into the holdout';
    END IF;
END $$;
