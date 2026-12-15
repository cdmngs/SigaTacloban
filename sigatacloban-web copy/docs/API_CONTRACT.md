# Static client API contract

This documents the REST contract used by the static client and the local FastAPI service.

## Transport

- Base URL: `API_BASE_URL` in `assets/js/api/config.js` (local backend on port 8000).
- Backend requests use JSON with `Accept: application/json`, `X-Requested-With: SigaTacloban`, and `credentials: "include"`; JSON request bodies use `Content-Type: application/json`.
- Authentication uses the server-managed session cookie. The client never assigns a role or sends a client-side bearer token.
- The shared client times out after 15 seconds by default, redirects to login on HTTP 401, and displays the server's permission message on HTTP 403.
- Successful JSON endpoints return the response body directly. `204 No Content` resolves to `undefined`.
- `USE_MOCKS` is `false`; mock implementations do not represent real users or incidents.

## Endpoints used by the client

| Service export | Method and path | Request | Expected response |
| --- | --- | --- | --- |
| `signIn(email, password)` | `POST /auth/login` | `{ email, password }` | Sets an HTTP-only session cookie |
| `getCurrentUser()` | `GET /auth/me` | — | `{ id, full_name, email, role, station_unit }` |
| `signOut()` | `POST /auth/logout` | — | `204` |
| `fetchBarangays()` | `GET /barangays` | — | `{ items: [{ id, name }] }` |
| `fetchDashboardStats()` | `GET /stats/overview` and `GET /stats/monthly` | — | Overview and Manila-grouped monthly stats |
| `fetchRiskAreas()` | `GET /risk/baseline` | — | `{ items: [...] }` risk baseline |
| `fetchRiskForDay(day)` | `GET /risk/forecast/{day}` | URL-encoded day path segment | Forecast risk array |
| `fetchMonthlyIncidents()` | `GET /incidents/monthly` | — | Monthly incident series |
| `fetchStations()` | `GET /stations` | — | `{ stations: [{ id, name, stationCode, address, barangayId, barangay, lat, lng, operational, status }] }` |
| `createStation(data)` | `POST /stations` | `{ name, station_code?, address?, barangay_id?, latitude, longitude }` | `201 { station }`; `station_planning` permission |
| `updateStation(id, data)` | `PATCH /stations/{id}` | Partial station fields | `{ station }`; `station_planning` permission |
| `deactivateStation(id)` | `POST /stations/{id}/deactivate` | — | `{ station }`; retains the station record; `station_planning` permission |
| `fetchIncidents()` | `GET /incidents?page=1&page_size=200` | — | `{ items, total, page, page_size }` |
| `listIncidents(filters, page, pageSize, sort)` | `GET /incidents` | Query: `page`, `page_size`, `sort`, `direction` | `{ items, total, page, page_size }` |
| `getIncident(id)` | `GET /incidents/{id}` | URL-encoded ID | Incident |
| `createIncident(data)` | `POST /incidents` | Incident JSON | Created incident |
| `updateIncident(id, data)` | `PATCH /incidents/{id}` | Partial incident JSON | Updated incident or `204` |
| `deleteIncident(id)` | `DELETE /incidents/{id}` | URL-encoded ID | `204` |
| `fetchWeather()` | `GET /weather/current` | — | `{ temperatureC, feelsLikeC, humidityPercent, precipitationMm, windKph, windDirection, pressureHpa, weatherCode, condition, icon, source, fetchedAt, stale, currentTime }` |
| `fetchWeatherForecast()` | `GET /weather/forecast` | — | `{ days: [{ date, label, temperatureMaxC, temperatureMinC, precipitationMm, windKph, windDirection, weatherCode, condition, icon }], source, fetched_at, stale }` |
| `fetchWeatherCorrelation(days)` | `GET /weather/history?days={days}` | URL-encoded day count | `{ items: [{ date, temperatureMeanC, precipitationMm, incidentCount }], timezone, source, fetched_at, stale, note }` |
| `fetchWeatherForecast()` | `GET /weather/forecast` | — | Forecast array |
| `fetchWeatherAnalysis()` / `fetchOpenMeteoWeather()` | `GET /weather/current` | Backend calls Open-Meteo for Tacloban, Manila timezone | `{ temperatureC, feelsLikeC, humidityPercent, precipitationMm, windKph, windDirection, pressureHpa, weatherCode, condition, icon, source, fetchedAt, stale, currentTime }` |
| `fetchWeatherRiskDays()` | `GET /weather/forecast` | — | 7-day forecast array |
| `fetchWeatherCorrelation(days)` | `GET /weather/history?days={days}` | URL-encoded day count | Correlation items joined with daily incident counts |
| `fetchTrends(period)` | `GET /stats/overview`, `GET /stats/monthly`, and `GET /risk/baseline` | Period controls the displayed month window | Derived monthly incident series and overview KPIs |
| `fetchModelEvaluation()` | `GET /models/evaluation` | — | Model-evaluation result |
| `getCoverage()` | `GET /coverage` | — | `{ available, empty_reason, configuration, summary, stations, items, underserved }`; nearest active station and estimated straight-line distance/minutes per located barangay; an empty/unavailable result when no active station exists |
| `planCoverageStation(lat, lng)` | `POST /coverage/stations/plan` | `{ lat, lng }` | `{ id, lat, lng, beforeScore, afterScore }` |
| `fetchAlerts()` | `GET /alerts` | — | Alert array |
| `listAlerts()` | `GET /alerts/operational` | — | Operational alert array; route is not implemented by the current backend |
| `acknowledgeAlert(id, user)` | `POST /alerts/{id}/acknowledge` | `{ user }` | Acknowledged alert or `204`; route is not implemented by the current backend |
| `markAllRead()` | `POST /alerts/read` | — | `204`; route is not implemented by the current backend |
| `getAlertRules()` | `GET /alerts/rules` | — | Alert rules, including `emailMinimumSeverity`, `emailCooldownHours`, and server capability `emailConfigured` |
| `saveAlertRules(nextRules)` | `PUT /alerts/rules` | Alert rule JSON; email minimum severity is `high` or `critical`, cooldown is `1`, `6`, `12`, or `24` hours | Saved rules; server validates thresholds, channels, recipients, severity, and cooldown |
| `sendAlertTestEmail()` | `POST /alerts/rules/test-email` | — | Admin-only test to the signed-in user's email; reports success or a safe configuration error |
| `listReports()` | `GET /reports` | — | `{ items: [...] }` report metadata |
| `getReport(id)` | `GET /reports/{id}` | URL-encoded ID | Saved settings and immutable data snapshot |
| `createReport(settings, generatedBy)` | `POST /reports` | `{ title, dateStart, dateEnd, areaId, sections }` | `201`; saved snapshot and PDF metadata |
| `downloadReportPdf(report)` | `GET /reports/{id}/pdf` | URL-encoded ID | Original stored PDF bytes (`application/pdf`) |
| `deleteReport(id)` | `DELETE /reports/{id}` | URL-encoded ID | `204` |
| `listUsers()` | `GET /users?page={page}&page_size=100` | — | `{ items, total, page, page_size }`; users include `is_active`, `email_alerts_enabled`, and `last_login_at_utc` |
| `listImportBatches()` | `GET /imports/incidents` | — | `{ items, max_upload_bytes }`; batch items include status, counts, timestamps, filename, and importer name |
| `uploadIncidentCsv(file)` | `POST /imports/incidents` | `multipart/form-data` file field | `{ batch_id, total, inserted, duplicates, location_updates, rejected, first_100_errors, dry_run }` |
| `downloadImportErrors(batchId)` | `GET /imports/{batchId}/errors.csv` | — | CSV attachment containing rejected source rows |
| `addUser(user)` | `POST /users` | `{ full_name, email, role, station_unit, password, is_active, email_alerts_enabled }` | Created user; `409 EMAIL_EXISTS` for duplicate email |
| `updateUser(id, updates)` | `PATCH /users/{id}` | Partial `{ full_name, role, station_unit, is_active, email_alerts_enabled }` | Updated user; `409 SELF_ADMIN_LOCKOUT` for self-demotion/deactivation or `409 LAST_ACTIVE_ADMIN` for the final active administrator |
| Admin deactivation | `POST /users/{id}/deactivate` | — | Updated user; `409 SELF_ADMIN_LOCKOUT` for self-deactivation or `409 LAST_ACTIVE_ADMIN` for the final active administrator |
| `resetUserPassword(id, password)` | `POST /users/{id}/reset-password` | `{ password }` | `{ status: "password_reset" }` |
| `listWhatIfScenarios()` | `GET /what-if/scenarios` | — | `{ items }` private scenarios for the current `run_what_if` user |
| `createWhatIfScenario(payload)` | `POST /what-if/scenarios` | `{ name, barangay_id, conditions, score }` | `201` private scenario |
| `getWhatIfScenario(id)` | `GET /what-if/scenarios/{id}` | — | Saved private scenario or `404` |
| `renameWhatIfScenario(id, name)` | `PATCH /what-if/scenarios/{id}` | `{ name }` | Renamed private scenario or `404`/`409` |
| `deleteWhatIfScenario(id)` | `DELETE /what-if/scenarios/{id}` | — | `204` or `404` |
| User deletion | Not implemented | — | No delete-user endpoint; the UI action remains disabled |
| `nominatimSearch(query, signal?)` | External `GET https://nominatim.openstreetmap.org/search` | `q`, `format=jsonv2`, `limit`, `countrycodes=ph`, bounded Tacloban `viewbox` | Nominatim result array |

