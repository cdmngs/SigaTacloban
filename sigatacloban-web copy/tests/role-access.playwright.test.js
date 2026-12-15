import assert from "node:assert/strict";
import { randomUUID } from "node:crypto";
import test from "node:test";
import { chromium, firefox } from "playwright";

const baseUrl = (process.env.SIGATACLOBAN_E2E_BASE_URL || "http://127.0.0.1:8000").replace(/\/$/, "");
const password = process.env.SEED_USER_PASSWORD;
const accounts = {
  admin: process.env.SIGATACLOBAN_E2E_ADMIN_EMAIL,
  prevention: process.env.SIGATACLOBAN_E2E_PREVENTION_EMAIL || "prevention@bfp.gov.ph",
  operations: process.env.SIGATACLOBAN_E2E_OPERATIONS_EMAIL || "operations@bfp.gov.ph",
  analyst: process.env.SIGATACLOBAN_E2E_ANALYST_EMAIL || "analyst@bfp.gov.ph",
};

const roleMatrix = {
  admin: { users: 200, reports: 200, rules: 200, rulesWrite: 200, evaluation: 403, planning: 200 },
  prevention: { users: 403, reports: 200, rules: 200, rulesWrite: 200, evaluation: 403, planning: 200 },
  operations: { users: 403, reports: 403, rules: 200, rulesWrite: 403, evaluation: 403, planning: 403 },
  analyst: { users: 403, reports: 200, rules: 200, rulesWrite: 403, evaluation: 200, planning: 403 },
};

const navRoutes = ["incidents", "what-if", "reports", "users", "ml-evaluation"];
const allowedRoutes = {
  admin: ["incidents", "what-if", "reports", "users"],
  prevention: ["what-if", "reports"],
  operations: ["incidents"],
  analyst: ["incidents", "reports", "ml-evaluation"],
};
const pageReadySelectors = {
  dashboard: '[data-metric="incidents"] [data-value]',
  "risk-map": ".risk-map-view",
  weather: ".weather-refresh",
  trends: ".period-select select",
  "what-if": "#whatif-area-select",
  incidents: ".incident-count",
  coverage: ".coverage-search input",
  alerts: ".alert-search input",
  reports: ".report-area",
  users: ".user-search input",
};

async function signIn(page, email) {
  await page.goto(`${baseUrl}/login.html`);
  await page.getByLabel("Email address").fill(email);
  await page.locator("#password").fill(password);
  await page.getByRole("button", { name: "Sign in securely" }).click();
  await page.waitForURL("**/dashboard.html");
}

async function apiStatus(page, method, path, body) {
  return page.evaluate(async ({ method, path, body }) => {
    const response = await fetch(`/api${path}`, {
      method,
      headers: { "X-Requested-With": "SigaTacloban", ...(body ? { "Content-Type": "application/json" } : {}) },
      ...(body ? { body: JSON.stringify(body) } : {}),
    });
    return response.status;
  }, { method, path, body });
}

async function waitForMapReady(page, selector) {
  await page.waitForFunction((mapSelector) => {
    const map = document.querySelector(mapSelector);
    return map?.classList.contains("leaflet-container")
      && document.getElementById("vendor-markercluster")?.dataset.loaded === "true";
  }, selector, { timeout: 15000 });
}

async function waitForApiIdle(inFlight) {
  const deadline = Date.now() + 15000;
  while (inFlight.size && Date.now() < deadline) {
    await new Promise((resolve) => setTimeout(resolve, 100));
  }
  assert.equal(inFlight.size, 0, "API requests should finish before navigating away from a page");
  await new Promise((resolve) => setTimeout(resolve, 300));
}

