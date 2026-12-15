import { USE_MOCKS } from "./config.js?v=2026-12-15-10-40";
import { requestJson } from "./client.js?v=2026-12-15-10-40";
import { mockDelay } from "./mockDelay.js?v=2026-12-15-10-40";

const severityLabels = Object.freeze({
  low: "Low",
  moderate: "Moderate",
  medium: "Moderate",
  high: "High",
  veryhigh: "Very High",
});
const fireClassLabels = Object.freeze({
  residential: "Residential",
  commercial: "Commercial",
  electrical: "Electrical",
  grassfire: "Grass fire",
  industrial: "Industrial",
  vehicle: "Vehicle",
});

export function normalizeIncident(incident) {
  const nullable = (value) => value === "" ? null : value ?? null;
  const dateTime = incident.incident_datetime ? new Date(incident.incident_datetime) : null;
  const dateParts = dateTime ? new Intl.DateTimeFormat("en-CA", {
    timeZone: "Asia/Manila", year: "numeric", month: "2-digit", day: "2-digit",
  }).formatToParts(dateTime) : [];
  const timeParts = dateTime ? new Intl.DateTimeFormat("en-GB", {
    timeZone: "Asia/Manila", hour: "2-digit", minute: "2-digit", hourCycle: "h23",
  }).formatToParts(dateTime) : [];
  const part = (parts, type) => parts.find((item) => item.type === type)?.value;
  const rawSeverityLabel = incident.severityLabel ?? incident.severity_label ?? incident.severity ?? "";
  const severityCode = String(incident.severity ?? rawSeverityLabel).toLowerCase().replace(/[\s_-]+/g, "");
  const severity = severityCode === "medium" ? "moderate" : severityCode;
  const severityLabel = severityLabels[String(rawSeverityLabel).toLowerCase().replace(/[\s_-]+/g, "")] ?? rawSeverityLabel;
  const rawFireClass = incident.fireClass ?? incident.fire_class ?? incident.class ?? "";
  const fireClass = fireClassLabels[String(rawFireClass).toLowerCase().replace(/[\s_-]+/g, "")] ?? rawFireClass;
  return {
    ...incident,
    id: String(incident.incident_id ?? incident.id ?? ""),
    fireClass,
    class: fireClass,
    severityLabel,
    severity,
    date: incident.date ?? (dateTime ? `${part(dateParts, "year")}-${part(dateParts, "month")}-${part(dateParts, "day")}` : ""),
    time: incident.time ?? (dateTime ? `${part(timeParts, "hour")}:${part(timeParts, "minute")}` : ""),
    responseMinutes: nullable(incident.responseMinutes ?? incident.response_time_min ?? incident.response_minutes),
    areaId: incident.areaId ?? incident.area_id ?? (incident.barangay_id == null ? "" : String(incident.barangay_id)),
    barangay: incident.barangay ?? "",
    locationText: incident.location_text ?? incident.locationText ?? null,
    status: incident.status ?? "Recorded",
    lat: incident.lat ?? incident.latitude ?? null,
    lng: incident.lng ?? incident.longitude ?? null,
    alarm_status: nullable(incident.alarm_status ?? incident.alarmStatus),
    injured: nullable(incident.injured),
    fatalities: nullable(incident.fatalities),
    damage_php: nullable(incident.damage_php ?? incident.damagePhp),
    mock_fields: incident.mock_fields ?? null,
    coordinatesAreMock: Boolean(
      incident.coordinatesAreMock
      ?? incident.mock_fields?.coordinates
      ?? incident.mock_fields?.coords_are_mock,
    ),
  };
}

export async function fetchIncidents() {
  if (USE_MOCKS) { await mockDelay(); return []; }
  const result = await requestJson("/incidents?page=1&page_size=10&sort=incident_datetime_utc&direction=desc");
  return (Array.isArray(result) ? result : result.items).map(normalizeIncident);
}
