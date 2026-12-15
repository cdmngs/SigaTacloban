import { requestJson } from "./client.js?v=2026-12-15-10-40";
import { sortBarangays } from "../utils/barangay-sort.js?v=2026-12-15-10-40";

export async function fetchBarangays() {
  const result = await requestJson("/barangays");
  return sortBarangays(result.items);
}
