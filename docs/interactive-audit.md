# Interactive control inventory

Inventory captured before the Phase 2 functional changes, from the current HTML,
page modules, shared UI modules, and API wrappers. Selectors refer to the
rendered controls; controls in modals/drawers are listed separately. “None”
means the interaction is client-side or navigational and does not call an API.

## Shared shell (all authenticated pages)

| Page/control | Selector | Expected behavior | API |
|---|---|---|---|
| Sidebar navigation | `.sidebar-nav .nav-link`, `.brand-lockup` | Navigate to role-authorized page or dashboard | Page loads call page-specific GET endpoints |
| Sidebar collapse | `.sidebar-collapse` | Toggle collapsed navigation | None |
| Mobile primary navigation | `.bottom-nav-item[href]` | Navigate to page | Page loads call page-specific GET endpoints |
| Mobile more-pages sheet | `.more-trigger`, `.more-close`, `.more-sheet-backdrop`, `.mobile-more-link` | Open/close sheet; Escape/backdrop close; navigate; restore focus | Navigation endpoints as applicable |
| Notifications | `.notification-button`, `.alerts-popover a` | Toggle notification popover, refresh items, navigate to map/alerts | `GET /notifications` |
| User menu | `.profile-trigger`, `.profile-signout`, `.mobile-signout` | Toggle menu; Escape/outside click closes; sign out | `POST /auth/logout` |
| Toast dismiss | `.toast-dismiss` | Dismiss visible toast | None |

## Page controls

