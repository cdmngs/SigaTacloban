import { fetchRiskAreas, RISK_THRESHOLDS } from "../api/risk.js?v=2026-12-15-10-40";
import { fetchBarangays } from "../api/barangays.js?v=2026-12-15-10-40";
import { fetchMapIncidents } from "../api/incidentsPartA.js?v=2026-12-15-10-40";
import { fetchIncidentYears } from "../api/stats.js?v=2026-12-15-10-40";
import { fetchStations } from "../api/stations.js?v=2026-12-15-10-40";
import { fetchWeather } from "../api/weather.js?v=2026-12-15-10-40";
import { nominatimSearch } from "../api/nominatim.js?v=2026-12-15-10-40";
import { MAP_CENTER } from "../api/config.js?v=2026-12-15-10-40";
import { createMap } from "../maps/map-view.js?v=2026-12-15-10-40";
import { addMapLayers } from "../maps/layers.js?v=2026-12-15-10-40";
import { createMapModeControl } from "../ui/map-mode-control.js?v=2026-12-15-10-40";
import { createRiskChip } from "../ui/risk-chip.js?v=2026-12-15-10-40";
import { renderRiskDna } from "../ui/risk-dna-bars.js?v=2026-12-15-10-40";
import { createEmptyState } from "../ui/empty-state.js?v=2026-12-15-10-40";
import { escapeHtml } from "../utils/dom.js?v=2026-12-15-10-40";
import { iconSvg } from "../ui/icons.js?v=2026-12-15-10-40";
import { attachBarangaySearch } from "../ui/barangay-search.js?v=2026-12-15-10-40";
import { openModal } from "../ui/overlays.js?v=2026-12-15-10-40";
import { formatDisplayDate } from "../utils/date.js?v=2026-12-15-10-40";
import {
  APPROVED_MODEL_STALE_DAYS,
  auditModelOutputView,
  fetchMlPrediction,
  fetchMlPredictionDetail,
} from "../api/models.js?v=2026-12-15-10-40";

const styles = ["risk-map.css", "risk-map-responsive.css", "layout-overrides.css", "model-output.css", "ui-notice.css", "map-legend.css"];
const layerOptions = [["riskZones", "Risk zones", "#2E9E5B"], ["mlPrediction", "ML prediction", "var(--color-brand-accent)"], ["incidents", "Incidents", "#941B0C"], ["hotspots", "Hotspots", "#F77F00"], ["fireStations", "Fire stations", "#220901"]];
const riskLevels = [
  ["Low", "#2E9E5B", `0–${RISK_THRESHOLDS.moderate - 1}`, "low"],
  ["Moderate", "#F4C430", `${RISK_THRESHOLDS.moderate}–${RISK_THRESHOLDS.high - 1}`, "moderate"],
  ["High", "#F77F00", `${RISK_THRESHOLDS.high}–${RISK_THRESHOLDS.veryHigh - 1}`, "high"],
  ["Very high", "#D62828", `${RISK_THRESHOLDS.veryHigh}–100`, "veryhigh"],
];
const RISK_PAGE_SIZE = 10;
function yearOptions(years, selectedYear) {
  const availableYears = [...new Set(years.map(Number).filter(Number.isInteger))].sort((a, b) => a - b);
  return `<option value=""${selectedYear == null ? " selected" : ""}>All</option>${availableYears.map((year) => `<option value="${year}"${year === selectedYear ? " selected" : ""}>${year}</option>`).join("")}`;
}
function formatTargetMonth(value) {
  const match = /^(\d{4})-(\d{2})(?:-\d{2})?$/.exec(value || "");
  if (!match) return value || "—";
  const year = Number(match[1]);
  const month = Number(match[2]);
  if (month < 1 || month > 12) return value;
  return formatDisplayDate(new Date(Date.UTC(year, month - 1, 1))).replace(/^\d+\s+/, "");
}
function ensureStyles() {
  for (const file of styles) {
    const id = `phase3-${file}`;
    if (document.getElementById(id)) continue;
    const link = document.createElement("link");
    const version = file === "risk-map.css" ? "2026-12-13-18-40"
      : file === "layout-overrides.css" ? "2026-12-14-19-31"
          : "2026-12-13-12-57";
    link.id = id; link.rel = "stylesheet"; link.href = `assets/css/${file}?v=${file === "layout-overrides.css" ? "2026-12-14-20-21" : file === "map-legend.css" ? "2026-12-15-00-31" : "2026-12-12-11-07"}`; document.head.append(link);
  }
}

function renderRiskMapLoading(main) {
  const layout = document.createElement("section");
  layout.className = "risk-map-screen phase3-page risk-map-loading";
  layout.setAttribute("role", "status");
  layout.setAttribute("aria-label", "Loading risk map");
  layout.setAttribute("aria-busy", "true");
  layout.innerHTML = `<h1 class="visually-hidden">Risk Map</h1>
    <div class="risk-map-details">
    <section class="surface-card computed-risk-section" aria-hidden="true">
      <div class="risk-map-skeleton-heading"><i class="skeleton"></i><i class="skeleton"></i></div>
      <div class="risk-map-skeleton-tabs"><i class="skeleton"></i><i class="skeleton"></i></div>
      <ul class="computed-risk-list">${Array.from({ length: 5 }, () => `<li><div class="risk-map-skeleton-row"><i class="skeleton"></i><span><i class="skeleton"></i><i class="skeleton"></i></span><i class="skeleton"></i></div></li>`).join("")}</ul>
    </section>
    <section class="surface-card selected-area-section" aria-hidden="true">
      <i class="risk-map-skeleton-title skeleton"></i>
      <div class="risk-map-skeleton-panel"><i class="skeleton"></i><i class="skeleton"></i><i class="skeleton"></i></div>
    </section>
  </div>`;
  main.replaceChildren(layout);
}

