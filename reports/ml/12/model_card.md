# Barangay next-month fire-risk model card

## Summary

- **Run:** `12`
- **Selected model:** `random_forest`
- **Selected feature set:** `A`
- **Target:** probability of at least one recorded fire in the next calendar month.
- **Intended use:** academic decision support only; not an operational forecast.

## Pre-declared improvement round

This round was pre-declared before its implementation. The 2024-2025 test set had already been viewed after run 10; it was not used for model selection or tuning in this round. The test set was accessed only for the final one-time evaluation after rolling-origin CV selection.

## Data, provenance, and spatial features

The panel uses 138 Tacloban barangays and 120 months (2016-01 to 2025-12). Unknown, unresolved, and inferred barangay labels are excluded. Synthetic cause, response time, coordinates, severity, and all mock/provenance-marked fields are excluded. The city weather uses the fixed Tacloban City center coordinate (11.2433, 125.0039).

Spatial neighbors are built from barangay boundary polygons. `138` barangays use shared-border adjacency; `0` use nearest-three-centroid fallback. The adjacency list is saved with the artifact.

The optional `data/barangay_population.csv` file was not present, so population features were skipped. No population values were guessed.

## Feature sets and CV

The five expanding-window folds are target years 2019-2023. Each fold trains on all earlier target months and validates on that year. Hyperparameters and class weighting are selected by mean CV PR-AUC. Calibration is selected using fold Brier scores; sigmoid is preferred when positives are too few for isotonic.

| model | feature_set | mean_calibrated_pr_auc | std_calibrated_pr_auc | mean_calibrated_brier | calibration_method | class_weight |
| --- | --- | --- | --- | --- | --- | --- |
| logistic_regression | A | 0.0298 | 0.0149 | 0.0087 | sigmoid | balanced |
| random_forest | A | 0.0590 | 0.0455 | 0.0086 | sigmoid | balanced |
| hist_gradient_boosting | A | 0.0216 | 0.0225 | 0.0086 | sigmoid | balanced |
| logistic_regression | B | 0.0206 | 0.0126 | 0.0086 | sigmoid | none |
| random_forest | B | 0.0422 | 0.0465 | 0.0087 | sigmoid | none |
| hist_gradient_boosting | B | 0.0204 | 0.0107 | 0.0086 | sigmoid | balanced |
| logistic_regression | C | 0.0259 | 0.0137 | 0.0087 | sigmoid | none |
| random_forest | C | 0.0334 | 0.0213 | 0.0086 | sigmoid | balanced |
| hist_gradient_boosting | C | 0.0277 | 0.0178 | 0.0086 | sigmoid | none |
| baseline | baseline | 0.0199 | 0.0122 | 0.0087 | none | none |

- Feature set A: all Phase 3 features plus spatial neighbor features.
- Feature set B: history + spatial, no weather or climatology.
- Feature set C: history + spatial + current-month weather, no climatology.

## Final test evaluation

The selected combination was refit on all data through 2023 and evaluated once on 2024-2025.

| model | feature_set | pr_auc | pr_auc_ci95_low | pr_auc_ci95_high | roc_auc | roc_auc_ci95_low | roc_auc_ci95_high | brier_score | uncalibrated_brier_score | top_5_precision_per_month | top_5_recall_per_month | top_10_precision_per_month | top_10_recall_per_month | beats_baseline | pr_auc_delta_vs_baseline |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| logistic_regression | A | 0.0183 | 0.0119 | 0.0333 | 0.6520 | 0.5626 | 0.7486 | 0.0096 | 0.2125 | 0.0167 | 0.0314 | 0.0417 | 0.3667 | False | -0.0124 |
| random_forest | A | 0.0210 | 0.0129 | 0.0456 | 0.6683 | 0.5917 | 0.7540 | 0.0095 | 0.1367 | 0.0500 | 0.2000 | 0.0333 | 0.3176 | False | -0.0097 |
| hist_gradient_boosting | C | 0.0283 | 0.0130 | 0.0932 | 0.6510 | 0.5744 | 0.7368 | 0.0095 | 0.0096 | 0.0333 | 0.1118 | 0.0208 | 0.1412 | False | -0.0024 |
| baseline | baseline | 0.0307 | 0.0200 | 0.0548 | 0.7385 | 0.6589 | 0.8247 | 0.0095 | 0.0095 | 0.0500 | 0.2471 | 0.0375 | 0.3549 | False | 0.0000 |

Paired month-cluster bootstrap difference between the selected model and baseline:

- Difference: `-0.0097`
- 95% CI: `[-0.0295, 0.0126]`
- CI excludes zero: `False`


### Run 10 side-by-side comparison

| Model | Run 10 test PR-AUC | This run test PR-AUC |
|---|---:|---:|
| baseline | 0.0307 | 0.0307 |
| logistic_regression | 0.0139 | 0.0183 |
| random_forest | 0.0188 | 0.0210 |
| hist_gradient_boosting | 0.0300 | 0.0283 |


## Limitations

- Positive barangay-months remain sparse (approximately 1%).
- Recorded incidents are not all fires and may contain reporting/assignment bias.
- City-level weather does not represent microclimates.
- Spatial boundaries are used for adjacency, with nearest-centroid fallback only when needed.
- The test set is small and bootstrap intervals are uncertain.
- This model is academic decision support only, not an operational forecast.