| Page | Control / selector | Expected behavior | API |
|---|---|---|---|
| Dashboard | Retry button in `.query-error` | Retry dashboard load | `GET /map/risk`, `GET /incidents`, `GET /weather/current`, `GET /stats/overview`, `GET /stats/monthly` |
| Dashboard | `.dashboard-year` | Change dashboard time window and charts | `GET /stats/overview`, `GET /stats/monthly` with selected year |
| Dashboard | `.create-report-button`, risk-map links, recent incident links | Navigate to reports, map, or incident detail | Destination page GETs |
| Dashboard | Ranked-area buttons | Select/navigate to area view | Client-side/map interaction |
| Dashboard | `.dashboard-mini-map` controls | Pan/zoom and inspect risk/incident map | `GET /map/risk`, `GET /map/incidents`; map tiles |
| Risk Map | Retry button in `.risk-map-error` | Reload risk map | `GET /map/risk`, `GET /map/incidents`, `GET /map/stations`, `GET /stats/overview`, `GET /weather/current` |
| Risk Map | `.map-search-box input`, `.map-search-results [role=option]` | Search places, choose suggestion, center map | Nominatim external search |
| Risk Map | `.map-search-box button` | Center map on Tacloban | None |
| Risk Map | `.risk-map-mode-control` tabs/buttons | Switch risk/hotspot/station layers | None |
| Risk Map | `.map-year-start`, `.map-year-end` | Filter incident markers by year range | `GET /map/incidents` |
| Risk Map | `[data-layer]` checkboxes | Toggle map layers | None |
| Risk Map | `.map-empty-banner button` | Dismiss no-data message | None (session storage) |
| Risk Map | `.computed-risk-list [data-area]`, `.not-enough-data-list summary` | Select risk area / expand uncomputed areas | None |
| Risk Map | `.area-back-controls`, What-If/report links in selected-area panel | Return to controls / navigate | Destination page GETs |
| Risk Map | Map zoom/pan/markers | Inspect map | Map tiles |
| Weather | Retry button | Retry weather analysis | `GET /weather/current`, `/weather/forecast`, `/weather/history`, `/map/risk` |
| Weather | `.weather-refresh` | Refresh weather, forecast, correlation, and risk data | Same weather/risk GETs |
| Weather | `[data-period]` | Select 7/30-day correlation window | `GET /weather/history?days=...` |
| Weather | “View affected areas” link | Navigate to Risk Map | Destination page GETs |
| Trends | Retry button | Retry trend data | `GET /stats/overview`, `/stats/monthly`, `/map/risk` |
| Trends | `.period-select select` | Select year or all-time trends | `GET /stats/overview`, `/stats/monthly`, `/map/risk` |
| Trends | `.export-csv-button` | Download visible trend points as CSV | None |
| Trends | Barangay ranking links | Open selected area in Risk Map | Destination page GETs |
| What-If | `#whatif-search` | Filter boundary-backed barangay choices | `GET /weather/barangays` |
| What-If | `#whatif-area-select` | Select a barangay and update `?area=ID` | `GET /weather/barangays` |
| What-If | Retry button | Retry loading barangay data after an API error | `GET /weather/barangays` |
| What-If | `#scenario-content` | Show the selection prompt or unavailable state | Current selection and API response |
| Incidents | `.add-incident` | Open Add incident form (admin/operations only) | `GET /barangays`; submit `POST /incidents` |
| Incidents | `[data-filter=search]`, all `[data-filter]`, `.date-preset` | Search/filter records and update URL/list/map | `GET /incidents` |
| Incidents | `.reset-filters`, `.clear-filters` | Clear all active filters | `GET /incidents` |
| Incidents | `.export-incidents` | Download filtered incident CSV | Client-side rows from `GET /incidents` |
| Incidents | `[data-sort]`, `[data-page]` | Sort and paginate list | `GET /incidents` |
| Incidents | `[data-row]` | Open incident details drawer | Existing list data |
| Incidents | `.incident-side-map` zoom/pan/markers | Inspect incidents on map | `GET /map/incidents`, map tiles |
| Incidents | Drawer `.edit-incident`, `.delete-incident` | Edit or delete selected incident | `GET /barangays`; `PATCH /incidents/{id}`; `DELETE /incidents/{id}` |
| Coverage | `.coverage-search input`, suggestions, locator button | Find/select area and center coverage map | Areas from `GET /map/risk`; external place search if enabled |
| Coverage | `.coverage-mode` tabs/buttons | Switch risk/incident/station map mode | None |
| Coverage | `.coverage-rings-legend input` | Toggle 5/10/15-minute coverage rings | None |
| Coverage | `[data-area]` underserved-area buttons | Select area and center map | Data from `GET /coverage`, `/map/risk` |
| Coverage | Map controls | Pan/zoom and inspect stations/areas/incidents | `GET /coverage`, `/map/risk`, `/incidents`, `/stations` |
| Alerts | Retry button | Retry alerts/rules load | `GET /alerts`, and for authorized roles `GET /alerts/rules` |
| Alerts | `[data-tab]` | Filter All/Critical/Warnings/System | Client-side alert list |
| Alerts | `.alert-search input`, `.severity-filter` | Search/filter alert cards | Client-side alert list |
| Alerts | `.mark-read` | Mark notifications read | `POST /notifications/mark-read` |
| Alerts | `[data-expand]`, `[data-acknowledge]` | Expand details / acknowledge alert | `POST /alerts/{id}/acknowledge` |
| Alerts | Alert “View on map” links | Open related area in Risk Map | Destination page GETs |
| Reports | Retry button | Retry report and risk data | `GET /reports`, `GET /map/risk` |
| Reports | `.new-report` | Reset report-builder form | None |
| Reports | Report title, `.date-range`, `.report-area`, custom dates, `[data-section]` | Configure report snapshot | Data from `GET /map/risk` |
| Reports | `.update-preview-button`, `.export-pdf` | Save snapshot / save then download PDF | `POST /reports`, `GET /reports/{id}/pdf` |
| Reports | `[data-menu]`, `[data-preview]`, `[data-duplicate]`, `[data-download]`, `[data-delete]` | Open report actions, preview/duplicate/download/delete | `GET /reports/{id}`, `/reports/{id}/pdf`, `DELETE /reports/{id}` |
| Users | Retry button | Retry directory load (admin only) | `GET /users` |
| Users | `.add-user` | Open Add user form | `POST /users`; then `GET /users` |
| Users | `.user-search input`, `.role-filter` | Search/filter user directory | Client-side |
| Users | `[data-page]` | Paginate users | Client-side |
| Users | `[data-menu]`, `[data-edit]` | Open row menu / edit user | `PATCH /users/{id}`; then `GET /users` |
| Users | `[data-action=reset]` | Open password reset form | `POST /users/{id}/reset-password` |
| Users | `[data-status]` | Activate/deactivate another user (current user disabled) | `PATCH /users/{id}` |
| ML Evaluation | Retry button | Retry evaluation data | `GET /models/evaluation` |
| ML Evaluation | `.upload-dataset`, file chooser/dropzone, remove, Done/Cancel | Select/validate local CSV; update local dataset preparation display | No upload endpoint is implemented |
| ML Evaluation | Metric selector | Change chart metric | Client-side |
| 403/404 | “Back to dashboard” link | Navigate to Dashboard | Destination page GETs |
| Login | Email/password, remember checkbox, password visibility toggle | Validate and sign in; remember email; toggle password visibility | `POST /auth/login`, `GET /auth/me` |
| Login | Forgot-password button | Show support guidance | None |