function renderRiskMapError(main, error, onRetry) {
  const reason = error instanceof Error && error.message ? error.message : "An unexpected map error occurred.";
  const message = escapeHtml(reason);
  const layout = document.createElement("section");
  layout.className = "risk-map-screen phase3-page risk-map-error-state";
  layout.setAttribute("aria-label", "Risk map");
  layout.innerHTML = `<h1 class="visually-hidden">Risk Map</h1>
    <div class="risk-map-details">
    <section class="surface-card computed-risk-section" aria-labelledby="risk-error-list-heading">
      <header class="computed-risk-heading dashboard-bottom-heading"><div><h2 class="eyebrow" id="risk-error-list-heading">Computed risk index</h2><p class="dashboard-panel-subtitle">Risk estimates, not exact predictions of future fires.</p></div></header>
      <div class="risk-map-alert" role="alert"><span aria-hidden="true">${iconSvg("alert", 16)}</span><div><b>Map data could not be loaded</b><p>${message}</p></div></div>
    </section>
    <section class="surface-card selected-area-section" aria-label="Selected area">
      <div class="risk-map-alert" role="alert"><span aria-hidden="true">${iconSvg("alert", 16)}</span><div><b>Selected area could not be loaded</b><p>${message}</p></div></div>
      <button type="button" class="button button-primary risk-map-retry">Retry</button>
    </section>
  </div>`;
  main.replaceChildren(layout);
  layout.querySelector(".risk-map-retry").addEventListener("click", onRetry);
}

