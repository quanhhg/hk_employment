# Hong Kong's Key Industries

How do economic contribution and employment compare across Hong Kong's four key industries? How has the workforce of finance and related business services changed, and how accurately can eight quarters of employment be projected?

## Key findings

- **Industry performance.** From 2021 to 2024, nominal value added in Hong Kong's financial services industry rose **39.9%** while employment fell **4.5%**.
- **Workforce composition.** In the broader survey sector covering financing, insurance, real estate, professional and business services, workers aged 40 and over accounted for **52.7%** of employment in 2008 and **63.4%** in 2025.
- **Forecast validation.** For total employment in that broader sector, the last-value model had the lowest mean absolute error (MAE) during development. Across the eight held-out quarters from 2024Q2 to 2026Q1, its MAE was **15.56 thousand people**, compared with **10.76 thousand** for the seasonal baseline.

[Read the full project report (PDF)](reports/hk_employment_report.pdf)

### What the averages hide

Trading and logistics ended 2024 **9.57% below** its 2021 nominal VA. In the final year, VA grew **7.39%** while employment fell **3.68%**. The four-year comparison alone misses this partial recovery.

The pooled sex forecast had a higher holdout MAE than the seasonal reference. The result differed by group. For men, MAE was **6.42 vs 9.70 thousand**. For women, it was **18.83 vs 13.86 thousand**. The female-minus-male gap also missed its own benchmark, at **22.13 vs 19.96 thousand**.

## Run in VS Code

Open the `hk_employment` folder. Use **Terminal → Run Build Task** (on macOS, **⌘⇧B**). The default task **HK employment: refresh analysis and PDF** runs the original two notebooks, refreshes PostgreSQL and writes the English report to `~/Documents/Document/personal project/hk_employment/hk_employment_report.pdf`. The equivalent command in the workspace terminal is

```sh
python3 scripts/project.py run
```

Open **PostgreSQL → Hong Kong employment** in the VS Code sidebar to run queries. **Terminal → Run Task → HK employment: open PostgreSQL terminal** opens an interactive psql session in the same database. **HK employment: stop project database** shuts down this project's server. The next refresh or terminal task starts it again.

The workspace profile uses a private Unix socket in `.local/socket`, port `55432`, database `hk_employment` and the current owner's macOS account. The server accepts local socket connections using peer authentication. Its files and notebook logs live in `.local/`. The workspace settings match this project path and account. If you move the checkout or run it under a different account, update the profile's `server` and `user` in `.vscode/settings.json`.

For DBeaver or Tableau on the same machine, start the server with `python3 scripts/project.py start` and connect to host `127.0.0.1`, port `55432`, database `hk_employment`, using the database owner's username and PostgreSQL password. TCP connections use SCRAM password authentication. On a fresh setup, open `python3 scripts/project.py sql` and use `\password` to set the current database user's password, then `\q` to exit. After changing the server's startup options, run `python3 scripts/project.py stop` followed by `python3 scripts/project.py start` to apply them.

The runner uses PostgreSQL 15 or later and Python 3.10 or later with pandas, IPython and ReportLab. On this Mac it finds Postgres.app automatically. It can also use PostgreSQL on PATH or a binary directory set in `HK_PG_BIN`. The build task uses the selected VS Code Python interpreter. For a fresh Python environment, install the packages in `requirements.txt` and select that environment in VS Code. When ReportLab is available in the bundled Codex Python runtime, the runner can use it to render the report.

To choose a different report destination, use `python3 scripts/project.py run --report /path/to/report.pdf`.

## Analysis

| Part | Question and method | PostgreSQL results |
| --- | --- | --- |
| 1. Industry performance | Compare nominal VA, employment, shares, CAGR and VA per worker for four industries and nine direct subindustries. Contrast 2021–2024 performance with 2023–2024 momentum. | `hk.industry_year`, `hk.industry_change` |
| 2. Workforce transformation | Describe the broader finance and business-services sector. Use official annual figures, quarterly YoY and QoQ, levels and turning points. Compare age, sex and six age-by-sex groups over the full annual history and the years shared with Part 1. | `hk.workforce_trend`, `hk.workforce_profile`, `hk.workforce_change`, `hk.workforce_sex_gap`, `hk.shared_years` |
| 3. Outlook | Compare four models at 26 historical cutoffs. Reconcile age and sex separately to the total. Assess sensitivity on development data, then score each series over eight held-out quarters. | `hk.forecast_validation`, `hk.forecast_choice`, `hk.forecast_stability`, `hk.forecast_series_validation`, `hk.total_outlook`, `hk.forecast_path`, `hk.forecast_sex_gap` |

### Queries to try

