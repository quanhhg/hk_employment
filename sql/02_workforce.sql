-- Use the counts for within-sector composition. Keep the publisher's different denominator visible.
CREATE OR REPLACE VIEW hk.workforce_profile AS
WITH measures AS (
    SELECT frequency, year, quarter, period_id, age_group, sex_group,
           max(observation_value) FILTER (WHERE metric = 'employed_thousands') AS employed_k,
           max(observation_value) FILTER (WHERE metric = 'industry_share_pct') AS published_industry_share_pct
    FROM hk.workforce_observation
    GROUP BY frequency, year, quarter, period_id, age_group, sex_group
), totals AS (
    SELECT *, max(employed_k) FILTER (WHERE age_group = 'ALL_AGES' AND sex_group = 'BOTH_SEXES')
                    OVER (PARTITION BY period_id) AS sector_k,
              max(employed_k) FILTER (WHERE age_group = 'ALL_AGES')
                    OVER (PARTITION BY period_id, sex_group) AS sex_total_k
    FROM measures
)
SELECT *, 100 * employed_k / nullif(sector_k, 0) AS sector_share_pct,
       100 * employed_k / nullif(sex_total_k, 0) AS age_share_within_sex_pct,
       100 * (employed_k / nullif(lag(employed_k, CASE WHEN frequency = 'annual' THEN 1 ELSE 4 END)
               OVER w, 0) - 1) AS yoy_pct,
       CASE WHEN frequency = 'quarterly' THEN 100 * (employed_k / nullif(lag(employed_k) OVER w, 0) - 1)
            END AS qoq_pct
FROM totals WINDOW w AS (PARTITION BY frequency, age_group, sex_group ORDER BY year, quarter);

CREATE OR REPLACE VIEW hk.workforce_trend AS
WITH neighbours AS (
    SELECT frequency, year, quarter, period_id, employed_k, yoy_pct, qoq_pct,
           lag(employed_k) OVER w AS previous_k, lead(employed_k) OVER w AS next_k
    FROM hk.workforce_profile WHERE age_group = 'ALL_AGES' AND sex_group = 'BOTH_SEXES'
    WINDOW w AS (PARTITION BY frequency ORDER BY year, quarter)
)
SELECT *, CASE WHEN employed_k > previous_k AND employed_k > next_k THEN 'Local peak'
               WHEN employed_k < previous_k AND employed_k < next_k THEN 'Local trough' END AS turning_point,
       employed_k = max(employed_k) OVER (PARTITION BY frequency) AS period_high,
       employed_k = min(employed_k) OVER (PARTITION BY frequency) AS period_low
FROM neighbours;

-- Use official annual endpoints for the full history and the years shared with Part 1.
CREATE OR REPLACE VIEW hk.workforce_change AS
WITH spans AS (
    SELECT 'full history' AS span, min(year) AS first_year, max(year) AS last_year
    FROM hk.workforce_trend WHERE frequency = 'annual'
    UNION ALL
    SELECT 'shared years', min(year), max(year) FROM hk.industry_year
)
SELECT b.span, b.first_year, b.last_year, s.age_group, s.sex_group,
       s.employed_k AS first_k, e.employed_k AS last_k, e.employed_k - s.employed_k AS change_k,
       100 * (e.employed_k / nullif(s.employed_k, 0) - 1) AS growth_pct,
       s.sector_share_pct AS first_share_pct, e.sector_share_pct AS last_share_pct,
       e.sector_share_pct - s.sector_share_pct AS share_change_pp,
       100 * (e.employed_k - s.employed_k) / nullif(s.sector_k, 0) AS contribution_to_sector_growth_pp,
       e.age_share_within_sex_pct - s.age_share_within_sex_pct AS within_sex_age_share_change_pp
FROM spans b JOIN hk.workforce_profile s ON s.frequency = 'annual' AND s.year = b.first_year
JOIN hk.workforce_profile e ON e.frequency = 'annual' AND e.year = b.last_year
     AND e.age_group = s.age_group AND e.sex_group = s.sex_group;

CREATE OR REPLACE VIEW hk.workforce_sex_gap AS
SELECT f.period_id, f.year, f.quarter, f.frequency, f.employed_k AS female_k, m.employed_k AS male_k,
       f.employed_k - m.employed_k AS female_minus_male_k,
       f.sector_share_pct - m.sector_share_pct AS female_minus_male_pp
FROM hk.workforce_profile f JOIN hk.workforce_profile m USING (period_id, age_group)
WHERE f.age_group = 'ALL_AGES' AND f.sex_group = 'F' AND m.sex_group = 'M';

-- Juxtapose the two classifications by calendar year only. Neither count is a denominator for the other.
CREATE OR REPLACE VIEW hk.shared_years AS
SELECT i.year, i.va_hkd_m AS financial_va_hkd_m, i.employment AS financial_jobs,
       p.employment AS professional_support_jobs, w.employed_k AS broad_sector_employed_k
FROM hk.industry_year i JOIN hk.industry_year p ON p.year = i.year AND p.industry_code = 'ind_KEY_IND_4'
JOIN hk.workforce_trend w ON w.frequency = 'annual' AND w.year = i.year
WHERE i.industry_code = 'ind_KEY_IND_1';