export async function mount(main) {
  ensureStyles();
  document.body.classList.add("risk-map-active");
  const params = new URLSearchParams(window.location.search);
  let selectedAreaId = params.get("area");
  let startYear = null;
  let endYear = null;
  let layers = { riskZones: true, mlPrediction: false, incidents: true, hotspots: true, fireStations: true };
  let mode = "risk";
  let showNoData = sessionStorage.getItem("risk-map-no-data-dismissed") !== "true";
  let currentMap;
  let resizeFrame = 0;
  window.addEventListener("resize", () => {
    if (resizeFrame) cancelAnimationFrame(resizeFrame);
    resizeFrame = requestAnimationFrame(() => {
      resizeFrame = 0;
      currentMap?.invalidateSize();
    });
  });
  let layerSet;
  let activeAreas = [];
  let activeIncidents = [];
  let activeStations = [];
  let activeWeather = null;
  let activeMlPredictions = [];
  let updateRiskIndex = () => {};
  let incidentRefreshId = 0;
  const updateAreaQuery = (areaId) => {
    const nextParams = new URLSearchParams(window.location.search);
    if (areaId == null) nextParams.delete("area");
    else nextParams.set("area", String(areaId));
    const query = nextParams.toString();
    window.history.replaceState(null, "", `${window.location.pathname}${query ? `?${query}` : ""}`);
  };
  const selectArea = (areaId, { updateUrl = true } = {}) => {
    const area = activeAreas.find((item) => item.id === String(areaId));
    if (!area) return;
    selectedAreaId = area.id;
    if (updateUrl) updateAreaQuery(selectedAreaId);
    layerSet?.setSelectedArea(selectedAreaId);
    const screen = main.querySelector(".risk-map-screen");
    const prediction = activeMlPredictions.find(
      (item) => String(item.barangay_id) === String(area.id),
    );
    if (screen) showAreaDetails(screen, area, activeWeather, prediction);
    updateRiskIndex({ areaId: selectedAreaId });
  };
  const clearAreaSelection = () => {
    selectedAreaId = null;
    updateAreaQuery(null);
    layerSet?.setSelectedArea(null);
    const screen = main.querySelector(".risk-map-screen");
    if (screen) renderEmptySelectedArea(screen);
    updateRiskIndex();
  };
  const buildLayers = () => addMapLayers(currentMap, {
    areas: activeAreas,
    incidents: activeIncidents,
    stations: activeStations,
    mlPredictions: activeMlPredictions,
    hotspots: activeAreas.map((area) => ({ lat: area.center?.[0], lng: area.center?.[1], score: area.score })),
    selectedAreaId,
    visibility: layers,
    onSelectArea: (id) => selectArea(id),
  });
  const load = async () => {
    renderRiskMapLoading(main);
    try {
      const [areas, incidents, stations, availableYears, weather, barangays, mlPredictionPayload] = await Promise.all([
        fetchRiskAreas(),
        fetchMapIncidents(startYear, endYear),
        fetchStations(),
        fetchIncidentYears(),
        fetchWeather().catch((error) => {
          console.error("Map weather is unavailable.", error);
          return null;
        }),
        fetchBarangays(),
        fetchMlPrediction().catch((error) => {
          if (error.status !== 404) console.warn("ML predictions unavailable.", error);
          return null;
        }),
      ]);
      activeAreas = areas; activeIncidents = incidents; activeStations = stations;
      activeWeather = weather;
      activeMlPredictions = mlPredictionPayload?.items || [];
      render(main, { areas, incidents, stations, weather, availableYears, barangays, mlPredictionPayload });
      const mapHost = main.querySelector(".risk-map-view");
      const created = await createMap(mapHost, { interactive: true, zoom: 12.1 });
      mapHost.querySelector('button[aria-label="Zoom in"]')?.setAttribute("title", "Zoom in (limited at maximum zoom)");
      mapHost.querySelector('button[aria-label="Zoom out"]')?.setAttribute("title", "Zoom out (limited at minimum zoom)");
      currentMap = created.map;
      const controlsPanel = main.querySelector(".risk-map-side-panel");
      created.L.DomEvent.disableClickPropagation(controlsPanel);
      created.L.DomEvent.disableScrollPropagation(controlsPanel);
      layerSet = await buildLayers();
      main.querySelector(".map-loading-veil")?.remove();
      if (!areas.some((area) => area.score != null)) main.querySelector(".map-empty-banner").hidden = !showNoData;
      const selected = areas.find((area) => area.id === selectedAreaId);
      if (selected) selectArea(selected.id, { updateUrl: false });
      await new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve)));
      currentMap.invalidateSize();
      return { weather };
    } catch (error) {
      renderRiskMapError(main, error, () => { void load(); });
      throw error;
    }
  };
  try { await load(); }
  catch { /* Error state is rendered above; the page remains recoverable through Retry. */ }

  function render(main, { areas, incidents, stations, weather, availableYears, barangays, mlPredictionPayload }) {
    const computedCount = areas.filter((area) => area.score != null).length;
    const uncomputedCount = areas.length - computedCount;
    const layout = document.createElement("section");
    layout.className = "risk-map-screen phase3-page";
    layout.setAttribute("aria-label", "Tacloban fire risk map");
    layout.innerHTML = `<h1 class="visually-hidden">Risk Map</h1>
      <div class="risk-map-layout">
      <aside class="map-side-panel risk-map-side-panel surface-card" aria-label="Map filters">
        <button type="button" class="map-side-panel-toggle" aria-expanded="true" aria-controls="risk-map-controls"><span>Map controls</span><span class="map-side-panel-chevron">${iconSvg("chevronDown", 16)}</span></button>
        <div class="map-side-panel-content" id="risk-map-controls">
        <div class="map-empty-banner" role="status" hidden>${iconSvg("info", 16)}<span>No risk data yet</span><button type="button" aria-label="Dismiss" title="Dismiss">${iconSvg("close", 16)}</button></div>
        <section class="map-panel-section search-section" aria-labelledby="risk-panel-search"><header class="dashboard-bottom-heading"><div><h2 class="map-panel-eyebrow eyebrow" id="risk-panel-search">Search</h2></div></header><div class="map-search-area"><div class="map-search-wrap"><div class="map-search-box ui-search-control">${iconSvg("search", 16)}<input id="map-barangay-search" role="combobox" aria-label="Search barangays or addresses" aria-expanded="false" aria-controls="map-search-results" placeholder="Search barangay or address..."><button type="button" aria-label="Locate Tacloban City" title="Locate Tacloban City"><svg aria-hidden="true" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="7"/><path d="M12 2v3m0 14v3M2 12h3m14 0h3"/></svg></button></div><div class="map-search-results" id="map-search-results" role="listbox" aria-label="Search suggestions" hidden></div></div></div></section>
        <section class="map-panel-section view-section" aria-labelledby="risk-panel-view"><header class="dashboard-bottom-heading"><div><h2 class="map-panel-eyebrow eyebrow" id="risk-panel-view">View</h2></div></header><div class="map-mode-slot"></div></section>
        <section class="map-panel-section ml-prediction-legend" aria-labelledby="risk-panel-predictions"><header class="map-panel-heading"><h2 class="map-panel-eyebrow eyebrow" id="risk-panel-predictions">ML prediction tiers</h2><span class="map-target-month">Target: ${escapeHtml(mlPredictionPayload ? formatTargetMonth(mlPredictionPayload.target_month) : "No approved model")}</span></header><div class="map-tier-list"><div class="map-tier-row map-tier-high"><span class="map-tier-badge"><i aria-hidden="true"></i><span>Top tier</span></span><span class="map-tier-description">Top 10</span><span class="map-tier-rank">Rank 1–10</span></div><div class="map-tier-row map-tier-elevated"><span class="map-tier-badge"><i aria-hidden="true"></i><span>Elevated</span></span><span class="map-tier-description">Next 20</span><span class="map-tier-rank">Rank 11–30</span></div><div class="map-tier-row map-tier-lower"><span class="map-tier-badge"><i aria-hidden="true"></i><span>Lower</span></span><span class="map-tier-description">All others</span><span class="map-tier-rank">Rank 31+</span></div></div></section>
        <section class="map-panel-section map-year-filter" aria-label="Incident year range"><header class="dashboard-bottom-heading"><div><h2 class="map-panel-eyebrow eyebrow">Incident years</h2></div></header><div><label class="ui-form-label"><span>From</span><select class="map-year-start ui-form-control">${yearOptions(availableYears, startYear)}</select></label><label class="ui-form-label"><span>To</span><select class="map-year-end ui-form-control">${yearOptions(availableYears, endYear)}</select></label></div></section>
        <section class="map-panel-section layers-section" aria-labelledby="risk-panel-layers"><header class="dashboard-bottom-heading"><div><h2 class="map-panel-eyebrow eyebrow" id="risk-panel-layers">Layers</h2></div></header><div class="map-layer-options report-section-checks">${layerOptions.map(([key, label, color]) => `<label><input type="checkbox" data-layer="${key}"${layers[key] ? " checked" : ""} aria-label="Toggle ${label}"><span class="custom-check" aria-hidden="true">✓</span><span class="layer-dot layer-dot-${key}" style="--layer-color:${color}" aria-hidden="true"></span><span class="layer-name">${label}</span></label>`).join("")}</div></section>
        <p class="map-filter-status" role="status" aria-live="polite" hidden></p>
      </div></aside>
      <div class="risk-map-stage surface-card"><div class="risk-map-view"></div><div class="map-loading-veil"><span class="spinner"></span><b>Preparing Tacloban risk layers</b><small>Loading incidents, risk index and map tiles</small></div>
        <div class="map-risk-legend map-risk-legend-overlay" aria-label="Risk legend"><div>${riskLevels.map(([label, , range, key]) => `<span class="legend-chip risk-${key}" title="Score ${range}"><i aria-hidden="true"></i><b>${label}</b></span>`).join("")}<span class="legend-chip risk-unknown" title="No computed risk score"><i aria-hidden="true"></i><b>No data</b></span></div></div>
        <div class="prediction-timeline glass-panel" role="status" hidden><span class="eyebrow">PREDICTION TIMELINE</span><b>No forecast available.</b></div>
      </div></div>
      <div class="risk-map-details">
        <section class="surface-card computed-risk-section" aria-labelledby="risk-panel-ranked">
          <header class="computed-risk-heading dashboard-bottom-heading"><div><h2 class="eyebrow" id="risk-panel-ranked">Computed risk index</h2><p class="dashboard-panel-subtitle">Risk estimates, not exact predictions of future fires.</p></div></header>
          <div class="risk-index-tabs" role="tablist" aria-label="Risk index categories"><button type="button" role="tab" data-risk-tab="computed" aria-controls="risk-index-list" aria-selected="true">Computed <span class="ui-neutral-pill">${computedCount}</span></button><button type="button" role="tab" data-risk-tab="uncomputed" aria-controls="risk-index-list" aria-selected="false">Not enough data <span class="ui-neutral-pill">${uncomputedCount}</span></button></div>
          <div class="risk-index-tools"><label class="risk-index-tool ui-form-label"><span>Search</span><span class="risk-index-search ui-search-control">${iconSvg("search", 14)}<input type="search" class="risk-index-query" placeholder="Search barangays..."></span></label><label class="risk-index-tool ui-form-label"><span>Sort by</span><select class="risk-index-sort ui-form-control" id="risk-index-sort"><option value="score">Highest score</option><option value="incidents">Incident count</option></select></label></div>
          <ul class="computed-risk-list" id="risk-index-list" aria-live="polite"></ul>
          <footer class="risk-index-footer"><span class="risk-index-showing" aria-live="polite">Showing 0-0 of 0</span><label class="risk-index-page-size"><span>Rows</span><select aria-label="Rows per page"><option value="10" selected>10</option><option value="25">25</option><option value="50">50</option></select></label><div class="risk-index-pagination"><button type="button" class="icon-button risk-page-previous" aria-label="Previous page" title="Previous page" disabled>${iconSvg("chevronLeft", 14)}</button><span class="risk-page-indicator" aria-live="polite">Page 1 of 1</span><button type="button" class="icon-button risk-page-next" aria-label="Next page" title="Next page" disabled>${iconSvg("chevronRight", 14)}</button></div></footer>
        </section>
        <section class="surface-card selected-area-section" aria-label="Selected area"><div class="selected-area-slot"></div></section>
      </div>`;
    main.replaceChildren(layout);
    renderEmptySelectedArea(layout);
    updateRiskIndex = createRiskIndexPager(layout, areas, () => selectedAreaId);
    updateRiskIndex(selectedAreaId == null ? {} : { areaId: selectedAreaId });
    layout.addEventListener("click", (event) => {
      if (event.target.closest(".area-close")) {
        clearAreaSelection();
        return;
      }
      const areaButton = event.target.closest("[data-area]");
      if (areaButton && layout.contains(areaButton)) selectArea(areaButton.dataset.area);
    });
    const host = layout.querySelector(".risk-map-view");
    host.classList.add("risk-map-view");
    const riskLegend = layout.querySelector(".map-risk-legend-overlay");
    const syncRiskLegend = () => {
      riskLegend.hidden = mode !== "risk" || !layers.riskZones;
    };
    syncRiskLegend();
    const modeControl = createMapModeControl({ value: mode, label: "Map visualization", className: "risk-map-mode-control segmented-control", onChange: (next) => {
      mode = next;
      syncRiskLegend();
      const visible = {
        riskZones: layers.riskZones && next === "risk",
        incidents: layers.incidents && next === "risk",
        hotspots: layers.hotspots && next === "hotspots",
        fireStations: layers.fireStations && next === "stations",
      };
      for (const [key, shown] of Object.entries(visible)) layerSet?.setVisibility(key, shown);
    } });
    const modeIcons = modeControl.element.querySelectorAll("button > svg");
    if (modeIcons[0]) modeIcons[0].outerHTML = iconSvg("pin", 13);
    if (modeIcons[2]) modeIcons[2].outerHTML = `<svg aria-hidden="true" width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M3 21h18M5 21V7l7-4 7 4v14M9 10h.01M15 10h.01M9 14h.01M15 14h.01M10 21v-4h4v4"/></svg>`;
    layout.querySelector(".map-mode-slot").append(modeControl.element);
    layout.querySelectorAll("[data-layer]").forEach((input) => input.addEventListener("change", () => {
      layers[input.dataset.layer] = input.checked;
      syncRiskLegend();
      const modeAllows = mode === "risk" || (mode === "hotspots" && input.dataset.layer === "hotspots") || (mode === "stations" && input.dataset.layer === "fireStations");
      layerSet?.setVisibility(input.dataset.layer, input.checked && modeAllows);
    }));
    layout.querySelector(".map-empty-banner button").addEventListener("click", () => {
      showNoData = false;
      sessionStorage.setItem("risk-map-no-data-dismissed", "true");
      layout.querySelector(".map-empty-banner").hidden = true;
    });
    const filterToggle = layout.querySelector(".map-side-panel-toggle");
    const filterContent = layout.querySelector(".map-side-panel-content");
    filterToggle.addEventListener("click", async () => {
      const expanded = filterToggle.getAttribute("aria-expanded") !== "true";
      filterToggle.setAttribute("aria-expanded", String(expanded));
      filterContent.hidden = !expanded;
      await new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve)));
      currentMap?.invalidateSize();
    });
    const refreshIncidents = async () => {
      const start = layout.querySelector(".map-year-start").value;
      const end = layout.querySelector(".map-year-end").value;
      startYear = start ? Number(start) : null;
      endYear = end ? Number(end) : null;
      updateRiskIndex({ resetPage: true });
      const refreshId = ++incidentRefreshId;
      const status = layout.querySelector(".map-filter-status");
      status.hidden = false;
      status.textContent = "Updating incident layers…";
      layout.querySelector(".map-side-panel-content").setAttribute("aria-busy", "true");
      try {
        const nextIncidents = await fetchMapIncidents(startYear, endYear);
        if (refreshId !== incidentRefreshId) return;
        activeIncidents = nextIncidents;
        layerSet?.destroy();
        layerSet = await buildLayers();
      } catch (error) {
        layout.dispatchEvent(new CustomEvent("app:toast", { bubbles: true, detail: { message: error.message || "Map incidents could not be loaded.", type: "error" } }));
      } finally {
        if (refreshId === incidentRefreshId) {
          status.hidden = true;
          layout.querySelector(".map-side-panel-content").removeAttribute("aria-busy");
          currentMap?.invalidateSize();
        }
      }
    };
    const startSelect = layout.querySelector(".map-year-start");
    const endSelect = layout.querySelector(".map-year-end");
    startSelect.addEventListener("change", () => {
      if (startSelect.value && endSelect.value && Number(startSelect.value) > Number(endSelect.value)) endSelect.value = startSelect.value;
      void refreshIncidents();
    });
    endSelect.addEventListener("change", () => {
      if (startSelect.value && endSelect.value && Number(startSelect.value) > Number(endSelect.value)) startSelect.value = endSelect.value;
      void refreshIncidents();
    });
    const locate = layout.querySelector(".map-search-box button");
    locate.addEventListener("click", () => currentMap?.setView(MAP_CENTER, 12.1));
    const input = layout.querySelector(".map-search-box input");
    const results = layout.querySelector(".map-search-results");
    attachBarangaySearch({
      input,
      results,
      barangays,
      searchExtra: nominatimSearch,
      onSelect: (suggestion) => {
        const area = areas.find((item) => item.id === String(suggestion.id));
        const point = Number.isFinite(suggestion.lat) && Number.isFinite(suggestion.lng)
          ? [suggestion.lat, suggestion.lng]
          : area?.center;
        if (Array.isArray(point)) currentMap?.setView(point, 15);
        input.value = "";
      },
      onError: (error) => layout.dispatchEvent(new CustomEvent("app:toast", {
        bubbles: true,
        detail: { message: error.message || "Place search is unavailable.", type: "error" },
      })),
    });
    if (!areas.some((area) => area.score != null)) {
      layout.querySelector(".map-empty-banner").hidden = !showNoData;
    }
    void weather;
  }
}

