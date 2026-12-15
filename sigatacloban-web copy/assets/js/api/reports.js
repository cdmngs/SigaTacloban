import { USE_MOCKS } from "./config.js?v=2026-12-15-10-40";
import { requestJson } from "./client.js?v=2026-12-15-10-40";
import { mockDelay } from "./mockDelay.js?v=2026-12-15-10-40";
import { API_BASE_URL } from "./config.js?v=2026-12-15-10-40";
import { signOut } from "../core/auth.js?v=2026-12-15-10-40";

let reports = [];
export async function listReports() {
  if (USE_MOCKS) { await mockDelay(); return reports.map((report) => ({ ...report, settings: { ...report.settings, sections: [...report.settings.sections] } })); }
  return (await requestJson("/reports")).items ?? [];
}
export async function createReport(settings, generatedBy) {
  if (!USE_MOCKS) {
    return requestJson("/reports", {
      method: "POST",
      body: JSON.stringify({
        title: settings.title,
        dateStart: settings.dateStart || null,
        dateEnd: settings.dateEnd || null,
        areaId: settings.areaId || null,
        sections: settings.sections || [],
        generatedBy,
      }),
    });
  }
  await mockDelay();
  const title = String(settings.title ?? "").trim() || "Tacloban City Fire Risk Assessment";
  const report = {
    id: `report-${crypto.randomUUID()}`, title, fileName: `${title.toLowerCase().replace(/[^a-z0-9]+/g, "-")}.pdf`,
    sizeLabel: "—", generatedBy, generatedAt: new Date().toISOString(),
    settings: { ...settings, sections: [...(settings.sections || [])] },
  };
  reports = [report, ...reports];
  return report;
}
export async function getReport(id) {
  if (!USE_MOCKS) return requestJson(`/reports/${encodeURIComponent(id)}`);
  await mockDelay();
  return reports.find((report) => report.id === id);
}
export async function deleteReport(id) {
  if (!USE_MOCKS) return requestJson(`/reports/${encodeURIComponent(id)}`, { method: "DELETE" });
  await mockDelay();
  reports = reports.filter((report) => report.id !== id);
}
export async function downloadReportPdf(report) {
  if (USE_MOCKS) { await mockDelay(); return; }
  const url = `${API_BASE_URL}/reports/${encodeURIComponent(report.id)}/pdf`;
  const response = await fetch(url, {
    method: "GET",
    credentials: "include",
    headers: { Accept: "application/pdf", "X-Requested-With": "SigaTacloban" },
  });
  if (response.status === 401) {
    signOut();
    window.location.assign("login.html");
    throw new Error("Your session has expired. Sign in again.");
  }
  if (response.status === 403) {
    document.dispatchEvent(new CustomEvent("app:toast", {
      detail: { message: "You do not have permission to complete this action.", type: "error" },
    }));
    throw new Error("You do not have permission to complete this action.");
  }
  if (!response.ok) {
    const body = await response.text();
    const contentType = response.headers.get("content-type") || "";
    let message = `Request failed (${response.status}).`;
    if (contentType.toLowerCase().includes("application/json")) {
      try { message = JSON.parse(body)?.error?.message || message; }
      catch { message = "The server returned an unexpected response"; }
    } else {
      console.error("PDF API response was not JSON.", { url, status: response.status, contentType, body });
      message = "The server returned an unexpected response";
    }
    throw new Error(message);
  }
  if (!(response.headers.get("content-type") || "").toLowerCase().includes("application/pdf")) {
    const body = await response.text();
    console.error("PDF endpoint returned an unexpected content type.", {
      url,
      contentType: response.headers.get("content-type"),
      body,
    });
    throw new Error("The server returned an unexpected response");
  }
  const blob = await response.blob();
  const objectUrl = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = objectUrl;
  link.download = report.fileName || "sigatacloban-report.pdf";
  document.body.append(link);
  link.click();
  link.remove();
  URL.revokeObjectURL(objectUrl);
}
export function duplicateReportSettings(id) {
  const report = reports.find((item) => item.id === id);
  return report ? { ...report.settings, sections: [...report.settings.sections] } : undefined;
}