## Dialogs, forms, and drawers

| Dialog / control | Selector | Expected behavior | API |
|---|---|---|---|
| Shared overlay close | `.modal-panel` header `button[aria-label="Close dialog"]` | Close on X; restore focus to trigger; honor dirty-form guard | None |
| Shared overlay keyboard/backdrop | Dialog Escape, Tab, backdrop | Escape/backdrop close when permitted; trap focus; restore focus | None |
| Shared overlay confirm | `.dialog-actions .button-primary`, `.dialog-actions .button-secondary` | Run confirm or cancel callback | Feature-specific |
| Add/Edit incident form | `#incident-form`, `.incident-form-actions button[type=submit]` | Validate required inputs and selected map point; submit; show inline/banner errors | `POST /incidents` or `PATCH /incidents/{id}` |
| Incident location picker | `.location-picker-map`, `.reset-location` | Pick/drag marker or reset to barangay center | Nominatim search for an unavailable center |
| Incident detail drawer | `.edit-incident`, `.delete-incident`, close/Cancel | Edit, confirm deletion, or close and restore focus | `PATCH /incidents/{id}`, `DELETE /incidents/{id}` |
| Add/Edit user form | `.user-form`, footer submit `form="{form.id}"`, `.overlay-cancel` | Validate and save, show visible errors, close/reset on reopen | `POST /users` or `PATCH /users/{id}` |
| User reset password | `.user-form [name=password]`, submit, `.overlay-cancel` | Validate length and reset selected account password | `POST /users/{id}/reset-password` |
| User deactivate confirmation | Shared confirm dialog | Confirm/cancel account deactivation | `PATCH /users/{id}` |
| Alert Rules dialog | `[data-rule]`, `[data-channel]`, `[data-quiet]`, `[data-recipient]`, `.save-rules`, `.cancel-rules` | Adjust thresholds/toggles/recipients and persist or cancel | `PUT /alerts/rules` |
| Report delete confirmation | Shared confirm dialog | Confirm/cancel deletion of selected report/PDF | `DELETE /reports/{id}` |
| Dataset upload dialog | `.upload-dropzone`, file input, `.upload-remove`, `.upload-done`, Cancel | Select/drop/remove local CSV; validate; update local preview or close | No upload endpoint is implemented |

## Initial review notes (before fixes)

- The asset versioning build step already supplies one version to HTML tags,
  local JavaScript imports, and dynamically-added stylesheets. HTML response
  cache headers and service-worker absence still require runtime verification.
- Add User submit is explicitly associated with the form via `form="{form.id}"`.
- Alert Rules Save is a `type="button"` with an attached click handler, not a
  form submit.
- Incident deletion uses the browser-native confirmation dialog. Its async
  request handler has no visible error catch.
- Alert Rules save catches failures but discards the server's message in favor
  of a generic toast.
- The ML Evaluation “Upload dataset” control only reads the selected CSV in
  the browser; it does not call an upload API or train a model.
- Coverage and Risk Map currently search names independently of a shared
  barangay ordering helper; report and What-If options originate from risk
  response order rather than the canonical barangay list.

This is a source inventory, not a claim that every control has passed browser
interaction testing. Runtime pass/fail results are recorded after the audit.

## Runtime verification

Browser verification uses real Chromium and Firefox sessions with the seeded
admin, prevention, operations, and analyst accounts. The admin page sweep
opened Dashboard, Risk Map, Weather, Trends, What-If, Incidents, Coverage,
Alerts, Reports, and Users. The page-content check found no rendered
`NaN`/`undefined`/`null` placeholders, and the settled pages had no uncaught
page errors.

