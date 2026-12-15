import { USE_MOCKS } from "./config.js?v=2026-12-15-10-40";
import { requestJson } from "./client.js?v=2026-12-15-10-40";
import { mockDelay } from "./mockDelay.js?v=2026-12-15-10-40";

export async function fetchDashboardStats(year = "all") {
  if (USE_MOCKS) {
    await mockDelay();
    return {
      total_incidents: null, this_year_incidents: null, injured: null,
      fatalities: null, total_casualties: null, total_damage_php: null,
      monthly_incidents: [], includes_mock_fields: false, note: "",
    };
  }
  const query = `?year=${encodeURIComponent(year)}`;
  const [overview, monthly] = await Promise.all([
    requestJson(`/stats/overview${query}`),
    requestJson(`/stats/monthly${query}`),
  ]);
  return {
    ...overview,
    monthly_incidents: monthly.items.map((item) => ({
      year: item.year,
      month: item.month,
      count: item.incident_count,
    })),
    includes_mock_fields: overview.includes_mock_fields ?? String(overview.note ?? "").includes("Mock fields:"),
  };
}

export async function fetchIncidentYears() {
  if (USE_MOCKS) {
    await mockDelay();
    return [];
  }
  const overview = await requestJson("/stats/overview?year=all");
  return Array.isArray(overview.available_years)
    ? overview.available_years.map(Number).filter(Number.isInteger)
    : [];
}
