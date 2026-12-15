import { USE_MOCKS } from "./config.js?v=2026-12-15-10-40";
import { requestJson } from "./client.js?v=2026-12-15-10-40";
import { mockDelay } from "./mockDelay.js?v=2026-12-15-10-40";
const EMPTY_MODEL_EVALUATION = Object.freeze({ models: [], fileName: "", uploadedRecords: 0, steps: [] });
export async function fetchModelEvaluation() {
  if (USE_MOCKS) { await mockDelay(); return { ...EMPTY_MODEL_EVALUATION, models: [], steps: [] }; }
  return requestJson("/models/evaluation");
}

export function fetchMlReadiness() {
  return requestJson("/ml/readiness");
}

export function fetchMlRuns() {
  return requestJson("/ml/runs");
}

export function fetchMlRun(id) {
  return requestJson(`/ml/runs/${encodeURIComponent(id)}`);
}

export function fetchMlVersions() {
  return requestJson("/ml/versions");
}

export function fetchMlVersionCard(id) {
  return requestJson(`/ml/versions/${encodeURIComponent(id)}/card`);
}

export function startMlExperiment(payload) {
  return requestJson("/ml/runs", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function startWeatherAnalysis() {
  return requestJson("/ml/weather-analysis/run", {
    method: "POST",
    body: "{}",
  });
}

export function approveMlVersion(id, acknowledgeNotBeatingBaseline = false) {
  return requestJson(`/ml/versions/${encodeURIComponent(id)}/approve`, {
    method: "POST",
    body: JSON.stringify({
      acknowledge_not_beating_baseline: acknowledgeNotBeatingBaseline,
    }),
  });
}

export function retireMlVersion(id) {
  return requestJson(`/ml/versions/${encodeURIComponent(id)}/retire`, {
    method: "POST",
    body: "{}",
  });
}

export const APPROVED_MODEL_CACHE_TTL_MS = 10 * 60 * 1000;
export const APPROVED_MODEL_STALE_DAYS = 90;
const predictionCache = new Map();

export async function fetchBarangayModelPrediction(barangayId, { force = false } = {}) {
  const key = String(barangayId);
  const cached = predictionCache.get(key);
  if (!force && cached && Date.now() - cached.cachedAt < APPROVED_MODEL_CACHE_TTL_MS) {
    return cached.payload;
  }

  try {
    const payload = await requestJson(`/ml/predictions/barangay_risk?barangay_id=${encodeURIComponent(key)}`, { timeout: 15000 });
    predictionCache.set(key, { cachedAt: Date.now(), payload });
    return payload;
  } catch (error) {
    if (error.status === 404) return null;
    throw error;
  }

}

export function fetchMlPrediction(targetMonth) {
  const query = targetMonth ? `?target_month=${encodeURIComponent(targetMonth)}` : "";
  return requestJson(`/ml/predictions/barangay_risk${query}`);
}

export function fetchMlPredictionDetail(barangayId, targetMonth) {
  const query = targetMonth ? `?target_month=${encodeURIComponent(targetMonth)}` : "";
  return requestJson(`/ml/predictions/barangay_risk/detail/${encodeURIComponent(barangayId)}${query}`);
}

export function fetchMlBacktest() {
  return requestJson("/ml/predictions/barangay_risk/backtest");
}

export function fetchMlModelInfo() {
  return requestJson("/ml/predictions/barangay_risk/model-info");
}

export function mlReportImageUrl(filename) {
  return `/api/ml/predictions/barangay_risk/report-image/${encodeURIComponent(filename)}`;
}

export function clearBarangayModelPredictionCache() {
  predictionCache.clear();
}

export function auditModelOutputView() {
  const sessionKey = "sigatacloban-model-output-view-audited";
  if (sessionStorage.getItem(sessionKey) === "true") return Promise.resolve();
  sessionStorage.setItem(sessionKey, "true");
  return requestJson("/ml/predictions/view-audit", {
    method: "POST",
    body: JSON.stringify({ target: "barangay_risk", view: "bulk" }),
  }).catch(() => {});
}