function createRiskIndexPager(layout, areas, getSelectedAreaId) {
  const computed = areas.filter((area) => area.score != null);
  const uncomputed = areas.filter((area) => area.score == null);
  const list = layout.querySelector(".computed-risk-list");
  const search = layout.querySelector(".risk-index-query");
  const sort = layout.querySelector(".risk-index-sort");
  const pageSizeSelect = layout.querySelector(".risk-index-page-size select");
  let activeTab = "computed";
  let currentPage = 1;
  let pageSize = RISK_PAGE_SIZE;
  let query = "";
  let sortBy = sort.value;

  const getItems = (tab) => {
    const items = (tab === "computed" ? computed : uncomputed).slice();
    items.sort((a, b) => {
      if (sortBy === "incidents") {
        const difference = (Number(b.incidentCount) || 0) - (Number(a.incidentCount) || 0);
        if (difference) return difference;
      } else if (tab === "computed") {
        const difference = (Number(b.score) || 0) - (Number(a.score) || 0);
        if (difference) return difference;
      }
      return String(a.name).localeCompare(String(b.name));
    });
    const normalizedQuery = query.trim().toLocaleLowerCase();
    return normalizedQuery
      ? items.filter((area) => `${area.name} ${area.id} ${area.incidentCount ?? ""}`.toLocaleLowerCase().includes(normalizedQuery))
      : items;
  };
  const render = () => {
    let items = getItems(activeTab);
    if (query && items.length === 0) {
      const otherTab = activeTab === "computed" ? "uncomputed" : "computed";
      if (getItems(otherTab).length) {
        activeTab = otherTab;
        items = getItems(activeTab);
      }
    }
    const pageCount = Math.max(1, Math.ceil(items.length / pageSize));
    currentPage = Math.max(1, Math.min(currentPage, pageCount));
    const start = items.length ? (currentPage - 1) * pageSize : 0;
    const pageItems = items.slice(start, start + pageSize);
    layout.querySelectorAll("[data-risk-tab]").forEach((tab) => {
      tab.setAttribute("aria-selected", String(tab.dataset.riskTab === activeTab));
      tab.classList.toggle("is-active", tab.dataset.riskTab === activeTab);
    });
    layout.querySelector(".risk-index-showing").textContent = items.length
      ? `Showing ${start + 1}-${Math.min(start + pageSize, items.length)} of ${items.length}`
      : "Showing 0-0 of 0";
    layout.querySelector(".risk-page-indicator").textContent = `Page ${currentPage} of ${pageCount}`;
    const previousPage = layout.querySelector(".risk-page-previous");
    const nextPage = layout.querySelector(".risk-page-next");
    previousPage.disabled = currentPage <= 1;
    previousPage.title = previousPage.disabled ? "You're on the first page" : "Previous page";
    nextPage.disabled = currentPage >= pageCount;
    nextPage.title = nextPage.disabled ? "You're on the last page" : "Next page";

    if (!pageItems.length) {
      const empty = document.createElement("li");
      empty.className = "risk-list-empty";
      empty.setAttribute("role", "status");
      empty.textContent = query
        ? "No barangays match your search."
        : activeTab === "computed" ? "No areas have a computed risk score." : "All barangays have enough data.";
      list.replaceChildren(empty);
      return;
    }

    list.replaceChildren(...pageItems.map((area, index) => {
      const level = getRiskLevel(area.score);
      const selected = area.id === getSelectedAreaId();
      const incidentCount = area.incidentCount == null ? "Not enough data" : formatIncidentCount(area.incidentCount);
      const window = area.analysisWindow;
      const period = window?.start_year != null && window?.end_year != null
        ? `${window.start_year}–${window.end_year}`
        : "—";
      const numericScore = Number(area.score);
      const scoreLabel = area.score == null ? "—" : Number.isFinite(numericScore) ? numericScore.toFixed(2) : String(area.score);
      const button = document.createElement("button");
      button.type = "button";
      button.className = `computed-risk-item surface-card dashboard-ranked-row${selected ? " is-selected" : ""}`;
      button.dataset.area = String(area.id);
      button.setAttribute("aria-pressed", String(selected));
      if (selected) button.setAttribute("aria-current", "true");

      const rank = document.createElement("span");
      rank.className = "computed-risk-rank dashboard-ranked-leading";
      rank.textContent = String(start + index + 1);
      rank.setAttribute("aria-label", `Rank ${start + index + 1}`);
      const copy = document.createElement("span");
      copy.className = "computed-risk-copy";
      const name = document.createElement("b");
      name.className = "ranking-name";
      name.textContent = formatBarangayName(area.name);
      const subtext = document.createElement("small");
      subtext.className = "ranking-subtext";
      subtext.textContent = `${incidentCount} · ${period}`;
      copy.append(name, subtext);

      const identity = document.createElement("span");
      identity.className = "computed-risk-identity";
      identity.append(rank, copy);

      const label = level === "unknown" ? "Not enough data" : riskLevelLabel(level);
      const pill = createRiskMapPill(level, label);
      const score = document.createElement("strong");
      score.className = `dashboard-ranked-value risk-score computed-risk-score risk-${level}`;
      score.textContent = scoreLabel;
      score.setAttribute("aria-label", `Risk index score ${scoreLabel}`);
      button.append(identity, pill, score);
      const item = document.createElement("li");
      item.append(button);
      return item;
    }));
  };

  layout.querySelectorAll("[data-risk-tab]").forEach((tab) => tab.addEventListener("click", () => {
    activeTab = tab.dataset.riskTab;
    currentPage = 1;
    render();
  }));
  search.addEventListener("input", () => {
    query = search.value;
    currentPage = 1;
    render();
  });
  sort.addEventListener("change", () => {
    sortBy = sort.value;
    currentPage = 1;
    render();
  });
  pageSizeSelect.addEventListener("change", () => {
    const nextSize = Number(pageSizeSelect.value);
    if (![10, 25, 50].includes(nextSize)) return;
    pageSize = nextSize;
    currentPage = 1;
    render();
  });
  layout.querySelector(".risk-index-tabs").addEventListener("keydown", (event) => {
    if (!["ArrowLeft", "ArrowRight", "Home", "End"].includes(event.key)) return;
    const tabs = [...layout.querySelectorAll("[data-risk-tab]")];
    const currentIndex = tabs.indexOf(document.activeElement);
    if (currentIndex < 0) return;
    event.preventDefault();
    const nextIndex = event.key === "Home" ? 0
      : event.key === "End" ? tabs.length - 1
        : (currentIndex + (event.key === "ArrowRight" ? 1 : -1) + tabs.length) % tabs.length;
    tabs[nextIndex].focus();
    tabs[nextIndex].click();
  });
  layout.querySelector(".risk-page-previous").addEventListener("click", () => {
    currentPage -= 1;
    render();
  });
  layout.querySelector(".risk-page-next").addEventListener("click", () => {
    currentPage += 1;
    render();
  });

  return ({ areaId, resetPage = false } = {}) => {
    if (areaId != null) {
      const area = areas.find((item) => item.id === String(areaId));
      if (area) {
        activeTab = area.score == null ? "uncomputed" : "computed";
        query = "";
        search.value = "";
        const areaIndex = getItems(activeTab).findIndex((item) => item.id === area.id);
        currentPage = areaIndex < 0 ? 1 : Math.floor(areaIndex / pageSize) + 1;
      }
    } else if (resetPage) currentPage = 1;
    render();
  };
}

