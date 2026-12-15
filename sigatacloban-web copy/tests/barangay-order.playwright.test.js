import assert from "node:assert/strict";
import test from "node:test";
import { chromium } from "playwright";
import { sortBarangays } from "../assets/js/utils/barangay-sort.js";

const baseUrl = (process.env.SIGATACLOBAN_E2E_BASE_URL || "http://127.0.0.1:8000").replace(/\/$/, "");
const email = process.env.SIGATACLOBAN_E2E_ADMIN_EMAIL;
const password = process.env.SEED_USER_PASSWORD;

async function readOptions(select) {
  return select.locator("option").evaluateAll((options) =>
    options.map((option) => ({ value: option.value, label: option.textContent.trim() })),
  );
}

async function captureSearch(page, inputSelector, resultsSelector, query) {
  const input = page.locator(inputSelector);
  const results = page.locator(resultsSelector);
  await input.fill(query);
  await page.waitForFunction((selector) => {
    const element = document.querySelector(selector);
    return element && !element.hidden && !element.textContent.includes("Searching…");
  }, resultsSelector, { timeout: 15000 });
  return results.locator('[role="option"]').allTextContents();
}

test("barangay selectors and searches share natural, query-ranked ordering", async () => {
  if (!email || !password) {
    throw new Error("Barangay browser test requires SIGATACLOBAN_E2E_ADMIN_EMAIL and SEED_USER_PASSWORD.");
  }
  const browser = await chromium.launch();
  const page = await browser.newPage();
  try {
    await page.goto(`${baseUrl}/login.html`);
    await page.getByLabel("Email address").fill(email);
    await page.locator("#password").fill(password);
    await page.getByRole("button", { name: "Sign in securely" }).click();
    await page.waitForURL("**/dashboard.html");

    await page.goto(`${baseUrl}/incidents.html`);
    await page.locator('[data-filter="barangay"]').waitFor();
    const apiBarangays = await page.evaluate(async () => {
      const response = await fetch("/api/barangays", { headers: { "X-Requested-With": "SigaTacloban" } });
      if (!response.ok) throw new Error(`Barangay API failed with ${response.status}`);
      return (await response.json()).items;
    });
    assert.equal(apiBarangays.length, 138, "The canonical API should provide all 138 official barangays");
    assert.equal(new Set(apiBarangays.map(({ name }) => name)).size, 138, "Official barangay names should be unique");
    const sortedApiNames = sortBarangays(apiBarangays).map(({ name }) => name);
    const filterOptions = await readOptions(page.locator('[data-filter="barangay"]'));
    const filterNames = filterOptions.filter(({ value }) => value !== "").map(({ label }) => label);
    assert.deepEqual(filterNames, sortedApiNames);
    assert.equal(new Set(filterNames).size, filterNames.length, "Incident filter options are unique");

    await page.locator(".add-incident").click();
    const modal = page.locator(".incident-form-modal");
    const addOptions = await readOptions(modal.locator("#incident-select-2"));
    const addNames = addOptions.filter(({ value }) => value !== "").map(({ label }) => label);
    assert.deepEqual(addNames, sortedApiNames);
    assert.equal(new Set(addNames).size, addNames.length, "Add incident options are unique");
    console.log("Barangay options", JSON.stringify({
      incidentsFirst10: filterNames.slice(0, 10),
      incidentsLast5: filterNames.slice(-5),
      addIncidentFirst10: addNames.slice(0, 10),
      addIncidentLast5: addNames.slice(-5),
    }));
    await modal.locator(".overlay-cancel").click();

    await page.goto(`${baseUrl}/reports.html`);
    const reportSelect = page.locator(".report-area");
    await reportSelect.waitFor();
    const reportOptions = await readOptions(reportSelect);
    const reportNames = reportOptions.filter(({ value }) => value !== "").map(({ label }) => label);
    assert.deepEqual(reportNames, sortedApiNames);
    console.log("Reports area", JSON.stringify({ first10: reportNames.slice(0, 10), last5: reportNames.slice(-5) }));

    for (const [route, input, results] of [
      ["risk-map", ".map-search-box input", ".map-search-results"],
      ["coverage", ".coverage-search input", ".coverage-search-results"],
    ]) {
      await page.goto(`${baseUrl}/${route}.html`);
      await page.locator(input).waitFor();
      if (route === "risk-map") await page.locator(".map-loading-veil").waitFor({ state: "detached" });
      const queries = {};
      for (const query of ["79", "brgy 1", "san", "tac", "109"]) {
        const matches = await captureSearch(page, input, results, query);
        assert.ok(matches.length <= 8, `${route} search should cap visible suggestions`);
        if (!matches.length) assert.match(await page.locator(results).innerText(), /No matching barangay|Place search is unavailable/);
        queries[query] = matches.slice(0, 5);
        if (query === "79") assert.equal(matches[0], "Brgy. 79");
        if (query === "109") assert.ok(matches[0]?.startsWith("Brgy. 109"));
      }
      await page.locator(input).fill("79");
      await page.locator(`${results} [role="option"]`).first().waitFor();
      await page.locator(input).press("ArrowDown");
      await page.locator(input).press("Enter");
      assert.equal(await page.locator(input).getAttribute("aria-expanded"), "false", `${route} Enter closes search suggestions`);
      assert.equal(
        await page.locator(input).inputValue(),
        route === "risk-map" ? "" : "Brgy. 79",
        `${route} Enter selects the first matching barangay`,
      );
      await page.locator(input).fill("san");
      await page.waitForFunction((selector) => {
        const element = document.querySelector(selector);
        return element && !element.hidden && !element.textContent.includes("Searching…");
      }, results);
      await page.locator(input).press("Escape");
      assert.equal(await page.locator(input).getAttribute("aria-expanded"), "false", `${route} Escape closes search suggestions`);
      console.log(`${route} search top-5`, JSON.stringify(queries));
    }
  } finally {
    await browser.close();
  }
});