test("page availability and role authorization in Chromium and Firefox", async () => {
  if (!password || Object.values(accounts).some((email) => !email)) {
    throw new Error("Role browser tests require SEED_USER_PASSWORD and SIGATACLOBAN_E2E_ADMIN_EMAIL; other seeded account emails default to their standard addresses.");
  }

  for (const browserType of [chromium, firefox]) {
    const browser = await browserType.launch();
    try {
      for (const role of Object.keys(roleMatrix)) {
        const context = await browser.newContext();
        const page = await context.newPage();
        const errors = [];
        const networkFailures = [];
        const inFlightApiRequests = new Set();
        let currentRoute = "login";
        page.on("pageerror", (error) => errors.push(`${currentRoute}: ${error.message}`));
        page.on("request", (request) => {
          if (request.url().startsWith(`${baseUrl}/api/`)) inFlightApiRequests.add(request);
        });
        page.on("requestfinished", (request) => inFlightApiRequests.delete(request));
        page.on("requestfailed", (request) => {
          inFlightApiRequests.delete(request);
          const failure = request.failure()?.errorText || "request failed";
          if (!/ABORTED/i.test(failure)) {
            networkFailures.push(`${currentRoute}: ${request.url()} (${failure})`);
          }
        });
        page.on("response", (response) => {
          if (response.url().startsWith(`${baseUrl}/api/`) && response.status() >= 500) {
            networkFailures.push(`${currentRoute}: ${response.url()} (${response.status()})`);
          }
        });

        try {
          await signIn(page, accounts[role]);
          await waitForApiIdle(inFlightApiRequests);
          for (const route of navRoutes) {
            const link = page.locator(`.sidebar-nav a[href="${route}.html"]`);
            assert.equal(await link.count() > 0, allowedRoutes[role].includes(route), `${role} ${route} navigation visibility`);
          }

          const expected = roleMatrix[role];
          for (const [path, status] of [
            ["/users", expected.users],
            ["/reports", expected.reports],
            ["/alerts/rules", expected.rules],
            ["/models/evaluation", expected.evaluation],
          ]) {
            assert.equal(await apiStatus(page, "GET", path), status, `${role} GET ${path}`);
          }
          if (role !== "admin") {
            assert.equal(
              await apiStatus(page, "POST", "/users", {
                name: "Authorization check",
                email: `authorization-check-${randomUUID()}@bfp.gov.ph`,
                password: `Audit-${randomUUID()}aA1!`,
                role: "analyst",
                stationUnit: "Access audit",
              }),
              403,
              `${role} POST /users`,
            );
          }
          const rules = await page.evaluate(async () => {
            const response = await fetch("/api/alerts/rules", { headers: { "X-Requested-With": "SigaTacloban" } });
            return response.json();
          });
          assert.equal(await apiStatus(page, "PUT", "/alerts/rules", rules), expected.rulesWrite, `${role} PUT /alerts/rules`);
          assert.equal(
            await apiStatus(page, "POST", "/coverage/stations/plan", { lat: 11.24, lng: 125.0 }),
            expected.planning,
            `${role} POST /coverage/stations/plan`,
          );
          await waitForApiIdle(inFlightApiRequests);

          currentRoute = "incidents";
          await page.goto(`${baseUrl}/incidents.html`);
          if (role === "prevention") {
            await page.waitForURL("**/403.html");
          } else {
            await page.locator("#page-content").waitFor();
            await page.locator(".incident-empty-table, .incident-table-content .incident-table-scroll, .query-error").first().waitFor();
            assert.equal(await page.locator(".add-incident").count() > 0, ["admin", "operations"].includes(role));
          }
          await waitForApiIdle(inFlightApiRequests);

          currentRoute = "users";
          await page.goto(`${baseUrl}/users.html`);
          if (role === "admin") {
            await page.locator(".user-search input").waitFor();
            assert.equal(await page.locator(".add-user").count(), 1);
          } else {
            await page.waitForURL("**/403.html");
          }
          await waitForApiIdle(inFlightApiRequests);

          if (role === "admin") {
            for (const route of ["dashboard", "risk-map", "weather", "trends", "what-if", "incidents", "coverage", "alerts", "reports", "users"]) {
              currentRoute = route;
              await page.goto(`${baseUrl}/${route}.html`);
              if (route === "what-if") {
                await page.waitForFunction(() => document.querySelector("#whatif-area-select, .shared-empty-state, #page-content .query-error"), null, { timeout: 15000 });
                assert.equal(
                  await page.locator("#page-content .query-error").count(),
                  0,
                  "What-If should render its intentional empty state, not a load error",
                );
              } else {
                await page.locator(pageReadySelectors[route]).waitFor({ timeout: 15000 });
              }
              if (route === "risk-map") await page.locator(".map-loading-veil").waitFor({ state: "detached" });
              if (route === "dashboard") await waitForMapReady(page, ".dashboard-mini-map");
              if (route === "coverage") await waitForMapReady(page, ".coverage-map-view");
              await waitForApiIdle(inFlightApiRequests);
              const text = await page.locator("#page-content").innerText();
              assert.doesNotMatch(text, /\b(?:NaN|undefined|null)\b/, `${route} should not render invalid placeholder values`);
            }
          }
          assert.deepEqual(errors, [], `${role} browser page errors; network failures: ${networkFailures.join("; ")}`);
        } finally {
          await context.close();
        }
      }
    } finally {
      await browser.close();
    }
  }
});