### Incident fields and statistics

Incident create/update payloads use `incident_id`, `incident_datetime`, `barangay_id`, `fire_class`, `severity`, `alarm_status`, `cause`, `response_time_min`, `latitude`, `longitude`, `injured`, `fatalities`, `damage_php`, and `notes`. Unknown optional values are JSON `null`; zero is a confirmed value. Incident list filters include `alarm_status`, `min_injured`, `min_fatalities`, and `min_damage_php`.

`GET /stats/overview` returns `total_incidents`, `this_year_incidents`, `injured`, `fatalities`, `total_casualties`, `total_damage_php`, `includes_mock_fields`, and `note`. Aggregates are `null` if any contributing value is unknown; confirmed zero aggregates are `0`. `GET /stats/monthly` returns `{ items: [{ year, month, incident_count }], note }`, grouped in `Asia/Manila`.

Trends combines `/stats/overview`, `/stats/monthly`, and `/risk/baseline`; unsupported comparisons and estimates remain unknown rather than being fabricated. Keep incident timestamps in UTC and group/report dates in `Asia/Manila`.

Report creation accepts `{ title, dateStart, dateEnd, areaId, sections }`. If both dates are omitted, the server selects the last complete calendar month in `Asia/Manila`. Creation stores a statistics snapshot and paginated A4 PDF; `GET /reports/{id}` returns that snapshot and `GET /reports/{id}/pdf` returns the exact stored bytes. Unknown damage or casualty values remain unknown in the snapshot and report.

## Shared API behavior

The modules and exported function signatures are defined in `assets/js/api/`. Error responses use an `{ error: { code, message } }` envelope; the client maps these messages into the existing form and toast errors. Nominatim and Open-Meteo use their external service URLs directly. Reports are generated on the server with ReportLab; the report settings, statistics snapshot, and exact PDF bytes are stored together so preview and later downloads use the same captured data.