function formatBarangayName(value) {
  const name = String(value ?? "").trim().replace(/^(?:barangay|brgy\.?|brg\.?|bgy\.?)\s*/i, "");
  return name ? `Brgy. ${name}` : "Barangay name unavailable";
}

function createRiskMapPill(level, label) {
  const pill = level === "unknown" ? document.createElement("span") : createRiskChip(level);
  if (level === "unknown") {
    pill.className = "risk-chip risk-unknown";
    const dot = document.createElement("i");
    dot.setAttribute("aria-hidden", "true");
    const text = document.createElement("span");
    text.textContent = label;
    pill.append(dot, text);
  }
  pill.classList.add("dashboard-severity-pill");
  return pill;
}

function formatIncidentCount(value) {
  if (value == null || value === "") return "—";
  const count = Number(value);
  if (!Number.isFinite(count)) return "—";
  return `${count} ${count === 1 ? "incident" : "incidents"}`;
}

function getRiskLevel(score) {
  const value = Number(score);
  if (!Number.isFinite(value)) return "unknown";
  if (value >= RISK_THRESHOLDS.veryHigh) return "veryhigh";
  if (value >= RISK_THRESHOLDS.high) return "high";
  if (value >= RISK_THRESHOLDS.moderate) return "moderate";
  return "low";
}