```sql
-- Part 1. Compare endpoint changes with the latest year-on-year rates.
SELECT industry_name, va_growth_pct, employment_growth_pct, va_cagr_pct,
       va_per_worker_growth_pct, historical_momentum, recent_momentum,
       recent_va_yoy_pct, recent_employment_yoy_pct, recent_va_per_worker_yoy_pct
FROM hk.industry_change
WHERE industry_level = 'main'
ORDER BY va_hkd_m DESC;

-- Part 2. The six mutually exclusive groups within the broad survey sector.
SELECT age_group, sex_group, first_k, last_k, share_change_pp,
       contribution_to_sector_growth_pp
FROM hk.workforce_change
WHERE span = 'full history' AND age_group <> 'ALL_AGES' AND sex_group <> 'BOTH_SEXES'
ORDER BY change_k DESC;

-- Part 3. Read the validation status alongside the projected level.
SELECT period_id, round(point_k, 1) AS total_thousands,
       round(seasonal_reference_k, 1) AS seasonal_thousands,
       round(lower80_k, 1) AS lower_thousands, round(upper80_k, 1) AS upper_thousands, status
FROM hk.total_outlook
WHERE phase = 'outlook'
ORDER BY h;

-- Each row is scored against its own seasonal reference. The gap also has a share error.
SELECT series, round(holdout_mae_k, 2) AS mae_k,
       round(seasonal_holdout_mae_k, 2) AS seasonal_k, status, pooled_status,
       round(holdout_mae_pp, 2) AS gap_mae_pp, status_pp
FROM hk.forecast_series_validation
ORDER BY axis, series;

-- Which development subsets change the ranking?
SELECT axis, scenario, selected_model, model AS subset_winner, runner_up,
       round(margin_k, 3) AS margin_k
FROM hk.forecast_stability
WHERE scenario = 'full' OR NOT same_winner
ORDER BY axis, scenario;
```

## Data and interpretation

The raw CSV and its companion metadata for each table are in `data/raw/`. The notebooks read official labels, units, industry relationships and publication notes from the metadata. They validate source keys and values and replace each CSV in `data/processed/` after an exact read-back check.

- **Table 655-82101** covers 2021–2024 in this extract. VA is in current HK$ million and employment in persons. Use hierarchy levels to avoid double counting. VA per worker is a nominal output measure. [Official industry table](https://www.censtatd.gov.hk/en/web_table.html?id=655-82101)
- **Table 210-06306** covers 2008–2025 annually and 2008Q1–2026Q1 quarterly. Counts are in thousands. Sector 6 includes financing, insurance, real estate, professional and business services. Within-sector composition divides subgroup employment by the sector total. The published share uses all Hong Kong industries in the same age and sex group as its denominator. [Official workforce table](https://www.censtatd.gov.hk/en/web_table.html?id=210-06306)
- **Forecast evaluation.** Develop models using overlapping eight-step paths, choose by mean absolute error, and test on 2024Q2–2026Q1. MAPE excludes zero actuals. The empirical band uses the 80th percentile of historical absolute errors separately at each horizon. Use `hk.forecast_choice` for selected-model and baseline errors. Demographic breakdowns that miss the seasonal benchmark on the test are labelled conditional scenarios.

### Model stability

`hk.forecast_robustness` ranks four candidates in 13 development scenarios per axis. Only the full sample chooses the published model. The other comparisons split the 26 cutoffs in half, compare horizons 1–4 with 5–8 and omit each cutoff year in turn. Each fit retains its past observations. The demographic comparisons hold the selected total model fixed. Overlapping windows limit how independently the results can be interpreted.

The sex model's development MAE was about 54 people lower than the runner-up's. Omitting the 2020 cutoffs changes the winner to the four-quarter mean. The holdout remains separate from these comparisons. Each series in `hk.forecast_path` carries its own validation status. The sex gap is computed before taking absolute errors and scored in both thousands of people and percentage points.

### Data quality and reproducibility

1. **Reconcile totals.** The industry notebook checks 80 sums of direct components, including the four-industry aggregate. Each term allows for rounding to HK$100 million or 100 people. A status 84 amount stays blank and contributes the interval from zero to under HK$50 million. The workforce notebook checks seven age and sex totals per period, 637 comparisons in this extract. A two-part sum allows 0.15 thousand and a three-part sum 0.20 thousand. Withheld cells make the affected sum unavailable.
2. **Validate the load.** The runner stages both input pairs and their clean exports. Before aggregation, `sql/00_load.sql` checks keys, codes, metrics, periods, values and status rules for 448 industry and 2,184 workforce observations. `sql/04_checks.sql` rechecks totals, time separation, forecast rankings and reconciliation. A SQL failure rolls back the whole refresh. The runner replaces the processed exports after SQL succeeds.
3. **Verify the release.** `hk.data_release` records SHA-256 hashes for both raw CSVs, both codebooks and both processed exports, along with row counts and hashes of the loaded observations. After the SQL checks, `hk.forecast_release` records the row count and SHA-256 hash for each of the five forecast tables and three public forecast views, linked to the same input release. The PDF generator recomputes the forecast hashes in the same read-only snapshot and stops on a mismatch. Run `python3 scripts/project.py run` for new inputs or after a mismatch.

The SQL entry point is `sql/refresh.sql`. Run `SELECT * FROM hk.forecast_release ORDER BY result_name` to inspect the full fingerprints. A native psql refresh from DBeaver can reuse the release record for identical observations. A SQL-only load with different observations clears both release records until the full runner verifies the sources. When extending the extract, review expected coverage in the notebooks, SQL checks and reporting examples together.