| Area | Result |
|---|---|
| Add incident | Mouse click and Enter both POST successfully; the new rows appear in the list, Dashboard totals, and Risk Map API data. |
| Edit incident | A test-created incident was edited by UI, reloaded, and read back in its detail drawer. |
| Delete incident | The same test rows were deleted through the UI confirmation dialog; the final total returned to its baseline of 20. |
| Alert Rules | Cancel and Escape discard edits, Escape restores focus, Save persists after reload, and the test restores the original quiet-hours value. |
| Add User | Empty/invalid fields show inline errors; X, Cancel, Escape, focus restoration, and reopen/reset behavior pass. A temporary account was created by UI, read back after reload, then only its exact test row and generated creation-audit row were removed after authorization. |
| Role access | Navigation visibility and server authorization were checked for all four roles. Direct Users-page access redirects non-admins; Add incident is available only to admin and operations. |
| HTML caching | Live Dashboard HTML returns `Cache-Control: no-store, no-cache, must-revalidate, max-age=0`, `Pragma: no-cache`, and `Expires: 0`. |
| Service worker | No app-owned service-worker registration exists; matches found were confined to Playwright's bundled trace viewer. |

Expected API status matrix for the role checks:

| Role | GET users | GET reports | GET alert rules | PUT alert rules | GET model evaluation | POST station plan |
|---|---:|---:|---:|---:|---:|---:|
| Admin | 200 | 200 | 200 | 200 | 403 | 200 |
| Prevention | 403 | 200 | 200 | 200 | 403 | 200 |
| Operations | 403 | 403 | 200 | 403 | 403 | 403 |
| Analyst | 403 | 200 | 200 | 403 | 200 | 403 |

The What-If page now loads its boundary-backed barangay options and excluded
count from the shared `/weather/barangays` response. The Risk Map handoff
continues to use `?area=ID`; the page selects a matching ID on load and updates
the URL when a different barangay is chosen. The old simulation controls,
client-side risk estimate, and What-If-only area/scenario routes have been
removed. `Scenario data unavailable` remains for a response with no available
barangay data.

## Barangay ordering verification

The `/api/barangays` response contains 138 unique names. Incidents filter,
Add incident, and Reports area options all match the same client-sorted API
list, with no duplicate options. The actual first 10 and last 5 options were:

| Control | First 10 | Last 5 |
|---|---|---|
| Incidents filter | Brgy. 2, Brgy. 5, Brgy. 5A, Brgy. 6, Brgy. 6A, Brgy. 7, Brgy. 8, Brgy. 8A, Brgy. 12, Brgy. 13 | Brgy. 109A, Brgy. 110, El Reposo, Libertad, Nula-tula |
| Add incident | Brgy. 2, Brgy. 5, Brgy. 5A, Brgy. 6, Brgy. 6A, Brgy. 7, Brgy. 8, Brgy. 8A, Brgy. 12, Brgy. 13 | Brgy. 109A, Brgy. 110, El Reposo, Libertad, Nula-tula |
| Reports area | Brgy. 2, Brgy. 5, Brgy. 5A, Brgy. 6, Brgy. 6A, Brgy. 7, Brgy. 8, Brgy. 8A, Brgy. 12, Brgy. 13 | Brgy. 109A, Brgy. 110, El Reposo, Libertad, Nula-tula |

Both Risk Map and Coverage search were exercised with `79`, `brgy 1`, `san`,
`tac`, and `109`. `79` ranks Brgy. 79 first; `brgy 1` is naturally ordered
starting with Brgy. 12 because the current list has no Brgy. 1/10/11 entries;
`san` has no matching local barangay; `109` ranks Brgy. 109/109A first.
Nominatim supplied address suggestions for Risk Map `tac` and `79`; Coverage
search has no external address fallback. ArrowDown/Enter selects the first
suggestion, Escape closes the list, and empty queries show the no-match state.

`npm test` requires `SIGATACLOBAN_E2E_ADMIN_EMAIL` and `SEED_USER_PASSWORD`
in the environment and fails clearly when either is missing. The Python suite
does not require browser credentials. Final verification: `npm test` passed
25/25 tests with no skips; `python -m pytest` passed 60/60 tests (5 existing
Starlette deprecation warnings).

## Controls not individually exercised

The source inventory is broader than the UI actions covered by these browser
tests. Page-load and role checks are not a substitute for clicking every listed
control. The remaining controls not individually exercised include exports and
PDF/report CRUD, alert acknowledgment/mark-read, saved What-If scenarios (the
current API data is incompatible with the simulator), notification/user-menu
actions, password reset/deactivation, map layer/mode controls, and all
pagination/date-filter combinations. They remain listed for follow-up rather
than being reported as passing.
