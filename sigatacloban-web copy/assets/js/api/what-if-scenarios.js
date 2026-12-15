import { requestJson } from "./client.js?v=2026-12-15-10-40";

export async function listWhatIfScenarios() {
  const payload = await requestJson("/what-if/scenarios");
  return payload.items ?? [];
}

export async function createWhatIfScenario(payload) {
  return requestJson("/what-if/scenarios", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function getWhatIfScenario(id) {
  return requestJson(`/what-if/scenarios/${encodeURIComponent(id)}`);
}

export async function renameWhatIfScenario(id, name) {
  return requestJson(`/what-if/scenarios/${encodeURIComponent(id)}`, {
    method: "PATCH",
    body: JSON.stringify({ name }),
  });
}

export async function deleteWhatIfScenario(id) {
  return requestJson(`/what-if/scenarios/${encodeURIComponent(id)}`, {
    method: "DELETE",
  });
}
