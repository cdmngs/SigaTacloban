import { getCoverage } from "../api/coverage.js?v=2026-12-15-10-40";
import { createStation, deactivateStation, updateStation } from "../api/stations.js?v=2026-12-15-10-40";
import { fetchRiskAreas } from "../api/risk.js?v=2026-12-15-10-40";
import { fetchBarangays } from "../api/barangays.js?v=2026-12-15-10-40";
import { fetchIncidents } from "../api/incidents.js?v=2026-12-15-10-40";
import { createMap } from "../maps/map-view.js?v=2026-12-15-10-40";
import { createLocationPicker } from "../maps/picker.js?v=2026-12-15-10-40";
import { addMapLayers } from "../maps/layers.js?v=2026-12-15-10-40";
import { createMapModeControl } from "../ui/map-mode-control.js?v=2026-12-15-10-40";
import { openConfirm, openModal } from "../ui/overlays.js?v=2026-12-15-10-40";
import { escapeHtml } from "../utils/dom.js?v=2026-12-15-10-40";
import { iconSvg } from "../ui/icons.js?v=2026-12-15-10-40";
import { attachBarangaySearch } from "../ui/barangay-search.js?v=2026-12-15-10-40";
import { searchBarangays } from "../utils/barangay-sort.js?v=2026-12-15-10-40";
import { rolePermissions } from "../core/permissions.js?v=2026-12-15-10-40";

const styles = ["phase4-pages.css", "coverage.css"];
const esc = escapeHtml;

function ensureStyles() {
  for (const file of styles) {
    const id = `phase4-${file}`;
    if (document.getElementById(id)) continue;
    const link = document.createElement("link");
    link.id = id;
    link.rel = "stylesheet";
    link.href = `assets/css/${file}?v=2026-12-15-10-40`;
    document.head.append(link);
  }
}

function displayNumber(value, digits = 1) {
  const number = Number(value);
  return Number.isFinite(number)
    ? new Intl.NumberFormat("en-PH", { maximumFractionDigits: digits }).format(number)
    : "—";
}

function isActive(station) {
  return station.operational === true || station.is_operational === true || station.active === true;
}

export function canManageStations(user) {
  return rolePermissions[user?.role]?.capabilities.stationPlanning === true;
}

function itemByAreaId(items) {
  return new Map(items.map((item) => [String(item.barangay_id), item]));
}

function showToast(main, message, type = "error") {
  main.dispatchEvent(new CustomEvent("app:toast", {
    bubbles: true,
    detail: { message, type },
  }));
}

