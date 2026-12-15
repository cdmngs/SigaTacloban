import assert from "node:assert/strict";
import test from "node:test";
import { getUserInitials } from "../assets/js/core/auth.js";
import { filterNavigationGroups, rolePermissions } from "../assets/js/core/permissions.js";
import { filterIncidents, serializeIncident } from "../assets/js/api/incidentsPartA.js";
import { normalizeIncident } from "../assets/js/api/incidents.js";
import { toCsv } from "../assets/js/utils/csv.js";
import { fetchBarangays } from "../assets/js/api/barangays.js";
import { addDaysInManila, formatDateInManila, formatTimeInManila } from "../assets/js/utils/date.js";
import { computeWeatherScenarios } from "../assets/js/utils/weather-scenarios.js";
import { formatFileSize, validateCsvFile } from "../assets/js/utils/import-csv.js";
import { buildWhatIfScenarioPayload, whatIfScenarioSignature } from "../assets/js/utils/what-if-storage.js";
import { canManageStations } from "../assets/js/pages/coverage.js";
import { coverageRingRadiusMeters } from "../assets/js/maps/layers.js";

test("ML approval capability is limited to administrators", () => {
  assert.equal(rolePermissions.admin.capabilities.modelEvaluation, true);
  assert.equal(rolePermissions.admin.capabilities.modelApprove, true);
  assert.equal(rolePermissions.analyst.capabilities.modelEvaluation, true);
  assert.equal(rolePermissions.analyst.capabilities.modelApprove, false);
  assert.equal(rolePermissions.operations.capabilities.modelApprove, false);
});

test("user initials derive from the server-provided name", () => {
  assert.equal(getUserInitials("Tacloban Administrator"), "TA");
  assert.equal(getUserInitials("Analyst"), "AN");
});

test("incident CSV validation follows the server-provided limit", () => {
  const limit = 10 * 1024 * 1024;
  assert.equal(validateCsvFile(null, limit).valid, false);
  assert.equal(validateCsvFile({ name: "empty.csv", size: 0, type: "text/csv" }, limit).message, "The selected CSV file is empty.");
  assert.equal(validateCsvFile({ name: "records.txt", size: 100, type: "text/plain" }, limit).message, "Choose a CSV file.");
  assert.equal(validateCsvFile({ name: "records.csv", size: limit + 1, type: "text/csv" }, limit).message, "File must be 10 MB or smaller.");
  assert.deepEqual(validateCsvFile({ name: "records.csv", size: limit, type: "text/csv" }, limit), { valid: true, message: "" });
  assert.equal(formatFileSize(1536), "1.5 KB");
});

test("What-If payload stores reloadable planning inputs", () => {
  const payload = buildWhatIfScenarioPayload(
    "  Typhoon Planning  ",
    "101",
    { high_temp: 33, low_humidity: 80, low_rain: 1, strong_wind: 20, forecast_days: 7 },
    72.5,
  );
  assert.equal(payload.name, "Typhoon Planning");
  assert.equal(payload.barangay_id, 101);
  assert.deepEqual(payload.conditions, {
    high_temp: 33,
    low_humidity: 80,
    low_rain: 1,
    strong_wind: 20,
    forecast_days: 7,
  });
  assert.equal(payload.score, 72.5);
  assert.equal(
    whatIfScenarioSignature(payload),
    whatIfScenarioSignature(buildWhatIfScenarioPayload("Other name", 101, payload.conditions, null)),
  );
});

test("incident import capability mirrors manage_incidents roles", () => {
  assert.equal(rolePermissions.admin.capabilities.importIncidents, true);
  assert.equal(rolePermissions.operations.capabilities.importIncidents, true);
  assert.equal(rolePermissions.analyst.capabilities.importIncidents, false);
  assert.equal(rolePermissions.prevention.capabilities.importIncidents, false);
});

test("station management capability mirrors the server station-planning roles", () => {
  assert.equal(canManageStations({ role: "admin" }), true);
  assert.equal(canManageStations({ role: "prevention" }), true);
  assert.equal(canManageStations({ role: "operations" }), false);
  assert.equal(canManageStations({ role: "analyst" }), false);
});

test("coverage ring radii use the speed and bands returned by the server", () => {
  const bands = [3, 7, 11];
  const speed = 250;
  assert.deepEqual(bands.map((minute) => coverageRingRadiusMeters(minute, speed)), [750, 1750, 2750]);
  assert.throws(() => coverageRingRadiusMeters(0, speed), RangeError);
});

