# Data and ML limitations

SigaTacloban is a decision-support application. Research model scores are not operational fire forecasts. Unknown values remain unknown; they are not treated as zero.

Saved What-If entries are private planning snapshots, not fire forecasts. They restore the selected barangay and fixed planning condition values used by the current page; live weather data is fetched again when loaded.

## Data limitations

- **Cause:** Cause values in the imported BFP incident dataset are mock values. They are identified in each incident's `mock_fields`.
- **Response time:** Response-time values in the imported dataset are mock values and are identified in `mock_fields`.
- **Coordinates:** Incident coordinates in the imported dataset are mock values and are identified in `mock_fields`. Map points must not be interpreted as verified incident locations.
- **Severity:** The enriched workbook's severity labels use a researcher-defined rule and are not BFP classifications. Imported severity values are marked synthetic in `mock_fields`.
- **Barangay attribution:** Three source rows have no barangay stated; five are inferred from place names. Source names not found in the 138-row barangay reference list are retained without a `barangay_id` and excluded from barangay-level labels.
- **Weather history:** The enriched workbook's weather columns are synthetic and are not imported as weather observations. The ML dataset builder uses Open-Meteo archive records for one fixed Tacloban city-center coordinate (11.2433, 125.0039) to form a city-level monthly proxy. Old cache rows at incident-derived coordinates are retained but no longer used. This proxy is not barangay-level weather and does not capture within-city microclimates.
- **Stations and response time:** Admin and prevention roles can maintain fire-station records. Coverage is calculated from stored barangay polygon area-weighted centroids to the nearest active station using a 280 m/min straight-line assumption. It is an estimate, not observed performance or road-network travel time; without active stations, the endpoint returns an unavailable state rather than zero coverage.
- **Barangay boundaries:** Stored boundary polygons support centroid-based distance estimates, but their authoritative accuracy is not established by this application. Results inherit that limitation.
- **ML/model evaluation:** The next-calendar-month research pipeline uses 2017-2022 training, 2023 validation, and 2024-2025 test data, with month-cluster bootstrap intervals. The rebuilt 2016-2025 panel has 153 positive barangay-months; the modeled target periods contain 139 positives across train, validation, and test (about 0.93%). Results are statistically uncertain and inherit recorded-incident and attribution bias. A training run creates a draft artifact, not an approved predictor. The prediction API and operational use are out of scope.
- **Uploaded ML evaluation:** Admins and analysts can share uploaded UTF-8 CSV datasets up to 10 MB (50,000 rows and 128 columns maximum) for isolated candidate-model comparisons. The target and features are selected after upload. Duplicate rows and unusable rows are reported; blank, `NA`, `N/A`, `NULL`, and `NaN` cells are treated as missing, numeric feature gaps use the training-set median, and missing categorical values use a dedicated category. Cause, severity, response-time, and coordinate fields are documented as mock or synthetic; selecting one marks the prepared dataset and every resulting model. Artifacts are stored outside the static web directory under `data/ml-evaluation-private` by default (or `ML_EVALUATION_STORAGE_DIR`). These evaluation models are not loaded by the risk-index or alert systems and are not validated for operational use.

## Phase 1 completion checklist

- [x] Server-side authentication and role permissions are enforced by the API.
- [x] The BFP incident CSV importer validates records and is idempotent by incident ID; repeat-import tests do not create duplicates.
- [x] The 168-record BFP dataset is exercised in an isolated import-to-archive, barangay-statistics, dashboard, monthly-statistics, and saved-report test.
- [x] Incident dates are stored in UTC and grouped/displayed in Asia/Manila.
- [x] API endpoint-group role tests cover admin, prevention, operations, and analyst access.
- [x] Security tests cover SQL-injection-shaped filters, invalid and oversized uploads, CSRF, expired sessions, and login rate limiting.
- [x] Reports persist a statistics snapshot and generated PDF; repeated downloads return the stored bytes.
- [x] API request logs are structured JSON and responses include a validated `X-Request-ID`.
- [x] Setup, migration, seed, start, backup, restore, and test instructions are documented in the root README.
- [ ] Replace mock cause, response-time, and coordinate fields with verified BFP source data; retain provenance for each correction.
- [x] Replace incident-derived cache coordinates in city weather aggregation with a fixed, documented Tacloban city-center coordinate.
- [ ] Expand and validate weather coverage before treating weather as a barangay-specific predictor.
- [ ] Replace the researcher's severity rule with verified source severity labels before any severity modeling.
- [ ] Load verified fire-station locations and operational response-area/capacity data before treating estimated coverage as operationally representative.
- [ ] Obtain and load authoritative barangay boundaries before displaying area polygons.
- [x] Implement the chronological next-month academic model comparison and publish its metrics and limitations under `reports/ml/<run_id>/`.
- [ ] Validate results against a longer, independently verified incident history before presenting model output as operationally meaningful.