function openStationEditor({ main, user, station, barangays, refresh }) {
  const editing = Boolean(station);
  const content = document.createElement("form");
  content.className = "station-editor-content";
  content.innerHTML = `
    <div class="station-editor-grid">
      <label>Station name <input name="name" maxlength="160" required value="${esc(station?.name ?? "")}" autocomplete="organization"></label>
      <label>Station code <input name="station_code" maxlength="48" value="${esc(station?.stationCode ?? "")}"></label>
      <label class="station-editor-wide">Address <input name="address" maxlength="255" value="${esc(station?.address ?? "")}" autocomplete="street-address"></label>
      <label class="station-editor-wide">Barangay
        <select name="barangay_id">
          <option value="">Not specified</option>
          ${barangays.map((area) => `<option value="${esc(area.id)}"${String(area.id) === String(station?.barangayId ?? "") ? " selected" : ""}>${esc(area.name)}</option>`).join("")}
        </select>
      </label>
    </div>
    <div class="station-editor-location-heading"><b>Station location</b><small>Select the map or enter coordinates.</small></div>
    <div class="station-editor-map" role="region" aria-label="Pick station location"><p class="station-map-loading" role="status">Loading location picker…</p></div>
    <div class="station-editor-coordinates">
      <label>Latitude <input name="latitude" inputmode="decimal" type="number" step="any" min="-90" max="90" required value="${station?.lat == null ? "" : esc(station.lat)}"></label>
      <label>Longitude <input name="longitude" inputmode="decimal" type="number" step="any" min="-180" max="180" required value="${station?.lng == null ? "" : esc(station.lng)}"></label>
    </div>
    <div class="station-editor-error" role="alert" hidden></div>`;
  const footer = document.createElement("footer");
  footer.className = "dialog-actions modal-fixed-footer station-editor-actions";
  footer.innerHTML = '<button type="button" class="button button-secondary overlay-cancel">Cancel</button><button type="button" class="button button-primary station-editor-save">Save station</button>';
  let busy = false;
  let createdMap = null;
  let picker = null;
  const close = openModal({
    title: editing ? "Edit fire station" : "Add fire station",
    subtitle: "Manage an active station and its location.",
    content,
    footer,
    initialFocus: 'input[name="name"]',
    canClose: () => !busy,
    onClose: () => {
      picker?.destroy();
      createdMap?.destroy();
    },
  });
  document.querySelector(".modal-panel:last-child")?.classList.add("station-editor-modal");
  const error = content.querySelector(".station-editor-error");
  const saveButton = footer.querySelector(".station-editor-save");
  const latitudeInput = content.elements.latitude;
  const longitudeInput = content.elements.longitude;
  const setError = (message) => {
    error.textContent = message;
    error.hidden = !message;
  };
  const setBusy = (value) => {
    busy = value;
    saveButton.disabled = value;
    saveButton.textContent = value ? "Saving…" : "Save station";
    footer.querySelector(".overlay-cancel").disabled = value;
  };
  saveButton.addEventListener("click", () => content.requestSubmit());

  void (async () => {
    try {
      createdMap = await createMap(content.querySelector(".station-editor-map"), { zoom: 13 });
      content.querySelector(".station-map-loading")?.remove();
      picker = await createLocationPicker(createdMap.map, {
        initialPoint: station?.lat != null && station?.lng != null ? [station.lat, station.lng] : null,
        onChange: (point) => {
          if (!point) return;
          latitudeInput.value = Number(point[0]).toFixed(7);
          longitudeInput.value = Number(point[1]).toFixed(7);
        },
      });
      if (!content.isConnected) {
        picker.destroy();
        createdMap.destroy();
        return;
      }
      if (station?.lat != null && station?.lng != null) {
        createdMap.map.setView([Number(station.lat), Number(station.lng)], 14);
      }
      requestAnimationFrame(() => createdMap?.map.invalidateSize({ animate: false, pan: false }));
    } catch (mapError) {
      const mapStatus = content.querySelector(".station-map-loading");
      if (mapStatus) {
        mapStatus.textContent =
          `Location picker unavailable: ${mapError.message || "map could not be loaded"}. You can still enter coordinates.`;
        mapStatus.classList.add("is-error");
      }
    }
  })();

  const updateMapPoint = () => {
    const latitude = Number(latitudeInput.value);
    const longitude = Number(longitudeInput.value);
    if (latitudeInput.value && longitudeInput.value
      && Number.isFinite(latitude) && Number.isFinite(longitude)
      && latitude >= -90 && latitude <= 90 && longitude >= -180 && longitude <= 180) {
      picker?.setPoint([latitude, longitude]);
    }
  };
  latitudeInput.addEventListener("input", updateMapPoint);
  longitudeInput.addEventListener("input", updateMapPoint);
  content.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (busy) return;
    const formData = new FormData(content);
    const payload = {
      name: String(formData.get("name") ?? "").trim(),
      station_code: String(formData.get("station_code") ?? "").trim() || null,
      address: String(formData.get("address") ?? "").trim() || null,
      barangay_id: formData.get("barangay_id") ? Number(formData.get("barangay_id")) : null,
      latitude: Number(formData.get("latitude")),
      longitude: Number(formData.get("longitude")),
    };
    if (!payload.name || !Number.isFinite(payload.latitude) || !Number.isFinite(payload.longitude)) {
      setError("Enter a station name and valid latitude and longitude.");
      return;
    }
    setBusy(true);
    setError("");
    try {
      if (editing) await updateStation(station.id, payload);
      else await createStation(payload);
      close();
      showToast(main, editing ? "Station updated." : "Station added.", "success");
      await refresh();
      main.querySelector(".add-station-header")?.focus();
    } catch (saveError) {
      setError(saveError.message || "The station could not be saved.");
      setBusy(false);
    }
  });
}

function openStationDeactivation({ main, user, station, refresh }) {
  openConfirm({
    title: "Deactivate station?",
    subtitle: "The station and its history will be retained.",
    message: `Deactivate "${station.name}"? It will no longer be used in coverage estimates.`,
    confirmLabel: "Deactivate",
    onConfirm: async () => {
      try {
        await deactivateStation(station.id);
        showToast(main, "Station deactivated. Coverage estimates have been updated.", "success");
        await refresh();
      } catch (error) {
        showToast(main, error.message || "The station could not be deactivated.");
      }
    },
  });
}

