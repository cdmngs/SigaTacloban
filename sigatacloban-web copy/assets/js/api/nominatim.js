import { NOMINATIM_VIEWBOX } from "./config.js?v=2026-12-15-10-40";
import { searchBarangays } from "../utils/barangay-sort.js?v=2026-12-15-10-40";

export async function nominatimSearch(query, signal) {
  const term = String(query ?? "").trim();
  if (term.length < 2) return [];
  const params = new URLSearchParams({
    q: term, format: "jsonv2", countrycodes: "ph", viewbox: NOMINATIM_VIEWBOX, bounded: "1", limit: "6",
  });
  try {
    const response = await fetch(`https://nominatim.openstreetmap.org/search?${params}`, {
      signal, headers: { Accept: "application/json" },
    });
    if (!response.ok) throw new Error(`Search unavailable (${response.status})`);
    const records = await response.json();
    if (!Array.isArray(records)) throw new TypeError("Nominatim returned an invalid result.");
    const results = records.map((record) => ({
      id: `osm-${record.place_id}`,
      name: String(record.display_name ?? ""),
      lat: Number(record.lat),
      lng: Number(record.lon),
    })).filter((item) => item.name && Number.isFinite(item.lat) && Number.isFinite(item.lng));
    return searchBarangays(results, term, { limit: 6 });
  } catch (error) {
    if (signal?.aborted) throw error;
    throw error;
  }
}
