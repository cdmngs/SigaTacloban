export function buildWhatIfScenarioPayload(name, barangayId, conditions, score) {
  return {
    name: String(name ?? "").trim(),
    barangay_id: Number(barangayId),
    conditions: {
      high_temp: Number(conditions.high_temp),
      low_humidity: Number(conditions.low_humidity),
      low_rain: Number(conditions.low_rain),
      strong_wind: Number(conditions.strong_wind),
      forecast_days: Number(conditions.forecast_days),
    },
    score: score == null ? null : Number(score),
  };
}

export function whatIfScenarioSignature(scenario) {
  if (!scenario) return "";
  return JSON.stringify({
    barangayId: String(scenario.barangay_id ?? ""),
    conditions: scenario.conditions ?? {},
  });
}