test("navigation menu groups are filtered by the same role permissions as route guards", () => {
  const groups = [
    { label: "Overview", links: [["Dashboard", "dashboard"], ["Risk Map", "risk-map"]] },
    { label: "Analysis", links: [["What-If", "what-if"], ["ML Evaluation", "ml-evaluation"]] },
    { label: "Operations", links: [["Incidents", "incidents"], ["Alerts", "alerts"], ["Reports", "reports"]] },
    { label: "Admin", links: [["Users", "users"]] },
  ];
  const expected = {
    admin: ["dashboard", "risk-map", "what-if", "ml-evaluation", "incidents", "alerts", "reports", "users"],
    prevention: ["dashboard", "risk-map", "what-if", "alerts", "reports"],
    operations: ["dashboard", "risk-map", "incidents", "alerts"],
    analyst: ["dashboard", "risk-map", "ml-evaluation", "incidents", "reports"],
  };
  for (const [role, paths] of Object.entries(expected)) {
    const visible = filterNavigationGroups(role, groups).flatMap((group) => group.links.map(([, slug]) => slug));
    assert.deepEqual(visible, paths);
    for (const slug of paths) assert.ok(rolePermissions[role].routes.includes(`/${slug}`));
    assert.equal(filterNavigationGroups(role, groups).some((group) => group.links.length === 0), false);
  }
  assert.equal(filterNavigationGroups("analyst", groups).flatMap((group) => group.links).some(([, slug]) => slug === "users"), false);
});

test("incident filtering, date bounds, sorting and pagination are deterministic", () => {
  const incidents = [
    { id: "FS-003", barangay: "Sagkahan", date: "2026-05-03", fireClass: "B", severityLabel: "High", cause: "Wiring", responseMinutes: 11 },
    { id: "FS-001", barangay: "Abucay", date: "2026-05-01", fireClass: "A", severityLabel: "Low", cause: "Cooking", responseMinutes: 5 },
    { id: "FS-002", barangay: "Sagkahan", date: "2026-05-02", fireClass: "A", severityLabel: "Moderate", cause: "Electrical", responseMinutes: 8 },
  ];
  const result = filterIncidents(
    incidents,
    { search: "electric", barangay: "Sagkahan", from: "2026-05-02", to: "2026-05-03", fireClass: "A", severity: "Moderate" },
    1,
    1,
    { key: "date", direction: "asc" },
  );
  assert.deepEqual(result.rows.map(({ id }) => id), ["FS-002"]);
  assert.equal(result.total, 1);
  assert.deepEqual(incidents.map(({ id }) => id), ["FS-003", "FS-001", "FS-002"]);

  const page = filterIncidents(incidents, {}, 2, 1, { key: "date", direction: "asc" });
  assert.deepEqual(page.rows.map(({ id }) => id), ["FS-002"]);
  assert.equal(page.total, 3);
  assert.equal(page.page, 2);
});

test("incident filters preserve unknown values while accepting confirmed zero values", () => {
  const incidents = [
    { id: "known-zero", barangay: "Abucay", date: "2026-05-01", fireClass: "A", severityLabel: "Low", alarm_status: "First", injured: 0, fatalities: 0, damage_php: 0 },
    { id: "unknown", barangay: "Abucay", date: "2026-05-02", fireClass: "A", severityLabel: "Low", alarm_status: null, injured: null, fatalities: null, damage_php: null },
    { id: "injured", barangay: "Abucay", date: "2026-05-03", fireClass: "A", severityLabel: "Low", alarm_status: "Second", injured: 2, fatalities: 0, damage_php: 10 },
  ];
  assert.deepEqual(
    filterIncidents(incidents, { minInjured: "0", minFatalities: "0", minDamagePhp: "0" }, 1, 10).rows.map(({ id }) => id),
    ["injured", "known-zero"],
  );
  assert.deepEqual(
    filterIncidents(incidents, { alarmStatus: "first" }, 1, 10).rows.map(({ id }) => id),
    ["known-zero"],
  );
});

test("incident serialization keeps blank fields null and confirmed zero intact", () => {
  const payload = serializeIncident({
    incidentId: "BFP-2026-001",
    date: "2026-01-02",
    time: "00:30",
    barangayId: 7,
    severityLabel: "Very High",
    cause: null,
    responseMinutes: null,
    injured: 0,
    fatalities: null,
    damage_php: 0,
  });
  assert.equal(payload.incident_id, "BFP-2026-001");
  assert.equal(payload.incident_datetime, "2026-01-02T00:30:00+08:00");
  assert.equal(payload.barangay_id, 7);
  assert.equal(payload.severity, "veryhigh");
  assert.equal(payload.cause, null);
  assert.equal(payload.response_time_min, null);
  assert.equal(payload.injured, 0);
  assert.equal(payload.fatalities, null);
  assert.equal(payload.damage_php, 0);
});

