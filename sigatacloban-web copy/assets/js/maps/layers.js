import { escapeHtml } from "../utils/dom.js?v=2026-12-15-10-40";
import { loadLeaflet } from "./map-view.js?v=2026-12-15-10-40";

const riskColors = Object.freeze({ low: "#2E9E5B", moderate: "#F4C430", high: "#F77F00", veryhigh: "#D62828" });
export function coverageRingRadiusMeters(minutes, speedMPerMin) {
  const duration = Number(minutes);
  const speed = Number(speedMPerMin);
  if (!Number.isFinite(duration) || duration <= 0 || !Number.isFinite(speed) || speed <= 0) {
    throw new RangeError("Coverage ring minutes and speed must be positive finite numbers.");
  }
  return duration * speed;
}

const hasCoordinates = (lat, lng) =>
  lat !== null && lat !== undefined && lat !== ""
  && lng !== null && lng !== undefined && lng !== ""
  && Number.isFinite(Number(lat)) && Number.isFinite(Number(lng));
const incidentSeverity = (incident) => {
  const value = String(incident.severity ?? incident.severityLabel ?? incident.severity_label ?? "")
    .toLowerCase().replace(/[\s_-]+/g, "");
  return ["low", "moderate", "high", "veryhigh"].includes(value) ? value : "unknown";
};
const incidentDateTime = (incident) => {
  const dateValue = String(incident.date ?? incident.incident_datetime ?? "").trim();
  const timeValue = String(incident.time ?? "").trim();
  const dateParts = /^(\d{4})-(\d{2})-(\d{2})/.exec(dateValue);
  const date = dateParts ? `${dateParts[3]}/${dateParts[2]}/${dateParts[1]}` : dateValue;
  const timeParts = /^(\d{1,2}):(\d{2})/.exec(timeValue || /T(\d{1,2}:\d{2})/.exec(dateValue)?.[1] || "");
  const time = timeParts ? `${timeParts[1].padStart(2, "0")}:${timeParts[2]}` : timeValue;
  if (date && time) return `${date} · ${time}`;
  return date || time || "Not recorded";
};