function renderStationRows(stations, canManage) {
  if (!stations.length) {
    return `<tr><td colspan="${canManage ? 5 : 4}"><div class="station-directory-empty"><span class="station-directory-empty-icon" aria-hidden="true">${iconSvg("pin", 22)}</span><strong>No stations yet</strong><p>Add your first station to calculate coverage.</p>${canManage ? `<button class="button button-secondary button-sm add-station-empty" type="button">${iconSvg("plus", 13)}Add a station</button>` : ""}</div></td></tr>`;
  }
  return stations.map((station, index) => `
    <tr data-station-index="${index}"${Number.isFinite(Number(station.lat)) && Number.isFinite(Number(station.lng)) ? ' tabindex="0" aria-label="Focus map on station"' : ""}>
      <td class="station-directory-info station-column-location"><b>${esc(station.name)}</b><small class="station-directory-code">Code ${esc(station.stationCode || "—")}</small><small class="station-directory-address">${esc(station.address || "—")}</small></td>
      <td class="station-column-barangay">${esc(station.barangay || "—")}</td>
      <td class="station-column-status"><span class="station-status ${isActive(station) ? "is-active" : "is-inactive"}">${isActive(station) ? "Active" : "Inactive"}</span></td>
      <td class="station-column-coordinates">${station.lat == null || station.lng == null ? "—" : `${displayNumber(station.lat, 5)}, ${displayNumber(station.lng, 5)}`}</td>
      ${canManage ? `<td class="station-column-actions"><div class="station-row-actions" hidden><button type="button" data-station-edit="${index}">Edit</button>${isActive(station) ? `<button type="button" data-station-deactivate="${index}">Deactivate</button>` : ""}</div><button type="button" class="coverage-station-action-menu-trigger" aria-label="Actions for ${esc(station.name)}" aria-haspopup="menu" aria-expanded="false">${iconSvg("more", 18)}</button></td>` : ""}
    </tr>`).join("");
}

function renderUnderserved(items, areas, showAll = false, selectedAreaId = null) {
  if (!items.length) return '<div class="coverage-empty-state"><p>No underserved barangays were returned.</p></div>';
  const riskByName = new Map(areas.map((area) => [String(area.name).toLowerCase(), area]));
  const visibleItems = showAll ? items : items.slice(0, 5);
  const rows = visibleItems.map((item, index) => {
    const area = riskByName.get(String(item.barangay).toLowerCase());
    const response = displayNumber(item.estimated_response_minutes, 2);
    const distance = displayNumber(item.distance_m, 0);
    const active = String(item.barangay_id) === String(selectedAreaId);
    const level = String(area?.level || "").trim();
    const riskKey = level.toLowerCase().replace(/[\s_-]+/g, "");
    const riskLabels = { low: "Low", moderate: "Moderate", high: "High", veryhigh: "Very high" };
    const riskLabel = Object.hasOwn(riskLabels, riskKey) ? riskLabels[riskKey] : level;
    const riskClass = Object.hasOwn(riskLabels, riskKey) ? riskKey : "unknown";
    const severity = riskLabel
      ? `<span class="risk-chip dashboard-severity-pill risk-${riskClass}"><i aria-hidden="true"></i><span>${esc(riskLabel)} risk</span></span>`
      : "";
    return `<button type="button" class="dashboard-ranked-row coverage-underserved-row${active ? " active" : ""}${index === visibleItems.length - 1 ? " is-last" : ""}" data-area="${esc(item.barangay_id)}" aria-label="Focus map on ${esc(item.barangay)}" aria-pressed="${active}">
      <span class="underserved-copy coverage-underserved-copy"><b class="ranking-name">${esc(item.barangay)}</b><small class="ranking-subtext">${distance} m from ${esc(item.nearest_station?.name || "nearest active station")}</small></span>
      ${severity}<strong class="dashboard-ranked-value coverage-response-time">${response} min</strong>
    </button>`;
  }).join("");
  return `<div class="underserved-list coverage-underserved-list${showAll ? " is-expanded" : ""}" id="coverage-summary-underserved-list" role="region" aria-label="Underserved barangays" tabindex="0">${rows}${items.length > 5 ? `<button type="button" class="button button-secondary coverage-show-all" aria-controls="coverage-summary-underserved-list" aria-expanded="${showAll}">${showAll ? "Show fewer" : `Show all ${items.length}`}</button>` : ""}</div>`;
}