function riskLevelLabel(level) {
  return riskLevels.find(([, , , key]) => key === level)?.[0] ?? "Not enough data";
}

function renderEmptySelectedArea(screen) {
  const slot = screen.querySelector(".selected-area-slot");
  if (!slot) return;
  const emptyState = createEmptyState("Select a barangay", "Choose a barangay to see its risk breakdown.", "pin");
  const title = document.createElement("h3");
  title.textContent = emptyState.querySelector("strong").textContent;
  title.className = "dashboard-panel-subtitle";
  emptyState.querySelector("strong").replaceWith(title);
  emptyState.querySelector("small").className = "ranking-subtext";
  slot.replaceChildren(emptyState);
}

function showAreaDetails(screen, area, weather, mlPrediction) {
  const slot = screen.querySelector(".selected-area-slot");
  if (!slot) return;
  const areaWindow = area.analysisWindow;
  const period = areaWindow?.start_year != null && areaWindow?.end_year != null
    ? `${areaWindow.start_year}–${areaWindow.end_year}`
    : "—";
  const displayName = formatBarangayName(area.name);
  const incidents = escapeHtml(formatIncidentCount(area.incidentCount));
  if (area.score == null) {
    slot.innerHTML = `    <aside class="area-detail-panel area-detail-inline" aria-label="Selected area: ${escapeHtml(displayName)}">
      <div class="area-panel-heading"><div><h3 class="ranking-name">${escapeHtml(displayName)}</h3><p class="ranking-subtext">${incidents} · ${escapeHtml(period)}</p></div><button type="button" class="area-close icon-button" aria-label="Close selected area" title="Close selected area">${iconSvg("close", 16)}</button></div>
      <div class="selected-area-no-data"><b>Not enough data</b><span>Risk score unavailable for ${escapeHtml(period)}.</span></div>
    </aside>`;
    void renderSelectedAreaModelOutput(slot, area.id, mlPrediction);
    return;
  }
  const level = area.level ?? getRiskLevel(area.score);
  const score = Number(area.score);
  const scoreLabel = Number.isFinite(score) ? score.toFixed(2) : String(area.score);
  const temperature = formatWeatherNumber(weather?.temperatureC, 1);
  const humidity = formatWeatherNumber(weather?.humidityPercent, 0);
  const wind = formatWeatherNumber(weather?.windKph, 1);
  const temperatureLabel = temperature === "—" ? "—" : `${temperature}°C`;
  const humidityLabel = humidity === "—" ? "—" : `${humidity}%`;
  const windLabel = wind === "—" ? "—" : `${wind} km/h${weather?.windDirection ? ` ${escapeHtml(weather.windDirection)}` : ""}`;
  slot.innerHTML = `<aside class="area-detail-panel area-detail-inline" aria-label="Selected area: ${escapeHtml(displayName)}">
    <div class="area-panel-heading"><div><h3 class="ranking-name">${escapeHtml(displayName)}</h3><p class="ranking-subtext">${incidents} · ${escapeHtml(period)}</p></div><button type="button" class="area-close icon-button" aria-label="Close selected area" title="Close selected area">${iconSvg("close", 16)}</button></div>
    <div class="selected-risk-summary"><span class="area-risk-chip"></span><strong class="selected-risk-number risk-${level}">${escapeHtml(scoreLabel)}/100</strong></div>
    <section class="area-factors" aria-labelledby="risk-area-components"><h3 id="risk-area-components">Computed components</h3><div class="area-dna"></div></section>
    <div class="area-weather-row" aria-label="Recent weather"><span><b>${temperatureLabel}</b><small>Temperature</small></span><span><b>${humidityLabel}</b><small>Humidity</small></span><span><b>${windLabel}</b><small>Wind</small></span></div>
    <div class="area-actions"><a class="button button-primary" href="what-if.html?area=${encodeURIComponent(area.id)}">Run What-If</a><a class="button button-secondary" href="reports.html?area=${encodeURIComponent(area.id)}">Generate report</a></div>
  </aside>`;
  const chip = createRiskChip(level);
  chip.classList.add("dashboard-severity-pill");
  slot.querySelector(".area-risk-chip").append(chip);
  const dna = slot.querySelector(".area-dna");
  renderRiskDna(dna, area.factors);
  dna.querySelectorAll(".dna-row > b").forEach((value) => {
  value.textContent = value.textContent.replace(/(-?\d+(?:\.\d+)?)%$/, (_, number) => `${Number(number).toFixed(1)}%`);
  });
  dna.querySelectorAll(".dna-row").forEach((row) => {
    const identity = document.createElement("span");
    identity.className = "dna-identity";
    identity.append(row.querySelector(".dna-icon"), row.querySelector(".dna-label"));
    row.prepend(identity);
  });

  void renderSelectedAreaModelOutput(slot, area.id, mlPrediction);
}

