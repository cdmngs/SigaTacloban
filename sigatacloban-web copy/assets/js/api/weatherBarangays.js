import { requestJson } from "./client.js?v=2026-12-15-10-40";

export function fetchBarangayWeather({ refresh = false, signal } = {}) {
  const query = refresh ? "?refresh=true" : "";
  return requestJson(`/weather/barangays${query}`, {
    timeout: 180000,
    signal,
  });
}

export function fetchBarangayWeatherDetail(barangayId, { signal } = {}) {
  return requestJson(`/weather/barangays/${encodeURIComponent(barangayId)}`, {
    timeout: 30000,
    signal,
  });
}
