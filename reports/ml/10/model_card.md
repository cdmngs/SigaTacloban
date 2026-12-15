# Barangay next-month fire-risk model card

## Summary

- **Run:** `10`
- **Selected classifier:** `random_forest` (selected by validation PR-AUC)
- **Target:** probability of one or more recorded fires in the next calendar month.
- **Intended use:** academic decision support only; not an operational forecast.

## Data source and provenance

The panel is derived from the BFP-source incident CSV and the Tacloban barangay reference list (panel period: 2016-01 through 2025-12). After excluding unknown, unresolved, and inferred barangay labels, it contains 158 countable incidents and 153 positive barangay-months. Synthetic cause, response time, coordinates, and severity are excluded. The city-level weather features use Open-Meteo archive values fetched for the fixed city-center coordinate (11.2433, 125.0039), not enriched-workbook weather.

## Feature construction

Each feature row is available at the end of feature month *t* and predicts the target in month *t + 1*. Predictors: `incident_count_last_1m, incident_count_last_3m, incident_count_last_6m, incident_count_last_12m, months_since_last_incident, smoothed_historical_rate, city_incident_count_last_1m, city_incident_count_last_3m, target_month_sin, target_month_cos, rainfall_total_mm, mean_temperature_max_c, mean_humidity_pct, maximum_wind_kmh, rainy_days, target_month_climatology_rainfall_total_mm, target_month_climatology_mean_temperature_max_c, target_month_climatology_mean_humidity_pct, target_month_climatology_maximum_wind_kmh, target_month_climatology_rainy_days`.

- Rolling incident counts include feature month *t* and cover 1, 3, 6, and 12 months.
- The smoothed rate uses positive barangay-months, alpha=12.0, and only information available through *t*. Its citywide prior is fixed from training targets for validation/test; training rows use an expanding prior.
- Calendar-month weather climatology is restricted to training years and observations available by *t*. **Actual target-month weather is not used**, because it is unknown at prediction time.
- Imputation and scaling are fitted inside each training pipeline: on train for validation selection, then on train+validation for the final test evaluation. Test rows never fit preprocessing statistics.
- Logistic regression uses balanced class weights and standard scaling; the random forest uses `balanced_subsample`; histogram gradient boosting uses balanced class weights. All random states are fixed at 42.
- No cause, response time, coordinates, severity, or mock/provenance-marked fields are used.

## Chronological evaluation

- **Train:** 9,936 rows; 95 positives (0.9561%)
- **Validation:** 1,656 rows; 12 positives (0.7246%)
- **Test:** 3,312 rows; 32 positives (0.9662%)

- Training target months: 2017-01 to 2022-12
- Validation target months (hyperparameter selection only): 2023-01 to 2023-12
- Test target months (one final evaluation): 2024-01 to 2025-12
- Hyperparameter grids: `{"hist_gradient_boosting": {"learning_rate": [0.05, 0.1], "max_leaf_nodes": [7, 15]}, "logistic_regression": {"C": [0.1, 1.0, 10.0]}, "random_forest": {"max_depth": [4, null], "min_samples_leaf": [2, 10]}}`

## Test results

| model | pr_auc | pr_auc_ci95_low | pr_auc_ci95_high | roc_auc | roc_auc_ci95_low | roc_auc_ci95_high | brier_score | top_5_precision_per_month | top_5_recall_per_month | top_10_precision_per_month | top_10_recall_per_month | positive_count | positive_rate | beats_baseline | pr_auc_delta_vs_baseline |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| baseline | 0.0307 | 0.0200 | 0.0548 | 0.7385 | 0.6589 | 0.8247 | 0.0095 | 0.0500 | 0.2471 | 0.0375 | 0.3549 | 32 | 0.0097 | False | 0.0000 |
| logistic_regression | 0.0139 | 0.0085 | 0.0304 | 0.6243 | 0.5113 | 0.7413 | 0.2276 | 0.0333 | 0.1490 | 0.0167 | 0.1490 | 32 | 0.0097 | False | -0.0168 |
| random_forest | 0.0188 | 0.0120 | 0.0360 | 0.6661 | 0.5617 | 0.7772 | 0.1240 | 0.0583 | 0.2373 | 0.0375 | 0.3255 | 32 | 0.0097 | False | -0.0119 |
| hist_gradient_boosting | 0.0300 | 0.0150 | 0.0808 | 0.6193 | 0.5179 | 0.7188 | 0.1099 | 0.0583 | 0.2588 | 0.0458 | 0.3471 | 32 | 0.0097 | False | -0.0007 |

PR-AUC is average precision. Classifier hyperparameters are selected on validation PR-AUC; the baseline is an untuned comparator. Confidence intervals use 1,000 valid month-cluster bootstrap resamples (95% percentile intervals). Top-k precision/recall are macro-averaged by target month.
The `beats_baseline` flag is a test-set PR-AUC point-estimate comparison; confidence-interval overlap is not represented as statistical significance.

## Limitations

- Only 168 source incidents span the full source period; barangay-month positives are sparse and the positive rate is approximately 1%.
- Records represent reported/recorded incidents, not all fire events; reporting and barangay assignment bias are possible.
- City-level weather does not represent within-city microclimates.
- The chronological test set is small, so intervals and model rankings are uncertain.
- This model is for academic demonstration and research discussion only, not dispatch, resource allocation, or public-safety operations.