function formatWeatherNumber(value, fractionDigits) {
  if (value == null || value === "" || !Number.isFinite(Number(value))) return "—";
  const formatted = Number(value).toFixed(fractionDigits);
  return String(Number(formatted));
}

async function renderSelectedAreaModelOutput(slot, barangayId, prediction) {
  slot.querySelector(".ml-selected-output")?.remove();
  if (!prediction) return;
  const card = document.createElement("section");
  card.className = "ml-selected-output surface-card ml-output-loading";
  card.setAttribute("aria-label", "Model output");
  card.setAttribute("aria-busy", "true");
  card.innerHTML = `<header class="dashboard-bottom-heading ml-output-heading"><div><h3 class="eyebrow">Model output</h3><p class="dashboard-panel-subtitle">Monthly prediction and barangay ranking.</p></div><span class="risk-chip dashboard-severity-pill risk-unknown"><i aria-hidden="true"></i><span>Experimental</span></span></header><div class="ml-output-skeleton" aria-hidden="true"><i></i><i></i><i></i></div>`;
  slot.append(card);
  try {
    const payload = await fetchMlPredictionDetail(barangayId);
    if (!card.isConnected) return;
    if (!payload) {
      card.remove();
      return;
    }
    const score = escapeHtml(Number(payload.probability).toFixed(4));
    const baseline = escapeHtml(Number(payload.baseline_rate).toFixed(4));
    const neighborRate = escapeHtml(Number(payload.feature_values?.neighbor_smoothed_historical_rate ?? 0).toFixed(4));
    const targetMonth = escapeHtml(formatTargetMonth(payload.target_month));
    card.className = "ml-selected-output surface-card";
    card.removeAttribute("aria-busy");
    card.innerHTML = `<header class="dashboard-bottom-heading ml-output-heading"><div><h3 class="eyebrow">Model output</h3><p class="dashboard-panel-subtitle">Monthly prediction and barangay ranking.</p></div></header>
      <div class="ui-notice ml-output-notice" role="note"><span class="ui-notice__icon" aria-hidden="true">${iconSvg("info", 16)}</span><div class="ui-notice__content"><b>Experimental</b><p>${escapeHtml(payload.notice)}</p></div></div>
      <dl class="ml-output-list">
        <div><dt>Score</dt><dd><span>${score}</span><span class="risk-chip dashboard-severity-pill risk-unknown ml-output-tier"><i aria-hidden="true"></i><span>${escapeHtml(payload.tier)}</span></span></dd></div>
        <div><dt>Target month</dt><dd>${targetMonth}</dd></div>
        <div><dt>ML rank</dt><dd>${escapeHtml(String(payload.rank))}</dd></div>
      </dl>
      <details class="ml-model-inputs"><summary aria-expanded="false">Model inputs</summary><dl class="ml-output-list">
        <div><dt>Baseline smoothed rate</dt><dd>${baseline}</dd></div>
        <div><dt>12-month count</dt><dd>${escapeHtml(String(payload.feature_values?.incident_count_last_12m ?? "—"))}</dd></div>
        <div><dt>Months since incident</dt><dd>${escapeHtml(String(payload.feature_values?.months_since_last_incident ?? "—"))}</dd></div>
        <div><dt>Neighbor smoothed rate</dt><dd>${neighborRate}</dd></div>
      </dl></details>
      <button type="button" class="button button-secondary ml-model-card-button">Model card</button>`;
    card.querySelector(".ml-model-card-button").addEventListener("click", () => openModelCardModal(payload));
    card.querySelector(".ml-model-inputs")?.addEventListener("toggle", (event) => {
      event.currentTarget.querySelector("summary")?.setAttribute("aria-expanded", String(event.currentTarget.open));
    });
    void auditModelOutputView();
  } catch (error) {
    console.warn("Approved model output could not be loaded.", error);
    if (!card.isConnected) return;
    const reason = error instanceof Error && error.message ? error.message : "Model output could not be loaded.";
    card.className = "ml-selected-output surface-card ml-output-error";
    card.removeAttribute("aria-busy");
    card.innerHTML = `<div class="risk-map-alert" role="alert"><span aria-hidden="true">${iconSvg("alert", 16)}</span><div><b>Model output could not be loaded</b><p>${escapeHtml(reason)}</p></div></div>`;
  }
}

