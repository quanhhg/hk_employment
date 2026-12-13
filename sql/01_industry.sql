-- One row per industry code and year. Codes distinguish repeated names and levels.
CREATE OR REPLACE VIEW hk.industry_year AS
WITH levels AS (
    SELECT industry_code, industry_name, industry_level, parent_industry_code, year,
           max(observation_value) FILTER (WHERE metric = 'value_added') AS va_hkd_m,
           max(observation_value) FILTER (WHERE metric = 'employment') AS employment,
           max(observation_value) FILTER (WHERE metric = 'gdp_share') AS gdp_share_pct,
           max(observation_value) FILTER (WHERE metric = 'employment_share') AS employment_share_pct,
           bool_or(metric = 'gdp_share' AND status_code IS NOT DISTINCT FROM 208) AS gdp_share_below_threshold,
           bool_or(metric = 'employment_share' AND status_code IS NOT DISTINCT FROM 208) AS job_share_below_threshold
    FROM hk.industry_observation
    GROUP BY industry_code, industry_name, industry_level, parent_industry_code, year
), ratios AS (
    SELECT *, va_hkd_m * 1000000 / nullif(employment, 0) AS va_per_worker_hkd,
           CASE WHEN NOT (gdp_share_below_threshold OR job_share_below_threshold)
                THEN gdp_share_pct / nullif(employment_share_pct, 0) END AS gdp_to_employment_share
    FROM levels
)
SELECT industry_code, industry_name, industry_level, parent_industry_code, year, va_hkd_m,
       employment, gdp_share_pct, employment_share_pct, va_per_worker_hkd, gdp_to_employment_share,
       100 * (va_hkd_m / nullif(lag(va_hkd_m) OVER w, 0) - 1) AS va_yoy_pct,
       100 * (employment / nullif(lag(employment) OVER w, 0) - 1) AS employment_yoy_pct,
       100 * (va_per_worker_hkd / nullif(lag(va_per_worker_hkd) OVER w, 0) - 1) AS va_per_worker_yoy_pct,
       gdp_share_below_threshold, job_share_below_threshold
FROM ratios WINDOW w AS (PARTITION BY industry_code ORDER BY year);

-- The selected extract spans three elapsed annual growth intervals.
CREATE OR REPLACE VIEW hk.industry_change AS
WITH bounds AS (SELECT min(year) AS first_year, max(year) AS last_year FROM hk.industry_year)
SELECT e.industry_code, e.industry_name, e.industry_level, e.parent_industry_code,
       s.year AS first_year, e.year AS last_year, e.va_hkd_m, e.employment,
       e.gdp_share_pct, e.employment_share_pct, e.va_per_worker_hkd, e.gdp_to_employment_share,
       e.va_hkd_m - s.va_hkd_m AS va_change_hkd_m, e.employment - s.employment AS jobs_change,
       100 * (e.va_hkd_m / nullif(s.va_hkd_m, 0) - 1) AS va_growth_pct,
       100 * (power(e.va_hkd_m / nullif(s.va_hkd_m, 0), 1.0 / nullif(e.year - s.year, 0)) - 1) AS va_cagr_pct,
       100 * (e.employment / nullif(s.employment, 0) - 1) AS employment_growth_pct,
       CASE WHEN NOT (s.gdp_share_below_threshold OR e.gdp_share_below_threshold)
            THEN e.gdp_share_pct - s.gdp_share_pct END AS gdp_share_change_pp,
       CASE WHEN NOT (s.job_share_below_threshold OR e.job_share_below_threshold)
            THEN e.employment_share_pct - s.employment_share_pct END AS employment_share_change_pp,
       100 * (e.va_per_worker_hkd / nullif(s.va_per_worker_hkd, 0) - 1) AS va_per_worker_growth_pct,
       CASE WHEN s.va_hkd_m IS NULL OR e.va_hkd_m IS NULL OR s.employment IS NULL OR e.employment IS NULL
                THEN 'Insufficient observations'
            WHEN e.va_hkd_m = s.va_hkd_m OR e.employment = s.employment THEN 'At least one measure flat'
            WHEN e.va_hkd_m > s.va_hkd_m AND e.employment > s.employment THEN 'VA and jobs up'
            WHEN e.va_hkd_m > s.va_hkd_m THEN 'VA up, jobs down'
            WHEN e.employment > s.employment THEN 'VA down, jobs up'
            ELSE 'VA and jobs down' END AS historical_momentum,
       -- A recovery in the final year can coexist with a loss over the full period.
       e.year - 1 AS recent_start_year,
       e.va_yoy_pct AS recent_va_yoy_pct,
       e.employment_yoy_pct AS recent_employment_yoy_pct,
       e.va_per_worker_yoy_pct AS recent_va_per_worker_yoy_pct,
       CASE WHEN e.va_yoy_pct IS NULL OR e.employment_yoy_pct IS NULL THEN 'Insufficient observations'
            WHEN e.va_yoy_pct = 0 OR e.employment_yoy_pct = 0 THEN 'At least one measure flat'
            WHEN e.va_yoy_pct > 0 AND e.employment_yoy_pct > 0 THEN 'VA and jobs up'
            WHEN e.va_yoy_pct > 0 THEN 'VA up, jobs down'
            WHEN e.employment_yoy_pct > 0 THEN 'VA down, jobs up'
            ELSE 'VA and jobs down' END AS recent_momentum
FROM bounds b JOIN hk.industry_year s ON s.year = b.first_year
JOIN hk.industry_year e ON e.industry_code = s.industry_code AND e.year = b.last_year;
