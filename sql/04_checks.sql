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
