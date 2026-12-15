import { USE_MOCKS } from "./config.js?v=2026-12-15-10-40";
import { requestJson } from "./client.js?v=2026-12-15-10-40";
import { mockDelay } from "./mockDelay.js?v=2026-12-15-10-40";

export async function getCoverage() {
  if (USE_MOCKS) {
    await mockDelay();
    return {
      available: false,
      empty_reason: "Coverage requires server data.",
      configuration: null,
      summary: null,
      stations: [],
      items: [],
      underserved: [],
    };
  }
  return requestJson("/coverage");
}
export async function planCoverageStation(lat, lng) {
  if (USE_MOCKS) { await mockDelay(); return { id: `plan-${Date.now()}`, lat, lng, beforeScore: 0, afterScore: 0 }; }
  return requestJson("/coverage/stations/plan", { method: "POST", body: JSON.stringify({ lat, lng }) });
}
