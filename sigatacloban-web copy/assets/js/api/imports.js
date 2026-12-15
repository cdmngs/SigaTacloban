import { API_BASE_URL } from "./config.js?v=2026-12-15-10-40";
import { requestJson } from "./client.js?v=2026-12-15-10-40";
import { signOut } from "../core/auth.js?v=2026-12-15-10-40";

export async function listImportBatches() {
  const payload = await requestJson("/imports/incidents");
  return {
    items: payload.items ?? [],
    maxUploadBytes: Number(payload.max_upload_bytes),
  };
}

export async function uploadIncidentCsv(file) {
  const form = new FormData();
  form.append("file", file, file.name);
  return requestJson("/imports/incidents", {
    method: "POST",
    body: form,
    timeout: 30000,
  });
}

export async function downloadImportErrors(batchId) {
  const response = await fetch(`${API_BASE_URL}/imports/${encodeURIComponent(batchId)}/errors.csv`, {
    method: "GET",
    credentials: "include",
    headers: { Accept: "text/csv", "X-Requested-With": "SigaTacloban" },
  });
  if (response.status === 401) {
    await signOut({ notifyServer: false });
    window.location.assign("login.html");
    throw new Error("Your session has expired. Sign in again.");
  }
  if (!response.ok) {
    const contentType = response.headers.get("content-type") || "";
    if (contentType.includes("application/json")) {
      const payload = await response.json();
      throw new Error(payload?.error?.message || "Rejected rows could not be downloaded.");
    }
    throw new Error("Rejected rows could not be downloaded.");
  }
  const blob = await response.blob();
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = `import-${batchId}-errors.csv`;
  document.body.append(link);
  link.click();
  link.remove();
  URL.revokeObjectURL(url);
}
