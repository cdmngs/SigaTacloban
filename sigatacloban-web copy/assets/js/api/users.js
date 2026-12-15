import { USE_MOCKS } from "./config.js?v=2026-12-15-10-40";
import { requestJson } from "./client.js?v=2026-12-15-10-40";
import { mockDelay } from "./mockDelay.js?v=2026-12-15-10-40";

const mockUnavailable = () => new Error("User management is unavailable while API mocks are enabled.");

function normalizeUser(user) {
  const lastActive = user.last_login_at_utc ?? user.last_active ?? user.lastActive;
  const timestamp = typeof lastActive === "string" && !/(?:Z|[+-]\d{2}:\d{2})$/i.test(lastActive)
    ? `${lastActive}Z`
    : lastActive;
  const parsedLastActive = timestamp ? new Date(timestamp) : null;
  const validLastActive = parsedLastActive && Number.isFinite(parsedLastActive.getTime())
    ? parsedLastActive
    : null;
  const lastActiveParts = validLastActive
    ? Object.fromEntries(new Intl.DateTimeFormat("en-GB", {
      day: "2-digit",
      month: "2-digit",
      year: "numeric",
      hour: "2-digit",
      minute: "2-digit",
      hourCycle: "h23",
      timeZone: "Asia/Manila",
    }).formatToParts(validLastActive).map(({ type, value }) => [type, value]))
    : null;
  return {
    ...user,
    id: String(user.id),
    name: user.full_name ?? user.name ?? "",
    stationUnit: user.station_unit ?? user.stationUnit ?? "",
    active: user.is_active ?? user.active ?? false,
    emailAlertsEnabled: user.email_alerts_enabled ?? user.emailAlertsEnabled ?? true,
    lastActiveAt: validLastActive?.toISOString() ?? null,
    lastActive: lastActiveParts
      ? `${lastActiveParts.day}/${lastActiveParts.month}/${lastActiveParts.year} · ${lastActiveParts.hour}:${lastActiveParts.minute}`
      : "—",
  };
}

function serializeUser(user) {
  const payload = { ...user };
  if ("name" in payload) {
    payload.full_name = payload.name;
    delete payload.name;
  }
  if ("stationUnit" in payload) {
    payload.station_unit = payload.stationUnit;
    delete payload.stationUnit;
  }
  if ("active" in payload) {
    payload.is_active = payload.active;
    delete payload.active;
  }
  if ("emailAlertsEnabled" in payload) {
    payload.email_alerts_enabled = payload.emailAlertsEnabled;
    delete payload.emailAlertsEnabled;
  }
  return payload;
}

export async function listUsers() {
  if (USE_MOCKS) { await mockDelay(); return []; }
  const users = [];
  let page = 1;
  let total = 0;
  do {
    const result = await requestJson(`/users?page=${page}&page_size=100`);
    users.push(...result.items);
    total = result.total;
    page += 1;
  } while (users.length < total);
  return users.map(normalizeUser);
}
export async function addUser(user) {
  if (!USE_MOCKS) return requestJson("/users", { method: "POST", body: JSON.stringify(serializeUser(user)) });
  await mockDelay();
  throw mockUnavailable();
}
export async function updateUser(id, updates) {
  if (!USE_MOCKS) return requestJson(`/users/${encodeURIComponent(id)}`, { method: "PATCH", body: JSON.stringify(serializeUser(updates)) });
  await mockDelay();
  throw mockUnavailable();
}
export async function resetUserPassword(id, password) {
  if (!USE_MOCKS) return requestJson(`/users/${encodeURIComponent(id)}/reset-password`, { method: "POST", body: JSON.stringify({ password }) });
  await mockDelay();
  throw mockUnavailable();
}
