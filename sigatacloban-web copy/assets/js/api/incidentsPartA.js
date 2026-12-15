import { USE_MOCKS } from "./config.js?v=2026-12-15-10-40";
import { requestJson } from "./client.js?v=2026-12-15-10-40";
import { mockDelay } from "./mockDelay.js?v=2026-12-15-10-40";
import { normalizeIncident } from "./incidents.js?v=2026-12-15-10-40";

export const EMPTY_INCIDENT_FILTERS = Object.freeze({
  search: "", barangay: "", from: "", to: "", fireClass: "", severity: "",
  alarmStatus: "", minInjured: "", minFatalities: "", minDamagePhp: "",
});
let incidents = [];

export function serializeIncident(data) {
  return {
    incident_id: data.incidentId ?? data.id,
    incident_datetime: data.incidentDatetime ?? (
      data.date && data.time ? `${data.date}T${data.time}:00+08:00` : null
    ),
    barangay_id: data.barangayId ?? null,
    location_text: data.locationText ?? data.location_text ?? null,
    fire_class: data.fireClass ?? null,
    severity: ({
      Low: "low",
      Moderate: "moderate",
      High: "high",
      "Very High": "veryhigh",
    })[data.severityLabel] ?? data.severity ?? null,
    alarm_status: data.alarm_status ?? null,
    cause: data.cause ?? null,
    response_time_min: data.responseMinutes ?? null,
    latitude: data.lat ?? null,
    longitude: data.lng ?? null,
    injured: data.injured ?? null,
    fatalities: data.fatalities ?? null,
    damage_php: data.damage_php ?? null,
    notes: data.notes ?? null,
  };
}

export function filterIncidents(records, filters = EMPTY_INCIDENT_FILTERS, page = 1, pageSize = 10, sort = { key: "date", direction: "desc" }) {
  const rows = [...records].filter((incident) => {
    const search = String(filters.search ?? "").trim().toLowerCase();
    if (search && !`${incident.id} ${incident.barangay} ${incident.locationText ?? ""} ${incident.fireClass} ${incident.cause ?? ""} ${incident.alarm_status ?? ""}`.toLowerCase().includes(search)) return false;
    if (filters.barangay && incident.barangay !== filters.barangay) return false;
    if (filters.from && incident.date < filters.from) return false;
    if (filters.to && incident.date > filters.to) return false;
    if (filters.fireClass && incident.fireClass !== filters.fireClass) return false;
    if (filters.severity && incident.severityLabel !== filters.severity) return false;
    if (filters.alarmStatus && !String(incident.alarm_status ?? "").toLowerCase().includes(String(filters.alarmStatus).toLowerCase())) return false;
    if (filters.minInjured != null && filters.minInjured !== "" && (incident.injured == null || Number(incident.injured) < Number(filters.minInjured))) return false;
    if (filters.minFatalities != null && filters.minFatalities !== "" && (incident.fatalities == null || Number(incident.fatalities) < Number(filters.minFatalities))) return false;
    if (filters.minDamagePhp != null && filters.minDamagePhp !== "" && (incident.damage_php == null || Number(incident.damage_php) < Number(filters.minDamagePhp))) return false;
    return true;
  }).sort((left, right) => {
    const direction = sort.direction === "asc" ? 1 : -1;
    const first = left[sort.key];
    const second = right[sort.key];
    return typeof first === "number" && typeof second === "number"
      ? (first - second) * direction
      : String(first ?? "").localeCompare(String(second ?? "")) * direction;
  });
  const safePage = Math.max(1, Number(page) || 1);
  const safePageSize = Math.max(1, Number(pageSize) || 10);
  return { rows: rows.slice((safePage - 1) * safePageSize, safePage * safePageSize), total: rows.length, page: safePage, pageSize: safePageSize };
}
export async function listIncidents(filters = EMPTY_INCIDENT_FILTERS, page = 1, pageSize = 10, sort = { key: "date", direction: "desc" }) {
  if (!USE_MOCKS) {
    const records = [];
    let total = 0;
    let apiPage = 1;
    do {
      const result = await requestJson(`/incidents?page=${apiPage}&page_size=200&sort=incident_datetime_utc&direction=desc`);
      records.push(...result.items.map(normalizeIncident));
      total = result.total;
      apiPage += 1;
    } while (records.length < total);
    return filterIncidents(records, filters, page, pageSize, sort);
  }
  await mockDelay();
  return filterIncidents(incidents.map(normalizeIncident), filters, page, pageSize, sort);
}
export async function fetchMapIncidents(startYear = null, endYear = null) {
  if (USE_MOCKS) { await mockDelay(); return []; }
  const query = new URLSearchParams();
  if (startYear != null) query.set("start_year", String(startYear));
  if (endYear != null) query.set("end_year", String(endYear));
  const result = await requestJson(`/map/incidents?${query}`);
  return (result.items ?? []).map((item) => ({
    ...item,
    locationText: item.locationText ?? null,
    coordinatesAreMock: Boolean(item.coordinatesAreMock),
  }));
}
export async function getIncident(id) {
  if (!USE_MOCKS) return normalizeIncident(await requestJson(`/incidents/${encodeURIComponent(id)}`));
  await mockDelay();
  return incidents.find((incident) => incident.id === id);
}
export async function createIncident(data) {
  if (!USE_MOCKS) return normalizeIncident(await requestJson("/incidents", { method: "POST", body: JSON.stringify(serializeIncident(data)) }));
  await mockDelay();
  const severity = { Low: "low", Moderate: "moderate", High: "high", "Very High": "veryhigh" }[data.severityLabel];
  const record = normalizeIncident({ ...data, id: `FS-${new Date(data.date).getFullYear()}-${String(incidents.length + 1).padStart(3, "0")}`, areaId: "", severity, class: data.fireClass, status: "Open" });
  incidents = [record, ...incidents];
  return record;
}
export async function updateIncident(id, data) {
  if (!USE_MOCKS) return requestJson(`/incidents/${encodeURIComponent(id)}`, { method: "PATCH", body: JSON.stringify(serializeIncident(data)) });
  await mockDelay();
  incidents = incidents.map((incident) => incident.id === id ? { ...incident, ...data } : incident);
}
export async function deleteIncident(id) {
  if (!USE_MOCKS) return requestJson(`/incidents/${encodeURIComponent(id)}`, { method: "DELETE" });
  await mockDelay();
  incidents = incidents.filter((incident) => incident.id !== id);
}