test("incident normalization canonicalizes stored severity values for edit selects", () => {
  const record = normalizeIncident({
    severity: "moderate",
    fire_class: "residential",
    alarm_status: "1st alarm",
  });
  assert.equal(record.severityLabel, "Moderate");
  assert.equal(record.fireClass, "Residential");
  assert.equal(record.class, "Residential");
  assert.equal(record.alarm_status, "1st alarm");
  assert.equal(normalizeIncident({ severity_label: "VERY_HIGH" }).severityLabel, "Very High");
  assert.equal(normalizeIncident({ severity: "medium" }).severity, "moderate");
  assert.equal(normalizeIncident({ severity_label: "Legacy severity" }).severityLabel, "Legacy severity");
});

test("Manila date helpers format and shift calendar dates in Asia/Manila", () => {
  const instant = new Date("2026-01-01T16:30:00.000Z");
  assert.equal(formatDateInManila(instant), "2026-01-02");
  assert.equal(formatTimeInManila(instant), "00:30");
  assert.equal(addDaysInManila(instant, -1), "2026-01-01");
});

test("weather scenarios choose the earliest day when extreme values tie", () => {
  const days = [
    { date: "2026-12-04", temp_max: 34, humidity_mean: 75, precipitation_sum: 0.5, wind_max: 24, conditions_met: ["high_temp", "low_rain"] },
    { date: "2026-12-03", temp_max: 34, humidity_mean: 75, precipitation_sum: 0.5, wind_max: 24, conditions_met: ["high_temp", "low_rain"] },
    { date: "2026-12-05", temp_max: 30, humidity_mean: 82, precipitation_sum: 2, wind_max: 10, conditions_met: [] },
  ];
  const result = computeWeatherScenarios(days);
  assert.equal(result.mostConditions.date, "2026-12-03");
  assert.equal(result.hottest.date, "2026-12-03");
  assert.equal(result.driest.date, "2026-12-03");
  assert.equal(result.windiest.date, "2026-12-03");
});

test("weather scenarios omit a most-conditions day when all valid days have zero conditions", () => {
  const days = [
    { date: "2026-12-03", temp_max: 30, humidity_mean: 82, precipitation_sum: 2, wind_max: 10, conditions_met: [] },
    { date: "2026-12-04", temp_max: 31, humidity_mean: 81, precipitation_sum: 3, wind_max: 12, conditions_met: [] },
  ];
  const result = computeWeatherScenarios(days);
  assert.equal(result.maximumConditions, 0);
  assert.equal(result.mostConditions, null);
  assert.equal(result.hottest.date, "2026-12-04");
});

test("weather scenarios exclude incomplete forecast days from all extremes", () => {
  const days = [
    { date: "2026-12-03", temp_max: 32, humidity_mean: 82, precipitation_sum: 2, wind_max: 10, conditions_met: [] },
    { date: "2026-12-04", temp_max: 99, humidity_mean: null, precipitation_sum: 0, wind_max: 99, conditions_met: ["high_temp"] },
    { date: "2026-12-05", temp_max: 31, humidity_mean: 83, precipitation_sum: 3, wind_max: 12 },
  ];
  const result = computeWeatherScenarios(days);
  assert.equal(result.incompleteCount, 2);
  assert.deepEqual(result.validDays.map(({ date }) => date), ["2026-12-03"]);
  assert.equal(result.hottest.date, "2026-12-03");
});

test("CSV serialization quotes delimiters, quotes, line breaks and empty values", () => {
  assert.equal(
    toCsv(["Name", "Notes", "Count"], [["Cale", 'Called, said "ready"\r\nnow', null]]),
    '"Name","Notes","Count"\r\n"Cale","Called, said ""ready""\r\nnow",""',
  );
});

test("barangay options come from the API response", async () => {
  const originalWindow = globalThis.window;
  const originalLocalStorage = globalThis.localStorage;
  const originalFetch = globalThis.fetch;
  const items = [{ id: 21, name: "Brgy. 2" }, { id: 77, name: "Nula-tula" }];
  globalThis.window = {
    setTimeout: globalThis.setTimeout,
    clearTimeout: globalThis.clearTimeout,
  };
  globalThis.localStorage = { getItem: () => null };
  globalThis.fetch = async (url) => {
    assert.match(String(url), /\/api\/barangays$/);
    return new Response(JSON.stringify({ items }), {
      headers: { "content-type": "application/json" },
    });
  };
  try {
    assert.deepEqual(await fetchBarangays(), items);
  } finally {
    globalThis.window = originalWindow;
    globalThis.localStorage = originalLocalStorage;
    globalThis.fetch = originalFetch;
  }
});
