import { USE_MOCKS } from "./config.js?v=2026-12-15-10-40";
import { requestJson } from "./client.js?v=2026-12-15-10-40";
import { mockDelay } from "./mockDelay.js?v=2026-12-15-10-40";

export const RISK_THRESHOLDS = Object.freeze({ moderate: 40, high: 60, veryHigh: 80 });

export async function fetchRiskAreas() {
  if (USE_MOCKS) { await mockDelay(); return []; }
  const result = await requestJson("/map/risk");
  return result.items.map((item) => {
    const score = item.risk_index == null ? null : Number(item.risk_index);
    const level = score == null ? null
      : score >= RISK_THRESHOLDS.veryHigh ? "veryhigh"
        : score >= RISK_THRESHOLDS.high ? "high"
          : score >= RISK_THRESHOLDS.moderate ? "moderate" : "low";
    return {
      id: String(item.barangay_id),
      name: item.barangay,
      score,
      level,
      trend: score == null ? "Not enough data" : `Based on ${item.incident_count} incidents, ${result.analysis_window.start_year}-${result.analysis_window.end_year}`,
      incidentCount: item.incident_count,
      reason: item.reason,
      analysisWindow: result.analysis_window,
      center: item.center ?? null,
      geometry: item.geometry ?? null,
      factors: [
        { label: "Incident frequency", value: item.components.frequency_index },
        { label: "Incident severity", value: item.components.severity_index },
        { label: "Recent activity", value: item.components.recent_index },
      ],
    };
  });
}
export async function fetchRiskForDay(day) {
  if (USE_MOCKS) { void day; await mockDelay(); return []; }
  return requestJson(`/map/forecast?day=${encodeURIComponent(day)}`);
}
export async function fetchMonthlyIncidents() {
  if (USE_MOCKS) { await mockDelay(); return []; }
  const result = await requestJson("/stats/monthly");
  return result.items.map((item) => ({ year: item.year, month: item.month, count: item.incident_count }));
}
