import { USE_MOCKS } from "./config.js?v=2026-12-15-10-40";
import { requestJson } from "./client.js?v=2026-12-15-10-40";
import { mockDelay } from "./mockDelay.js?v=2026-12-15-10-40";
export async function fetchTrends(year = "latest") {
  if (USE_MOCKS) {
    await mockDelay();
    return { year, kpis: {}, points: [], availableYears: [], includes_mock_fields: false, note: "" };
  }
  const query = `?year=${encodeURIComponent(year)}`;
  const [overview, monthly, baseline] = await Promise.all([
    requestJson(`/stats/overview${query}`),
    requestJson(`/stats/monthly${query}`),
    requestJson("/map/risk"),
  ]);
  const selectedYear = overview.window?.year;
  const availableYears = overview.available_years ?? [];
  const previousYear = Number.isInteger(selectedYear) ? selectedYear - 1 : null;
  const previousOverview = previousYear != null && availableYears.includes(previousYear)
    ? await requestJson(`/stats/overview?year=${encodeURIComponent(previousYear)}`)
    : null;
  const points = monthly.items.map((item) => ({
    month: `${item.year}-${String(item.month).padStart(2, "0")}`,
    incident_count: item.incident_count,
  }));
  const peak = monthly.items.reduce((best, item) => !best || item.incident_count > best.incident_count ? item : best, null);
  const riskIndexes = baseline.items
    .map((item) => item.risk_index == null ? null : Number(item.risk_index))
    .filter(Number.isFinite);
  return {
    year: overview.window?.year == null ? "all" : String(overview.window.year),
    yearLabel: overview.window?.label ?? "All time",
    availableYears,
    latestYear: overview.latest_year ?? null,
    points,
    kpis: {
      incidents: overview.total_incidents,
      average_risk: riskIndexes.length ? Number((riskIndexes.reduce((sum, score) => sum + score, 0) / riskIndexes.length).toFixed(1)) : null,
      total_damage_php: overview.total_damage_php,
      total_casualties: overview.total_casualties,
      peak_month: peak ? `${peak.year}-${String(peak.month).padStart(2, "0")}` : null,
      peak_month_incidents: peak?.incident_count ?? null,
    },
    previousYear: previousOverview ? previousYear : null,
    previousYearIncidents: previousOverview?.total_incidents ?? null,
    includes_mock_fields: overview.includes_mock_fields ?? String(overview.note ?? "").includes("Mock fields:"),
    note: overview.note,
  };
}
