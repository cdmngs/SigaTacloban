import { USE_MOCKS } from "./config.js?v=2026-12-15-10-40";
import { requestJson } from "./client.js?v=2026-12-15-10-40";
import { mockDelay } from "./mockDelay.js?v=2026-12-15-10-40";

const DEFAULT_ALERT_RULES = Object.freeze({
  moderateThreshold: 40, highThreshold: 60, veryHighThreshold: 80,
  channels: { inApp: true, email: false, sms: false },
  emailMinimumSeverity: "high", emailCooldownHours: 6, emailConfigured: false,
  quietHours: false,
  recipients: { admin: true, prevention: true, operations: true, analyst: false },
});
let alerts = [];
let rules = structuredClone(DEFAULT_ALERT_RULES);

export async function listAlerts(filters = {}) {
  if (USE_MOCKS) {
    await mockDelay();
    const critical = alerts.filter((alert) => ["high", "veryhigh"].includes(alert.level)).length;
    return {
      items: alerts.map((alert) => ({ ...alert })),
      counts: { all: alerts.length, critical, warnings: alerts.length, system: 0 },
      unread_count: alerts.filter((alert) => !alert.read).length,
      pagination: { page: 1, page_size: alerts.length || 20, total: alerts.length, pages: alerts.length ? 1 : 0 },
    };
  }
  const params = new URLSearchParams(
    Object.entries(filters).filter(([, value]) => value !== "" && value != null),
  );
  const query = params.toString();
  return requestJson(`/alerts${query ? `?${query}` : ""}`);
}
export async function listNotifications() {
  if (USE_MOCKS) { await mockDelay(); return alerts.map((alert) => ({ ...alert })); }
  return (await requestJson("/notifications")).items ?? [];
}
export async function getUnreadCount() {
  if (USE_MOCKS) { await mockDelay(); return { count: alerts.filter((alert) => !alert.read).length }; }
  return requestJson("/notifications/unread-count");
}
export async function markAlertRead(id) {
  if (USE_MOCKS) {
    await mockDelay();
    alerts = alerts.map((alert) => alert.id === id ? { ...alert, read: true } : alert);
    return;
  }
  return requestJson(`/alerts/${encodeURIComponent(id)}/read`, { method: "POST" });
}
export async function acknowledgeAlert(id, note = "") {
  if (USE_MOCKS) {
    await mockDelay();
    alerts = alerts.map((alert) => alert.id === id
      ? { ...alert, acknowledged: true, acknowledgedAt: new Date().toISOString(), read: true }
      : alert);
    return;
  }
  return requestJson(`/alerts/${encodeURIComponent(id)}/acknowledge`, {
    method: "POST",
    body: JSON.stringify({ note }),
  });
}
export async function resolveAlert(id) {
  if (USE_MOCKS) {
    await mockDelay();
    alerts = alerts.map((alert) => alert.id === id
      ? { ...alert, status: "resolved", read: true, resolvedAt: new Date().toISOString() }
      : alert);
    return;
  }
  return requestJson(`/alerts/${encodeURIComponent(id)}/resolve`, { method: "POST" });
}
export async function markAllRead() {
  if (USE_MOCKS) { await mockDelay(); alerts = alerts.map((alert) => ({ ...alert, read: true })); return; }
  return requestJson("/notifications/mark-read", { method: "POST" });
}
export async function getAlertRules() {
  if (USE_MOCKS) { await mockDelay(); return structuredClone(rules); }
  return requestJson("/alerts/rules");
}
export async function saveAlertRules(nextRules) {
  if (USE_MOCKS) { await mockDelay(); rules = structuredClone(nextRules); return; }
  return requestJson("/alerts/rules", { method: "PUT", body: JSON.stringify(nextRules) });
}
export async function sendAlertTestEmail() {
  if (USE_MOCKS) { await mockDelay(); throw new Error("Email is unavailable while API mocks are enabled."); }
  return requestJson("/alerts/rules/test-email", { method: "POST" });
}
export function pushMockAlert(alert) {
  alerts = [{ ...alert }, ...alerts];
}
