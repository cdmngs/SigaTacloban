import { USE_MOCKS } from "./config.js?v=2026-12-15-10-40";
import { requestJson } from "./client.js?v=2026-12-15-10-40";
import { mockDelay } from "./mockDelay.js?v=2026-12-15-10-40";
export async function fetchStations() {
  if (USE_MOCKS) { await mockDelay(); return []; }
  const result = await requestJson("/stations");
  return result.stations ?? [];
}

export async function createStation(station) {
  if (USE_MOCKS) { await mockDelay(); throw new Error("Station management requires the server."); }
  return requestJson("/stations", { method: "POST", body: JSON.stringify(station) });
}

export async function updateStation(id, station) {
  if (USE_MOCKS) { await mockDelay(); throw new Error("Station management requires the server."); }
  return requestJson(`/stations/${encodeURIComponent(id)}`, {
    method: "PATCH",
    body: JSON.stringify(station),
  });
}

export async function deactivateStation(id) {
  if (USE_MOCKS) { await mockDelay(); throw new Error("Station management requires the server."); }
  return requestJson(`/stations/${encodeURIComponent(id)}/deactivate`, { method: "POST" });
}
