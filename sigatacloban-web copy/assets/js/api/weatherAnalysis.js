import { USE_MOCKS } from "./config.js?v=2026-12-15-10-40";
import { requestJson } from "./client.js?v=2026-12-15-10-40";
import { mockDelay } from "./mockDelay.js?v=2026-12-15-10-40";
const EMPTY_WEATHER_ANALYSIS = Object.freeze({
  temperatureC: 0, feelsLikeC: 0, humidityPercent: 0, rainfallMm: 0, windKph: 0,
  windDirection: "—", pressureHpa: 0, condition: "sun", updatedAt: "",
});
export async function fetchWeatherAnalysis() {
  if (USE_MOCKS) { await mockDelay(); return { ...EMPTY_WEATHER_ANALYSIS }; }
  return fetchOpenMeteoWeather();
}
export async function fetchOpenMeteoWeather() {
  if (USE_MOCKS) { await mockDelay(); return { ...EMPTY_WEATHER_ANALYSIS }; }
  const weather = await requestJson("/weather/current");
  return { ...weather, fetchedAt: weather.fetched_at ?? null, updatedAt: weather.fetched_at ?? null };
}
export async function fetchWeatherRiskDays() {
  if (USE_MOCKS) { await mockDelay(); return []; }
  const forecast = await requestJson("/weather/forecast");
  return (forecast?.days || []).map((day) => ({
    label: day.label,
    highC: day.temperatureMaxC,
    riskScore: null,
    condition: day.icon,
    description: day.condition,
    precipitationMm: day.precipitationMm,
    weatherCode: day.weatherCode,
  }));
}
export async function fetchWeatherCorrelation(days) {
  if (USE_MOCKS) { void days; await mockDelay(); return []; }
  const history = await requestJson(`/weather/history?days=${encodeURIComponent(days)}`, { timeout: 30000 });
  return history.items.map((item) => ({
    day: item.date,
    temperatureC: item.temperatureMeanC,
    incidentCount: item.incidentCount,
  }));
}
