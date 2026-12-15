import assert from "node:assert/strict";
import test from "node:test";
import { chromium, firefox } from "playwright";

const baseUrl = (process.env.SIGATACLOBAN_E2E_BASE_URL || "http://127.0.0.1:8000").replace(/\/$/, "");
const storageState = process.env.SIGATACLOBAN_E2E_STORAGE_STATE;
const adminEmail = process.env.SIGATACLOBAN_E2E_ADMIN_EMAIL;
const adminPassword = process.env.SEED_USER_PASSWORD;

async function openIncidents(page) {
  await page.goto(`${baseUrl}/incidents.html`);
  await page.locator(".incident-count").waitFor();
  await page.locator(".incident-table-content .incident-table-scroll, .incident-empty-table, .incident-mobile-list").waitFor();
}

async function incidentCount(page) {
  const label = await page.locator(".incident-count").innerText();
  return Number(label.match(/\d+/)?.[0]);
}

async function openRiskMap(page) {
  await page.goto(`${baseUrl}/risk-map.html`);
  await page.locator(".map-loading-veil").waitFor({ state: "detached" });
}

async function waitForDashboardMap(page) {
  await page.waitForFunction(() => {
    const map = document.querySelector(".dashboard-mini-map");
    return map?.classList.contains("leaflet-container")
      && document.getElementById("vendor-markercluster")?.dataset.loaded === "true";
  }, null, { timeout: 15000 });
}

async function loadMapItems(page) {
  await openRiskMap(page);
  return page.evaluate(async () => {
    const response = await fetch("/api/map/incidents?", {
      cache: "no-store",
      headers: { "X-Requested-With": "SigaTacloban" },
    });
    if (!response.ok) throw new Error(`Map incidents request failed with ${response.status()}.`);
    return (await response.json()).items;
  });
}

async function assertIncidentMarkersMatch(page, items) {
  const coordinates = items.filter((item) => Number.isFinite(item.lat) && Number.isFinite(item.lng));
  assert.ok(coordinates.length > 0, "Risk Map receives geolocated incidents");
  await page.waitForFunction(() =>
    document.querySelectorAll(".risk-map-view .leaflet-marker-pane .leaflet-marker-icon").length > 0,
  null, { timeout: 10000 });
}

async function deleteIncidentThroughUi(page, id) {
  await openIncidents(page);
  await page.locator('[data-filter="search"]').fill(id);
  const row = page.locator("[data-row]").filter({ hasText: id });
  await row.waitFor({ state: "visible" });
  await row.click();
  page.once("dialog", (dialog) => dialog.accept());
  const deletion = page.waitForResponse((response) =>
    response.request().method() === "DELETE" && response.url().includes("/api/incidents/"),
  );
  await page.locator(".incident-detail-actions .delete-incident").click();
  const response = await deletion;
  assert.ok(response.ok(), `Delete request failed with ${response.status()}`);
  await page.locator("[data-row]").filter({ hasText: id }).waitFor({ state: "detached" });
}

async function editIncidentThroughUi(page, id) {
  await openIncidents(page);
  const row = page.locator("[data-row]").filter({ hasText: id });
  await row.click();
  await page.locator(".incident-detail-actions .edit-incident").click();
  const form = page.locator("#incident-form");
  await form.waitFor();
  await form.locator("textarea").fill("E2E edit persistence check");
  const update = page.waitForResponse((response) =>
    response.request().method() === "PATCH" && response.url().endsWith(`/api/incidents/${encodeURIComponent(id)}`),
  );
  await page.locator(".incident-form-actions button[type=submit]").click();
  const response = await update;
  assert.equal(response.status(), 200);
  await form.waitFor({ state: "detached" });

  await page.reload();
  await openIncidents(page);
  await page.locator("[data-row]").filter({ hasText: id }).click();
  await page.locator(".incident-detail-actions .edit-incident").waitFor();
  assert.match(await page.locator(".incident-detail-modal").innerText(), /E2E edit persistence check/);
}

