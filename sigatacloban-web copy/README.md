# SigaTacloban web client

The static HTML/CSS/JavaScript client is served by FastAPI on the same origin as the API. Follow the project-root [setup and run instructions](../README.md); opening these files through Live Server or `file://` will not use the configured same-origin API correctly.

The client uses the real API with `USE_MOCKS = false`. API paths and response shapes are documented in [docs/API_CONTRACT.md](./docs/API_CONTRACT.md). Front-end tests run from this directory with `npm test`. Cache-busting URLs for HTML, CSS, and JavaScript are generated from the single `ASSET_VERSION` value in `scripts/version-assets.mjs`; after bumping it, run `npm run version-assets` and verify with `npm run check:asset-versions`. The Playwright browser regression test is skipped unless `SIGATACLOBAN_E2E_STORAGE_STATE`, or both `SIGATACLOBAN_E2E_ADMIN_EMAIL` and `SIGATACLOBAN_E2E_ADMIN_PASSWORD`, are set. It targets the local app at `http://127.0.0.1:8000` by default; override this with `SIGATACLOBAN_E2E_BASE_URL`. It creates incidents dated today and 2025, checks the list/dashboard/trends/map, and deletes both, so run it only against an empty, disposable database. Install the Playwright browser once with `npx playwright install chromium`.

## Structure

- `assets/css/` — design tokens, shell, shared controls, page styles, and accessibility overrides.
- `assets/js/core/` — server-session auth, route permissions, shell, and state helpers.
- `assets/js/ui/` — shared controls, dialogs, empty states, tables, gauges, and feedback.
- `assets/js/maps/` and `assets/js/charts/` — lazy-loaded Leaflet and Chart.js helpers.
- `assets/js/api/` — REST data services and optional mock adapters.
- `assets/js/pages/` — one page module for each converted page.
- `assets/js/utils/` — CSV, formatting, DOM, risk simulation, and browser helpers.
- `assets/vendor/` — locally bundled third-party libraries and their licenses.
- `tests/` — logic and static-document checks using Node’s built-in test runner, plus an opt-in Playwright UI regression test.
- `docs/` — conversion rules, source inventory, parity notes, and the static client API contract.

Run the checks from this directory with `npm test`. No React files are used or modified by this static site.