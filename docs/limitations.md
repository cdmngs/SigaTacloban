# Phase 1 limitations and completion

SigaTacloban is a decision-support application. A computed risk index is not a validated fire forecast or a machine-learning prediction. Unknown values remain unknown; they are not treated as zero.

Saved What-If entries are private planning snapshots, not fire forecasts. They restore the selected barangay and fixed planning condition values used by the current page; live weather data is fetched again when loaded.

## Data limitations

- **Cause:** Cause values in the imported BFP incident dataset are mock values. They are identified in each incident's `mock_fields`.
- **Response time:** Response-time values in the imported dataset are mock values and are identified in `mock_fields`.
- **Coordinates:** Incident coordinates in the imported dataset are mock values and are identified in `mock_fields`. Map points must not be interpreted as verified incident locations.
- **Weather history:** Current conditions and forecasts come from Open-Meteo; the historical endpoint fetches a recent archive window. A locally retained, incident-aligned weather history for 2016–2025 is not available. Weather must not be inferred for dates outside the returned series.
- **Stations and response time:** Admin and prevention roles can maintain fire-station records. Coverage is calculated from stored barangay polygon area-weighted centroids to the nearest active station using a 280 m/min straight-line assumption. It is an estimate, not observed performance or road-network travel time; without active stations, the endpoint returns an unavailable state rather than zero coverage.
- **Barangay boundaries:** Stored boundary polygons support centroid-based distance estimates, but their authoritative accuracy is not established by this application. Results inherit that limitation.
- **ML/model evaluation:** No validated model, training/evaluation dataset, or model metrics are configured. The model-evaluation endpoint returns an empty state; there are no model predictions.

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
- [ ] Establish a locally retained, validated historical weather dataset suitable for incident-date correlation.
- [ ] Load verified fire-station locations and operational response-area/capacity data before treating estimated coverage as operationally representative.
- [ ] Obtain and load authoritative barangay boundaries before displaying area polygons.
- [ ] If model evaluation is in scope, obtain an approved dataset and publish validated methodology and metrics before any model output is presented.