export async function mount(main, user) {
  ensureStyles();
  main.innerHTML = '<div class="phase4-page phase4-loading"><div class="skeleton phase4-title-skeleton"></div><div class="coverage-skeleton"><div class="skeleton"></div><div class="skeleton"></div></div></div>';
  const retry = () => mount(main, user);
  let destroyMap;
  try {
    const [coverage, areas, incidents, barangays] = await Promise.all([
      getCoverage(), fetchRiskAreas(), fetchIncidents(), fetchBarangays(),
    ]);
    const stations = Array.isArray(coverage.stations) ? coverage.stations : [];
    const activeStations = stations.filter(isActive);
    const hasStationsWithCoordinates = stations.some((station) => (
      station.lat != null
      && station.lng != null
      && Number.isFinite(Number(station.lat))
      && Number.isFinite(Number(station.lng))
    ));
    const items = Array.isArray(coverage.items) ? coverage.items : [];
    const underserved = Array.isArray(coverage.underserved) ? coverage.underserved : [];
    const configuration = coverage.configuration ?? { minute_bands: [], speed_m_per_min: null, target_minutes: null };
    const summary = coverage.summary ?? {};
    const minuteBands = Array.isArray(configuration.minute_bands) ? configuration.minute_bands : [];
    const canManage = canManageStations(user);
    let stationActionMenu = null;
    const closeStationActionMenu = (restoreFocus = false) => {
      const current = stationActionMenu;
      if (!current) return;
      document.removeEventListener("pointerdown", current.onPointerDown);
      document.removeEventListener("focusin", current.onFocusIn);
      current.menu.removeEventListener("keydown", current.onKeydown);
      window.removeEventListener("scroll", current.onScroll, true);
      window.removeEventListener("resize", current.onResize);
      current.menu.remove();
      current.trigger.setAttribute("aria-expanded", "false");
      stationActionMenu = null;
      if (restoreFocus && current.trigger.isConnected) current.trigger.focus();
    };
    const openStationActionMenu = (trigger, sourceActions, station, focusLast = false) => {
      closeStationActionMenu();
      const sourceButtons = [...sourceActions.querySelectorAll("[data-station-edit], [data-station-deactivate]")];
      const menu = document.createElement("div");
      menu.className = "coverage-station-action-menu";
      menu.setAttribute("role", "menu");
      menu.setAttribute("aria-label", `Actions for ${station.name}`);
      menu.innerHTML = sourceButtons.map((button) => {
        const action = button.hasAttribute("data-station-deactivate") ? "deactivate" : "edit";
        const separator = action === "deactivate" ? '<div class="coverage-station-action-divider" role="separator"></div>' : "";
        return `${separator}<button type="button" role="menuitem" class="${action === "deactivate" ? "danger" : ""}" data-menu-action="${action}">${button.textContent.trim()}</button>`;
      }).join("");
      document.body.append(menu);
      const rect = trigger.getBoundingClientRect();
      const menuWidth = menu.offsetWidth;
      const menuHeight = menu.offsetHeight;
      const gap = 4;
      const opensUp = window.innerHeight - rect.bottom < menuHeight + gap && rect.top >= menuHeight + gap;
      const left = Math.max(8, Math.min(window.innerWidth - menuWidth - 8, rect.right - menuWidth));
      const proposedTop = opensUp ? rect.top - menuHeight - gap : rect.bottom + gap;
      const top = Math.max(8, Math.min(window.innerHeight - menuHeight - 8, proposedTop));
      menu.style.left = `${left}px`;
      menu.style.top = `${top}px`;
      if (opensUp) menu.classList.add("opens-up");
      trigger.setAttribute("aria-expanded", "true");

      const onPointerDown = (event) => {
        if (!menu.contains(event.target) && !trigger.contains(event.target)) closeStationActionMenu();
      };
      const onFocusIn = (event) => {
        if (!menu.contains(event.target) && !trigger.contains(event.target)) closeStationActionMenu();
      };
      const onKeydown = (event) => {
        const items = [...menu.querySelectorAll('[role="menuitem"]')];
        const index = items.indexOf(document.activeElement);
        if (event.key === "Escape") {
          event.preventDefault();
          event.stopPropagation();
          closeStationActionMenu(true);
        } else if (event.key === "ArrowDown" || event.key === "ArrowUp") {
          event.preventDefault();
          const step = event.key === "ArrowDown" ? 1 : -1;
          items[(index + step + items.length) % items.length]?.focus();
        } else if (event.key === "Home" || event.key === "End") {
          event.preventDefault();
          (event.key === "Home" ? items[0] : items.at(-1))?.focus();
        }
      };
      const onScroll = () => closeStationActionMenu();
      const onResize = () => closeStationActionMenu();
      stationActionMenu = { menu, trigger, onPointerDown, onFocusIn, onKeydown, onScroll, onResize };
      document.addEventListener("pointerdown", onPointerDown);
      document.addEventListener("focusin", onFocusIn);
      menu.addEventListener("keydown", onKeydown);
      window.addEventListener("scroll", onScroll, true);
      window.addEventListener("resize", onResize);
      menu.querySelectorAll("[data-menu-action]").forEach((menuItem) => menuItem.addEventListener("click", (event) => {
        event.stopPropagation();
        const sourceButton = sourceButtons.find((button) => (
          menuItem.dataset.menuAction === "deactivate"
            ? button.hasAttribute("data-station-deactivate")
            : button.hasAttribute("data-station-edit")
        ));
        closeStationActionMenu();
        sourceButton?.click();
      }));
      const menuItems = [...menu.querySelectorAll('[role="menuitem"]')];
      (focusLast ? menuItems.at(-1) : menuItems[0])?.focus();
    };
    const coveredPercentage = summary.coverage_percent == null ? "—" : `${displayNumber(summary.coverage_percent)}%`;
    const areaItems = itemByAreaId(items);
    const areasWithCoverage = areas.map((area) => {
      const result = areaItems.get(String(area.id));
      return {
        ...area,
        coverageDetails: result ? {
          nearestStation: result.nearest_station,
          estimatedResponseMinutes: result.estimated_response_minutes,
        } : null,
      };
    });
    const emptyMessage = coverage.empty_reason || "No coverage estimates are available.";
    const emptyState = coverage.available
      ? ""
      : `<div class="coverage-no-estimate" role="status">${esc(emptyMessage)}</div>`;
    const ringsDisabled = activeStations.length === 0;
    let showAllUnderserved = false;
    let selectedAreaId = null;
    main.innerHTML = `<div class="phase4-page coverage-page">
      <header class="phase4-heading"><div><span class="eyebrow">Operational readiness</span><h1>Station coverage</h1><p>Coverage is estimated using straight-line distance from active stations to barangay centroids.</p></div><div class="coverage-header-actions">${canManage ? `<button class="button button-secondary add-station-header" type="button">${iconSvg("plus", 14)}Add station</button>` : ""}<a class="button button-primary" href="reports.html">${iconSvg("file", 14)}Generate report</a></div></header>
      ${emptyState}
      <section class="coverage-kpis" aria-label="Coverage summary">
        <article class="card coverage-kpi trend-kpi trend-neutral"><small>Active stations</small><strong>${activeStations.length}</strong><span>${stations.length} total ${stations.length === 1 ? "record" : "records"}</span></article>
        <article class="card coverage-kpi trend-kpi trend-neutral"><small>Covered barangays</small><strong>${coveredPercentage}</strong><span>${summary.covered_count == null ? "Unavailable" : `${summary.covered_count} of ${summary.evaluated_barangays} evaluated`}</span></article>
        <article class="card coverage-kpi trend-kpi trend-neutral"><small>Underserved</small><strong>${summary.underserved_count == null ? "—" : summary.underserved_count}</strong><span>${summary.underserved_count == null ? "Unavailable" : `Target: ${displayNumber(configuration.target_minutes, 1)} min`}</span></article>
        <article class="card coverage-kpi trend-kpi trend-neutral"><small>Response assumption</small><strong>${configuration.speed_m_per_min == null ? "—" : `${displayNumber(configuration.speed_m_per_min, 0)} m/min`}</strong><span>Straight-line only</span></article>
      </section>
      <section class="card coverage-toolbar" aria-label="Map controls">
        <div class="coverage-search-wrap"><span class="coverage-toolbar-label">Search</span><div class="coverage-search">${iconSvg("search", 16)}<label class="sr-only" for="coverage-barangay-search">Search barangay</label><input id="coverage-barangay-search" aria-label="Search barangay" placeholder="Search barangay" autocomplete="off"><button type="button" aria-label="Locate matching barangay" title="Locate matching barangay">${iconSvg("pin", 16)}</button></div><div class="coverage-search-results" role="listbox" aria-label="Search suggestions" hidden></div></div>
        <div class="coverage-mode-slot"><span class="coverage-toolbar-label">View</span></div>
        <div class="coverage-layer-toggles" aria-label="Map layers"><b class="coverage-toolbar-label">Layers</b><div class="coverage-layer-options">${[
          ["riskZones", "Risk zones", true],
          ["incidents", "Incidents", true],
          ["hotspots", "Hotspots", false],
          ["fireStations", "Stations", activeStations.length > 0],
        ].map(([layer, label, checked]) => {
          const unavailable = ["fireStations", "coverageRings"].includes(layer) && activeStations.length === 0;
          return `<label class="coverage-layer-toggle"${unavailable ? ' title="No stations yet"' : ""}><input type="checkbox" data-layer="${layer}"${checked ? " checked" : ""}${unavailable ? " disabled" : ""}><span>${label}</span></label>`;
        }).join("")}</div></div>
        <div class="coverage-response-row"><span class="coverage-toolbar-label">Response rings</span><div class="coverage-rings-legend" aria-label="Response rings">${minuteBands.map((minute) => `<label class="coverage-ring-band" data-minute="${esc(minute)}"${ringsDisabled ? ' title="No stations yet"' : ""}><input type="checkbox" value="${esc(minute)}" checked${ringsDisabled ? " disabled" : ""}><span>${esc(minute)} min</span></label>`).join("")}</div></div>
      </section>
      <div class="coverage-layout"><section class="card incident-map-card coverage-map-card" aria-label="Coverage map"><header class="coverage-map-header"><div><h2>Coverage map</h2><p>Response rings from active stations</p></div></header><div class="coverage-map-view incident-side-map"></div></section>
        <aside class="coverage-side-column"><section class="card coverage-summary-card" aria-label="Coverage summary"><header class="coverage-summary-header"><div><h2>Coverage summary</h2><p>Planning priorities</p></div><button class="icon-button coverage-info" type="button" aria-label="About coverage estimates" aria-description="About this estimate">${iconSvg("info", 18)}</button></header>${hasStationsWithCoordinates ? `
          <div class="coverage-summary-body">
            <section class="coverage-summary-score" aria-label="Coverage percentage">
              <div class="coverage-summary-value-row"><strong class="score-value">${coveredPercentage}</strong><span class="coverage-score-state${coverage.available ? " is-available" : ""}">${coverage.available ? "Estimated" : "Unavailable"}</span></div>
              <div class="coverage-progress"><i style="width:${coverage.available ? Math.max(0, Math.min(100, Number(summary.coverage_percent) || 0)) : 0}%"></i></div>
              <small class="coverage-trend">${summary.evaluated_barangays == null ? esc(emptyMessage) : `${summary.covered_count} of ${summary.evaluated_barangays} barangays covered`}</small>
            </section>
            <section class="coverage-summary-planning" aria-labelledby="coverage-summary-planning-title">
              <div class="coverage-summary-section-heading"><div><h3 id="coverage-summary-planning-title">Needs attention</h3><p>Underserved barangays</p></div><span class="coverage-count">${summary.underserved_count == null ? "—" : summary.underserved_count}</span></div>
              <div class="coverage-summary-details" id="coverage-summary-details">${coverage.available ? renderUnderserved(underserved, areas, showAllUnderserved, selectedAreaId) : `<div class="coverage-empty-state"><p>${esc(emptyMessage)}</p></div>`}</div>
            </section>
          </div>` : `<div class="coverage-summary-empty" role="status"><span class="coverage-summary-empty-icon" aria-hidden="true">${iconSvg("pin", 24)}</span><strong>No stations with coordinates yet</strong><p>Add a station with coordinates to calculate coverage.</p></div>`}</section></aside></div>
      <section class="card coverage-stations-card"><header><div class="station-directory-title"><h2>Station directory</h2><p>Fire stations and their recorded locations</p></div><div class="station-directory-meta"><span>${stations.length} ${stations.length === 1 ? "record" : "records"}</span></div></header><div class="coverage-stations-scroll"><table class="${stations.length ? "has-stations" : "is-empty"}"><thead><tr><th scope="col" class="station-column-location">Station</th><th scope="col" class="station-column-barangay">Barangay</th><th scope="col" class="station-column-status">Status</th><th scope="col" class="station-column-coordinates">Coordinates</th>${canManage ? '<th scope="col" class="station-column-actions"><span class="sr-only">Actions</span></th>' : ""}</tr></thead><tbody>${renderStationRows(stations, canManage)}</tbody></table></div></section>
    </div>`;

    const mapHost = main.querySelector(".coverage-map-view");
    const created = await createMap(mapHost, { interactive: true, zoom: 12.1, controlPosition: "topright" });
    destroyMap = created.destroy;
    let mode = "risk";
    let rings = minuteBands.slice();
    let coverageRingsEnabled = activeStations.length > 0;
    const layerSet = await addMapLayers(created.map, {
      areas: areasWithCoverage,
      incidents,
      stations: activeStations,
      hotspots: [],
      visibility: { riskZones: true, incidents: true, hotspots: false, fireStations: activeStations.length > 0 },
      selectedAreaId,
      coverageRingMinutes: rings,
      coverageMinuteBands: minuteBands,
      coverageSpeedMPerMin: configuration.speed_m_per_min,
    });
    const selectArea = (id) => {
      selectedAreaId = id == null ? null : String(id);
      layerSet.setSelectedArea(selectedAreaId);
      const area = areas.find((item) => String(item.id) === selectedAreaId);
      if (Array.isArray(area?.center)) created.map.setView(area.center, 14);
      main.querySelectorAll("[data-area]").forEach((button) => (
        button.classList.toggle("active", button.dataset.area === selectedAreaId)
      ));
    };
    const modeControl = createMapModeControl({
      value: mode,
      label: "Map visualization",
      className: "coverage-mode risk-map-mode-control",
      onChange: (value) => { mode = value; layerSet.setMode(value); },
    });
    main.querySelector(".coverage-mode-slot").append(modeControl.element);
    const polygonBounds = created.L.geoJSON(areasWithCoverage.filter((area) => area.geometry).map((area) => area.geometry)).getBounds();
    const mapCenters = areas.filter((area) => Array.isArray(area.center)
      && area.center.length === 2
      && area.center.every((value) => Number.isFinite(Number(value))))
      .map((area) => area.center);
    created.setResetViewAction(() => {
      if (polygonBounds.isValid()) created.map.fitBounds(polygonBounds.pad(0.04), { padding: [24, 24], maxZoom: 12 });
      else if (mapCenters.length > 1) created.map.fitBounds(created.L.latLngBounds(mapCenters), { padding: [24, 24], maxZoom: 12 });
      else if (mapCenters.length === 1) created.map.setView(mapCenters[0], 12);
      else created.resetToInitialView();
    });
    if (polygonBounds.isValid()) created.map.fitBounds(polygonBounds.pad(0.04), { padding: [24, 24], maxZoom: 12 });
    else if (mapCenters.length > 1) created.map.fitBounds(created.L.latLngBounds(mapCenters), { padding: [24, 24], maxZoom: 12 });
    else if (mapCenters.length === 1) created.map.setView(mapCenters[0], 12);
    requestAnimationFrame(() => created.map.invalidateSize({ animate: false, pan: false }));

    const searchInput = main.querySelector(".coverage-search input");
    const suggestions = main.querySelector(".coverage-search-results");
    const locate = (barangay) => {
      const area = areas.find((item) => String(item.id) === String(barangay.id));
      if (!area) {
        showToast(main, "The selected barangay has no map location available.");
        return;
      }
      selectArea(area.id);
      searchInput.value = barangay.name;
      suggestions.hidden = true;
    };
    attachBarangaySearch({ input: searchInput, results: suggestions, barangays, onSelect: locate });
    main.querySelector(".coverage-search button").addEventListener("click", () => {
      const barangay = searchBarangays(barangays, searchInput.value, { limit: 1 })[0];
      if (barangay) locate(barangay);
      else showToast(main, "No matching barangay.");
    });
    main.querySelectorAll(".coverage-layer-toggle input").forEach((input) => input.addEventListener("change", () => {
      if (input.dataset.layer === "coverageRings") {
        coverageRingsEnabled = input.checked;
        layerSet.setCoverageRings(coverageRingsEnabled ? rings : []);
      } else {
        layerSet.setVisibility(input.dataset.layer, input.checked);
      }
    }));
    main.querySelectorAll(".coverage-rings-legend input").forEach((input) => input.addEventListener("change", () => {
      const value = Number(input.value);
      main.querySelectorAll(`.coverage-rings-legend input[value="${value}"]`).forEach((copy) => { copy.checked = input.checked; });
      rings = [...main.querySelectorAll(".coverage-rings-legend input:checked")].map((item) => Number(item.value));
      layerSet.setCoverageRings(coverageRingsEnabled ? rings : []);
    }));
    const summaryDetails = main.querySelector(".coverage-summary-details");
    summaryDetails?.addEventListener("click", (event) => {
      const showAllButton = event.target.closest(".coverage-show-all");
      if (showAllButton) {
        showAllUnderserved = !showAllUnderserved;
        summaryDetails.innerHTML = renderUnderserved(underserved, areas, showAllUnderserved, selectedAreaId);
        return;
      }
      const areaButton = event.target.closest("[data-area]");
      if (areaButton && summaryDetails.contains(areaButton)) selectArea(areaButton.dataset.area);
    });
    main.querySelectorAll("[data-station-index]").forEach((row) => {
      const focusStation = () => {
        const station = stations[Number(row.dataset.stationIndex)];
        const lat = Number(station?.lat);
        const lng = Number(station?.lng);
        if (Number.isFinite(lat) && Number.isFinite(lng)) created.map.setView([lat, lng], 14);
      };
      row.addEventListener("click", (event) => {
        if (!event.target.closest("button")) focusStation();
      });
      row.addEventListener("keydown", (event) => {
        if (event.target === row && (event.key === "Enter" || event.key === " ")) {
          event.preventDefault();
          focusStation();
        }
      });
    });
    const refresh = async () => {
      destroyMap?.();
      await mount(main, user);
    };
    const showEditor = (station = null) => openStationEditor({ main, user, station, barangays, refresh });
    main.querySelector(".add-station-header")?.addEventListener("click", () => showEditor());
    main.querySelector(".add-station-empty")?.addEventListener("click", () => showEditor());
    main.querySelectorAll(".coverage-station-action-menu-trigger").forEach((trigger) => {
      const row = trigger.closest("[data-station-index]");
      const sourceActions = row?.querySelector(".station-row-actions");
      const station = stations[Number(row?.dataset.stationIndex)];
      if (!row || !sourceActions || !station) return;
      trigger.addEventListener("click", (event) => {
        event.stopPropagation();
        if (stationActionMenu?.trigger === trigger) closeStationActionMenu();
        else openStationActionMenu(trigger, sourceActions, station);
      });
      trigger.addEventListener("keydown", (event) => {
        if (event.key === "ArrowDown" || event.key === "ArrowUp") {
          event.preventDefault();
          event.stopPropagation();
          openStationActionMenu(trigger, sourceActions, station, event.key === "ArrowUp");
        } else if (event.key === "Enter" || event.key === " ") {
          event.stopPropagation();
        }
      });
    });
    main.querySelectorAll("[data-station-edit]").forEach((button) => button.addEventListener("click", () => {
      const station = stations[Number(button.dataset.stationEdit)];
      if (station) showEditor(station);
    }));
    main.querySelectorAll("[data-station-deactivate]").forEach((button) => button.addEventListener("click", () => {
      const station = stations[Number(button.dataset.stationDeactivate)];
      if (station) openStationDeactivation({ main, user, station, refresh });
    }));
  } catch (error) {
    destroyMap?.();
    console.error("Station coverage data could not be loaded.", error);
    const permissionDenied = error.status === 403;
    main.innerHTML = `<div class="phase4-page coverage-page"><div class="query-error coverage-load-error" role="alert"><div><b>${permissionDenied ? "You do not have permission to view station coverage." : "Station coverage data could not be loaded."}</b><p>${esc(error.message || "Check your connection, then try again.")}</p></div>${permissionDenied ? "" : '<button class="button button-primary coverage-retry" type="button">Retry</button>'}</div></div>`;
    main.querySelector(".coverage-retry")?.addEventListener("click", retry);
  }
}