async function submitIncident(page, id, date, method) {
  await openIncidents(page);
  await page.locator(".add-incident").click();
  const modal = page.locator(".incident-form-modal");
  await modal.locator("#incident-input-1").fill(id);
  await modal.locator("#incident-select-2").selectOption({ label: "Brgy. 101" });
  await modal.locator("#incident-select-3").selectOption({ label: "Residential" });
  await modal.locator("#incident-select-4").selectOption({ label: "High" });
  await modal.locator("#incident-input-5").fill(date);
  await modal.locator("#incident-input-8").fill("11:40");
  const map = modal.locator(".location-picker-map");
  const bounds = await map.boundingBox();
  assert.ok(bounds, "Incident location map is visible");
  await map.click({ position: { x: bounds.width / 2, y: bounds.height / 2 } });

  const creation = page.waitForResponse((response) =>
    response.request().method() === "POST" && response.url().endsWith("/api/incidents"),
  );
  if (method === "enter") {
    await modal.locator("#incident-input-1").press("Enter");
  } else {
    await modal.locator(".incident-form-actions button[type=submit]").click();
  }
  const response = await creation;
  assert.equal(response.status(), 201);
  await page.locator("[data-row]").filter({ hasText: id }).waitFor();
}

async function assertFutureDateError(page, date) {
  await openIncidents(page);
  await page.locator(".add-incident").click();
  const modal = page.locator(".incident-form-modal");
  await modal.locator("#incident-input-1").fill(`E2E-FUTURE-${Date.now()}`);
  await modal.locator("#incident-select-2").selectOption({ label: "Brgy. 101" });
  await modal.locator("#incident-select-3").selectOption({ label: "Residential" });
  await modal.locator("#incident-select-4").selectOption({ label: "High" });
  await modal.locator("#incident-input-5").fill(date);
  await modal.locator("#incident-input-8").fill("11:40");
  const map = modal.locator(".location-picker-map");
  const bounds = await map.boundingBox();
  assert.ok(bounds, "Incident location map is visible");
  await map.click({ position: { x: bounds.width / 2, y: bounds.height / 2 } });

  const validation = page.waitForResponse((response) =>
    response.request().method() === "POST" && response.url().endsWith("/api/incidents"),
  );
  await modal.locator(".incident-form-actions button[type=submit]").click();
  const response = await validation;
  assert.equal(response.status(), 422);
  const payload = await response.json();
  await modal.locator(".incident-form-error-banner:not([hidden])").waitFor();
  assert.equal(await modal.locator(".incident-form-error-banner").innerText(), payload.error.message);
  assert.equal(await modal.locator("#incident-input-5-error").innerText(), payload.error.message);
  assert.equal(await modal.locator("#incident-input-5").getAttribute("aria-invalid"), "true");
}