export async function addMapLayers(map, {
  areas = [], incidents = [], hotspots = [], stations = [], mlPredictions = [], coverageRingMinutes = null,
  coverageMinuteBands = [], coverageSpeedMPerMin = null,
  selectedAreaId = null, onSelectArea, onSelectIncident, onSelectStation, visibility = {}, mode = "risk",
  boundariesOnly = false,
} = {}) {
  const L = await loadLeaflet();
  const layers = {
    riskZones: L.layerGroup(),
    incidents: L.layerGroup(),
    hotspots: L.layerGroup(),
    fireStations: L.layerGroup(),
    mlPrediction: L.layerGroup(),
  };
  const enabled = { riskZones: true, incidents: true, hotspots: true, fireStations: true, ...visibility };
  const areaPaths = [];
  const stationPoints = [];
  const stationRings = [];
  const mlTierColors = Object.freeze({
    High: "#D62828",
    Elevated: "#F77F00",
    Lower: "#2E9E5B",
  });

  const createRiskScoreIcon = (area, color, selected) => L.divIcon({
    className: `risk-score-marker${selected ? " is-selected" : ""}`,
    html: `<span style="--marker-risk:${color}">${Number(area.score)}</span>`,
    iconSize: [42, 42], iconAnchor: [21, 21],
  });
  const setAreaSelection = (nextId) => {
    selectedAreaId = nextId == null ? null : String(nextId);
    for (const areaPath of areaPaths) {
      const selected = areaPath.id === selectedAreaId;
      areaPath.geometry.setStyle({
        color: selected ? "#220901" : areaPath.color,
        weight: selected ? 2.5 : 1.5,
      });
      if (areaPath.marker) areaPath.marker.setIcon(createRiskScoreIcon(areaPath.area, areaPath.color, selected));
    }
  };

  for (const area of areas) {
    if (!area.geometry) continue;
    const hasScore = area.score != null;
    const color = hasScore ? riskColors[area.level] || "#6E5B52" : "#8B939A";
    const selected = area.id === selectedAreaId;
    const geometry = L.geoJSON(area.geometry, {
      interactive: !boundariesOnly,
      style: {
        color: selected ? "#220901" : color,
        weight: boundariesOnly ? 1 : selected ? 2.5 : 1.5,
        opacity: 0.8,
        fillColor: color,
        fillOpacity: 0.42,
        className: "risk-zone-path",
      },
      onEachFeature: (_feature, layer) => {
        if (boundariesOnly) return;
        layer.on("click", () => onSelectArea?.(area.id));
        const coverage = area.coverageDetails;
        const nearestStation = coverage?.nearestStation?.name;
        const responseMinutes = coverage?.estimatedResponseMinutes;
        const minutes = responseMinutes == null ? null : Number(responseMinutes);
        const coverageDetails = [
          nearestStation ? `Nearest station: ${escapeHtml(nearestStation)}` : "",
          minutes == null || !Number.isFinite(minutes) ? "" : `Estimated, straight-line response: ${escapeHtml(responseMinutes)} min`,
        ].filter(Boolean);
        layer.bindPopup(`<b>${escapeHtml(area.name)}</b><br>${hasScore ? `Risk index: ${Number(area.score)}` : "Not enough data"}${coverageDetails.length ? `<br>${coverageDetails.join("<br>")}` : ""}`);
      },
    }).addTo(layers.riskZones);
    const areaPath = { id: String(area.id), area, geometry, color, marker: null };
    areaPaths.push(areaPath);
    if (boundariesOnly || !hasScore || !Array.isArray(area.center) || area.center.length !== 2) continue;
    areaPath.marker = L.marker(area.center, { icon: createRiskScoreIcon(area, color, selected), title: String(area.name ?? "") })
      .on("click", () => onSelectArea?.(area.id))
      .addTo(layers.riskZones);
  }

  const predictionByBarangay = new Map(
    mlPredictions.map((prediction) => [
      String(prediction.barangay_id),
      prediction,
    ]),
  );
  for (const area of areas) {
    if (!area.geometry) continue;
    const prediction = predictionByBarangay.get(String(area.id));
    if (!prediction) continue;
    const color = mlTierColors[prediction.tier] || "#8B939A";
    L.geoJSON(area.geometry, {
      interactive: true,
      style: {
        color,
        weight: 2,
        opacity: 0.9,
        fillColor: color,
        fillOpacity: 0.55,
        className: "ml-prediction-zone",
      },
      onEachFeature: (_feature, layer) => {
        layer.on("click", () => onSelectArea?.(area.id));
        layer.bindPopup(
          `<b>${escapeHtml(area.name)}</b><br>ML probability: ${escapeHtml(Number(prediction.probability).toFixed(4))}<br>Rank ${escapeHtml(String(prediction.rank))} · ${escapeHtml(prediction.tier)}`
        );
      },
    }).addTo(layers.mlPrediction);
  }

  if (!boundariesOnly) {
    const incidentCluster = typeof L.markerClusterGroup === "function"
      ? L.markerClusterGroup({ chunkedLoading: true, showCoverageOnHover: false, maxClusterRadius: 68, disableClusteringAtZoom: 15, spiderfyOnMaxZoom: true })
      : L.layerGroup();
    for (const incident of incidents) {
      if (!hasCoordinates(incident.lat, incident.lng)) continue;
      const level = incidentSeverity(incident);
      const severityLabels = { low: "Low", moderate: "Moderate", high: "High", veryhigh: "Very high" };
      const severityLabel = incident.severityLabel || incident.severity_label || severityLabels[level] || "Not recorded";
      const incidentIcon = L.divIcon({
        className: `incident-marker incident-marker-${level}`,
        html: '<span><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 2c1.5 3.3-.6 4.9.4 7 1-.7 1.3-1.8 1.1-3.1 3.2 2.8 5 5.5 5 8.7a6.5 6.5 0 0 1-13 0c0-3.5 2-6.7 5.5-9.8-.2 2.2.2 3.3 1 4.1C13.4 6.7 12.1 5 12 2Z"/></svg></span>',
        iconSize: [29, 33], iconAnchor: [14, 30],
      });
      const damage = incident.damage_php != null && incident.damage_php !== "" && Number.isFinite(Number(incident.damage_php))
        ? new Intl.NumberFormat("en-PH", { style: "currency", currency: "PHP", maximumFractionDigits: 0 }).format(Number(incident.damage_php))
        : "Not recorded";
      const id = String(incident.id ?? incident.incident_id ?? "Fire incident");
      const detailUrl = `incidents.html?q=${encodeURIComponent(id)}`;
      const marker = L.marker([Number(incident.lat), Number(incident.lng)], { icon: incidentIcon, title: id })
        .bindPopup(`<div class="incident-popup"><b>${escapeHtml(id)}</b><span>${escapeHtml(incident.class || incident.fireClass || incident.fire_class || "Fire incident")}</span><span class="incident-popup-severity incident-popup-severity-${level}">${escapeHtml(severityLabel)}</span><small>${escapeHtml(incident.barangay || "Barangay not recorded")}</small><small>${escapeHtml(incidentDateTime(incident))}</small><small>Damage: ${escapeHtml(damage)}</small>${incident.coordinatesAreMock ? "<small>Mock coordinates</small>" : ""}<a href="${detailUrl}">View details</a></div>`, { offset: L.point(0, -18) })
        .on("click", () => onSelectIncident?.(id));
      incidentCluster.addLayer(marker);
    }
    layers.incidents.addLayer(incidentCluster);
  }

  if (!boundariesOnly) {
    for (const hotspot of hotspots) {
      if (!hasCoordinates(hotspot.lat, hotspot.lng)) continue;
      L.circle([Number(hotspot.lat), Number(hotspot.lng)], {
        radius: 110 + Math.max(0, Math.min(100, Number(hotspot.score) || 0)) * 2,
        color: riskColors.veryhigh, weight: 0, fillColor: riskColors.high, fillOpacity: 0.2,
        className: "hotspot-marker",
      }).addTo(layers.hotspots);
    }

    for (const station of stations) {
      if (!hasCoordinates(station.lat, station.lng)) continue;
      const point = [Number(station.lat), Number(station.lng)];
      stationPoints.push({
        point,
        radius: station.coverageRadiusMeters == null ? Number.NaN : Number(station.coverageRadiusMeters),
      });
      const icon = L.divIcon({
        className: "station-marker",
        html: '<span><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 2.5 20 6v5.8c0 4.9-3.4 8.2-8 10.2-4.6-2-8-5.3-8-10.2V6l8-3.5Z"/><path d="m8.5 12 2.2 2.2 4.8-5"/></svg></span>',
        iconSize: [28, 34], iconAnchor: [14, 17],
      });
      const stationDetails = [
        station.status ? `<small>Status: ${escapeHtml(station.status)}</small>` : "",
        station.contact ? `<small>Contact: ${escapeHtml(station.contact)}</small>` : "",
      ].filter(Boolean).join("");
      L.marker(point, { icon, title: String(station.name ?? "") })
        .bindPopup(`<div class="station-popup"><b>${escapeHtml(station.name)}</b><span>${escapeHtml(station.address ?? station.barangay ?? "")}</span>${stationDetails}</div>`)
        .on("click", () => onSelectStation?.(station))
        .addTo(layers.fireStations);
    }
  }
  const drawStationRings = (minutes) => {
    for (const ring of stationRings.splice(0)) layers.fireStations.removeLayer(ring);
    const selectedRings = Array.isArray(minutes) ? minutes : null;
    for (const station of stationPoints) {
      if (selectedRings !== null) {
        for (const value of selectedRings.map(Number).sort((a, b) => b - a)) {
          const color = riskColors[coverageMinuteBands.indexOf(value) === 0
            ? "low"
            : coverageMinuteBands.indexOf(value) === 1 ? "moderate" : "high"];
          const ring = L.circle(station.point, {
            radius: coverageRingRadiusMeters(value, coverageSpeedMPerMin),
            color,
            weight: 1,
            opacity: 0.58,
            fillColor: color,
            fillOpacity: 0.09,
          }).addTo(layers.fireStations);
          stationRings.push(ring);
        }
      } else if (Number.isFinite(station.radius)) {
        const ring = L.circle(station.point, { radius: station.radius, color: riskColors.low, weight: 1, opacity: 0.5, fillColor: riskColors.low, fillOpacity: mode === "stations" ? 0.15 : 0.075 }).addTo(layers.fireStations);
        stationRings.push(ring);
      }
    }
  };
  drawStationRings(coverageRingMinutes);

  for (const [key, layer] of Object.entries(layers)) {
    if (enabled[key] && (!boundariesOnly || key === "riskZones")) layer.addTo(map);
  }
  return {
    groups: layers,
    setVisibility(key, visible) {
      const layer = layers[key];
      if (!layer) throw new RangeError(`Unknown map layer: ${key}`);
      if (visible && !map.hasLayer(layer)) layer.addTo(map);
      if (!visible && map.hasLayer(layer)) map.removeLayer(layer);
    },
    setCoverageRings(minutes) {
      if (minutes !== null && (!Array.isArray(minutes) || !minutes.every((value) => coverageMinuteBands.includes(Number(value))))) {
        throw new TypeError("Coverage rings must match the server-provided minute bands.");
      }
      drawStationRings(minutes);
    },
    setSelectedArea(id) {
      setAreaSelection(id);
    },
    setMode(nextMode) {
      if (!["risk", "hotspots", "stations"].includes(nextMode)) throw new RangeError(`Unknown map mode: ${nextMode}`);
      mode = nextMode;
      for (const { id, geometry, color } of areaPaths) {
        const selected = id === selectedAreaId;
        geometry.setStyle({
          fillOpacity: mode === "risk" ? 0.42 : 0.2,
          color: selected ? "#220901" : color,
          weight: selected ? 2.5 : 1.5,
        });
      }
      if (!Array.isArray(coverageRingMinutes)) drawStationRings(null);
    },
    destroy() {
      for (const layer of Object.values(layers)) map.removeLayer(layer);
    },
  };
}