function approvedModelIsStale(approvedAt) {
  if (!approvedAt) return false;
  const timestamp = Date.parse(approvedAt);
  if (!Number.isFinite(timestamp)) return false;
  return Date.now() - timestamp > APPROVED_MODEL_STALE_DAYS * 24 * 60 * 60 * 1000;
}

function openModelCardModal(payload) {
  const content = document.createElement("div");
  content.className = "ml-model-card risk-map-model-card";
  content.innerHTML = `<dl>
    <dt>Target month</dt><dd>${escapeHtml(formatTargetMonth(payload?.target_month))}</dd>
    <dt>Probability</dt><dd>${escapeHtml(Number(payload?.probability).toFixed(4))}</dd>
    <dt>Rank / tier</dt><dd>${escapeHtml(String(payload?.rank))} / ${escapeHtml(payload?.tier || "—")}</dd>
    <dt>Baseline rate</dt><dd>${escapeHtml(Number(payload?.baseline_rate).toFixed(4))}</dd>
    <dt>Key features</dt><dd>${escapeHtml(JSON.stringify(payload?.feature_values || {}))}</dd>
    <dt>Global top features</dt><dd>${escapeHtml((payload?.global_top_features || []).join(", ") || "—")}</dd>
    <dt>Notice</dt><dd>${escapeHtml(payload?.notice || "—")}</dd>
  </dl>`;
  openModal({ title: "Model card", content, initialFocus: ".modal-panel" });
}