test("Add incident submits by mouse click and Enter in Chromium and Firefox, preserving existing records", async () => {
  if (!storageState && (!adminEmail || !adminPassword)) {
    throw new Error("Browser test requires SIGATACLOBAN_E2E_STORAGE_STATE or SIGATACLOBAN_E2E_ADMIN_EMAIL and SEED_USER_PASSWORD.");
  }
  for (const browserType of [chromium, firefox]) {
  const browser = await browserType.launch();
  const context = await browser.newContext(storageState ? { storageState } : {});
  const page = await context.newPage();
  const pendingIds = new Set();

  try {
    if (!storageState) {
      await page.goto(`${baseUrl}/login.html`);
      await page.getByLabel("Email address").fill(adminEmail);
      await page.locator("#password").fill(adminPassword);
      await page.getByRole("button", { name: "Sign in securely" }).click();
      await page.waitForURL("**/dashboard.html");
    }

    await page.goto(`${baseUrl}/dashboard.html`);
    await page.locator('[data-metric="incidents"] [data-value]').waitFor();
    await waitForDashboardMap(page);
    const baselineCount = Number(await page.locator('[data-metric="incidents"] [data-value]').innerText());
    await openIncidents(page);
    await page.waitForFunction((total) =>
      Number(document.querySelector(".incident-count")?.textContent.match(/\d+/)?.[0]) === total,
    baselineCount);
    const baselineMapItems = await loadMapItems(page);

    const today = new Intl.DateTimeFormat("en-CA", {
      timeZone: "Asia/Manila",
      year: "numeric",
      month: "2-digit",
      day: "2-digit",
    }).format(new Date());
    await assertFutureDateError(page, `${Number(today.slice(0, 4)) + 1}-01-01`);
    const incidents = [
      { id: `E2E-${Date.now()}-TODAY`, date: today, method: "click" },
      { id: `E2E-${Date.now()}-2025`, date: "2025-06-15", method: "enter" },
    ];
    for (const incident of incidents) {
      pendingIds.add(incident.id);
      await submitIncident(page, incident.id, incident.date, incident.method);
    }
    await editIncidentThroughUi(page, incidents[0].id);

    assert.equal(await incidentCount(page), baselineCount + 2);
    for (const incident of incidents) {
      await page.locator("[data-row]").filter({ hasText: incident.id }).waitFor();
    }

    await page.goto(`${baseUrl}/dashboard.html`);
    await page.locator('[data-metric="incidents"] [data-value]').waitFor();
    await waitForDashboardMap(page);
    assert.equal(Number(await page.locator('[data-metric="incidents"] [data-value]').innerText()), baselineCount + 2);
    assert.equal(await page.locator(".dashboard-year").inputValue(), "last12", "Dashboard chart defaults to the last 12 months");
    const dashboardYears = await page.locator(".dashboard-year option").allTextContents();
    assert.ok(dashboardYears.includes("Last 12 months"));
    assert.ok(dashboardYears.includes("All time"));
    assert.ok(dashboardYears.includes("2025"));
    assert.ok(dashboardYears.includes(today.slice(0, 4)));

    await page.goto(`${baseUrl}/trends.html`);
    await page.locator(".period-select select").waitFor();
    const trendYears = await page.locator(".period-select select option").allTextContents();
    assert.ok(trendYears.includes("2025"));
    assert.ok(trendYears.includes(today.slice(0, 4)));

    const mapItems = await loadMapItems(page);
    for (const incident of incidents) {
      assert.ok(mapItems.some((item) => item.id === incident.id), `${incident.id} is returned to the Risk Map`);
    }
    for (let zoom = 0; zoom < 4; zoom += 1) await page.locator(".risk-map-view .leaflet-control-zoom-in").click();
    await page.waitForTimeout(300);
    await assertIncidentMarkersMatch(page, mapItems);
    const mapYears = await page.locator(".map-year-start option").allTextContents();
    assert.ok(mapYears.includes("2025"));
    assert.ok(mapYears.includes(today.slice(0, 4)));

    for (const incident of incidents) {
      await deleteIncidentThroughUi(page, incident.id);
      pendingIds.delete(incident.id);
    }
    await openIncidents(page);
    await page.waitForFunction((total) =>
      Number(document.querySelector(".incident-count")?.textContent.match(/\d+/)?.[0]) === total,
    baselineCount);
    assert.equal(await incidentCount(page), baselineCount);

    await page.goto(`${baseUrl}/dashboard.html`);
    await page.locator('[data-metric="incidents"] [data-value]').waitFor();
    await waitForDashboardMap(page);
    assert.equal(Number(await page.locator('[data-metric="incidents"] [data-value]').innerText()), baselineCount);
  } finally {
    try {
      for (const id of pendingIds) await deleteIncidentThroughUi(page, id);
    } finally {
      await browser.close();
    }
  }
  }
});
