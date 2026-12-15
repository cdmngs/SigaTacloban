import { USE_MOCKS } from "./config.js?v=2026-12-15-10-40";
import { requestJson } from "./client.js?v=2026-12-15-10-40";
import { mockDelay } from "./mockDelay.js?v=2026-12-15-10-40";
export async function fetchWeather() {
  if (USE_MOCKS) { await mockDelay(); return null; }
  const weather = await requestJson("/weather/current");
  return { ...weather, fetchedAt: weather.fetched_at ?? null };
}
export async function fetchWeatherForecast() {
  if (USE_MOCKS) { await mockDelay(); return []; }
  return requestJson("/weather/forecast");
}
