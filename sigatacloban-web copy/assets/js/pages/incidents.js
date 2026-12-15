import { listIncidents, createIncident, updateIncident, deleteIncident } from "../api/incidentsPartA.js?v=2026-12-15-10-40";
import { fetchBarangays } from "../api/barangays.js?v=2026-12-15-10-40";
import { fetchRiskAreas } from "../api/risk.js?v=2026-12-15-10-40";
import { nominatimSearch } from "../api/nominatim.js?v=2026-12-15-10-40";
import { createMap } from "../maps/map-view.js?v=2026-12-15-10-40";
import { addMapLayers } from "../maps/layers.js?v=2026-12-15-10-40";
import { openModal, openOverlay } from "../ui/overlays.js?v=2026-12-15-10-40";
import { downloadCsv } from "../utils/csv.js?v=2026-12-15-10-40";
import { escapeHtml } from "../utils/dom.js?v=2026-12-15-10-40";
import { iconSvg } from "../ui/icons.js?v=2026-12-15-10-40";
import { rolePermissions } from "../core/permissions.js?v=2026-12-15-10-40";
import { downloadImportErrors, listImportBatches, uploadIncidentCsv } from "../api/imports.js?v=2026-12-15-10-40";
import { formatFileSize, validateCsvFile } from "../utils/import-csv.js?v=2026-12-15-10-40";
import { addDaysInManila, formatDateInManila, formatTimeInManila, formatDisplayDate } from "../utils/date.js?v=2026-12-15-10-40";

const styles = ["phase4-pages.css", "incidents.css", "map-legend.css"];
const fireClasses = ["Residential", "Commercial", "Electrical", "Grass fire", "Industrial", "Vehicle"];
const severities = ["Low", "Moderate", "High", "Very High"];
const alarmStatuses = ["1st Alarm", "2nd Alarm", "Fire out upon arrival", "Late reported", "Task Force Alpha", "Unresponded"];
const emptyFilters = { search: "", barangay: "", from: "", to: "", fireClass: "", severity: "", alarmStatus: "", minInjured: "", minFatalities: "", minDamagePhp: "" };
const escape = escapeHtml;
const displayUnknown = (value) => value == null || value === "" ? "—" : escape(value);
const formatMoney = (value) => {
  if (value == null || value === "" || !Number.isFinite(Number(value))) return "—";
  return escape(new Intl.NumberFormat("en-PH", { style: "currency", currency: "PHP", minimumFractionDigits: 2, maximumFractionDigits: 2 }).format(Number(value)));
};
const formatIncidentCount = (value) => {
  const count = Number(value);
  return `${new Intl.NumberFormat("en-PH", { maximumFractionDigits: 0 }).format(count)} ${count === 1 ? "Incident" : "Incidents"}`;
};
const formatIncidentDateTime = (date, time) => {
  const dateParts = /^(\d{4})-(\d{2})-(\d{2})/.exec(String(date ?? ""));
  const displayDate = dateParts ? `${dateParts[3]}/${dateParts[2]}/${dateParts[1]}` : String(date || "");
  const timeParts = /^(\d{1,2}):(\d{2})/.exec(String(time ?? ""));
  const displayTime = timeParts ? `${timeParts[1].padStart(2, "0")}:${timeParts[2]}` : String(time || "");
  if (displayDate && displayTime) return `${displayDate} · ${displayTime}`;
  return displayDate || displayTime || "Not recorded";
};
const formatIncidentTableDateTime = (date, time) => {
  const datePart = /^(\d{4}-\d{2}-\d{2})/.exec(String(date ?? ""))?.[1];
  if (!datePart) return '<span class="incident-date-value incident-not-recorded">—</span>';
  const timeParts = /^(\d{1,2}):(\d{2})/.exec(String(time ?? ""));
  const hours = timeParts ? Number(timeParts[1]) : 0;
  const minutes = timeParts ? Number(timeParts[2]) : 0;
  const validTime = timeParts && hours <= 23 && minutes <= 59;
  const timestamp = new Date(`${datePart}T${String(validTime ? hours : 0).padStart(2, "0")}:${String(validTime ? minutes : 0).padStart(2, "0")}:00+08:00`);
  const display = formatDisplayDate(timestamp, Boolean(validTime));
  return display
    ? `<time class="incident-date-value" datetime="${escape(timestamp.toISOString())}">${escape(display)}</time>`
    : '<span class="incident-date-value incident-not-recorded">—</span>';
};
const normalizedChoice = (value) => {
  const normalized = String(value ?? "").trim().toLowerCase().replace(/[\s_-]+/g, "");
  return normalized === "medium" ? "moderate" : normalized;
};
const pointInRing = (latitude, longitude, ring) => {
  if (!Array.isArray(ring) || ring.length < 3) return null;
  let inside = false;
  for (let index = 0, previous = ring.length - 1; index < ring.length; previous = index, index += 1) {
    const [firstLongitude, firstLatitude] = ring[index] ?? [];
    const [secondLongitude, secondLatitude] = ring[previous] ?? [];
    if (![firstLongitude, firstLatitude, secondLongitude, secondLatitude].every(Number.isFinite)) return null;
    const crosses = (firstLatitude > latitude) !== (secondLatitude > latitude)
      && longitude < ((secondLongitude - firstLongitude) * (latitude - firstLatitude))
        / (secondLatitude - firstLatitude) + firstLongitude;
    if (crosses) inside = !inside;
  }
  return inside;
};
const geometryContainsPoint = (geometry, latitude, longitude) => {
  const shape = geometry?.type === "Feature" ? geometry.geometry : geometry;
  const polygons = shape?.type === "Polygon" ? [shape.coordinates]
    : shape?.type === "MultiPolygon" ? shape.coordinates : null;
  if (!Array.isArray(polygons)) return null;
  for (const rings of polygons) {
    if (!Array.isArray(rings) || !rings.length) continue;
    const insideOuter = pointInRing(latitude, longitude, rings[0]);
    if (insideOuter === null) return null;
    if (!insideOuter) continue;
    let insideHole = false;
    for (const ring of rings.slice(1)) {
      const inHole = pointInRing(latitude, longitude, ring);
      if (inHole === null) return null;
      if (inHole) { insideHole = true; break; }
    }
    if (!insideHole) return true;
  }
  return false;
};

function ensureStyles() {
  for (const file of styles) {
    const id = `phase4-${file}`;
    if (document.getElementById(id)) continue;
    const link = document.createElement("link");
    link.id = id; link.rel = "stylesheet"; link.href = `assets/css/${file}?v=${file === "incidents.css" ? "2026-12-15-00-29" : file === "map-legend.css" ? "2026-12-15-00-31" : "2026-12-12-11-07"}`; document.head.append(link);
  }
}

function formatImportDate(value) {
  if (!value) return "Date unavailable";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "Date unavailable";
  return new Intl.DateTimeFormat("en-PH", {
    dateStyle: "medium",
    timeStyle: "short",
  }).format(date);
}

function downloadImportErrorFile(batchId) {
  void downloadImportErrors(batchId).catch((error) => {
    document.dispatchEvent(new CustomEvent("app:toast", {
      bubbles: true,
      detail: { message: error.message || "Rejected rows could not be downloaded.", type: "error" },
    }));
  });
}

function openImportHistory(main) {
  const content = document.createElement("div");
  content.className = "import-history-content";
  content.innerHTML = '<div class="import-history-loading" role="status"><span class="skeleton"></span><span class="skeleton"></span><span class="skeleton"></span></div>';
  const footer = document.createElement("footer");
  footer.className = "dialog-actions modal-fixed-footer";
  footer.innerHTML = '<button type="button" class="button button-secondary overlay-cancel">Done</button>';

  const close = openModal({
    title: "Import history",
    subtitle: "Previous incident CSV imports.",
    content,
    footer,
  });
  document.querySelector(".modal-panel:last-child")?.classList.add("incident-import-modal");

  const load = async () => {
    content.innerHTML = '<div class="import-history-loading" role="status"><span class="skeleton"></span><span class="skeleton"></span><span class="skeleton"></span></div>';
    try {
      const payload = await listImportBatches();
      const batches = payload.items;
      if (!batches.length) {
        content.innerHTML = '<div class="import-empty-state"><b>No imports yet</b><small>Uploaded CSV batches will appear here.</small></div>';
        return;
      }
      content.innerHTML = `<div class="import-history-list">${batches.map((batch) => `
        <article class="import-history-row" data-batch="${escape(batch.id)}">
          <div class="import-history-main">
            <b>${escape(batch.source_filename)}</b>
            <small>${escape(formatImportDate(batch.started_at))} · ${escape(batch.imported_by || "User unavailable")}</small>
          </div>
          <div class="import-history-counts">
            <span><small>Accepted</small><b>${Number(batch.inserted) || 0}</b></span>
            <span><small>Rejected</small><b>${Number(batch.rejected) || 0}</b></span>
          </div>
          <div class="import-history-actions">
            <button type="button" class="button button-secondary button-sm" data-import-detail="${escape(batch.id)}">Details</button>
            ${Number(batch.rejected) > 0 ? `<button type="button" class="button button-secondary button-sm" data-import-errors="${escape(batch.id)}">${iconSvg("download", 12)}Rejected CSV</button>` : ""}
          </div>
        </article>`).join("")}</div>`;
      content.querySelectorAll("[data-import-errors]").forEach((button) => {
        button.addEventListener("click", () => downloadImportErrorFile(button.dataset.importErrors));
      });
      content.querySelectorAll("[data-import-detail]").forEach((button) => {
        button.addEventListener("click", () => {
          const batch = batches.find((item) => String(item.id) === button.dataset.importDetail);
          if (!batch) return;
          const detail = document.createElement("div");
          detail.className = "import-batch-detail";
          detail.innerHTML = `
            <dl>
              <dt>File</dt><dd>${escape(batch.source_filename)}</dd>
              <dt>Date</dt><dd>${escape(formatImportDate(batch.started_at))}</dd>
              <dt>User</dt><dd>${escape(batch.imported_by || "User unavailable")}</dd>
              <dt>Status</dt><dd>${escape(batch.status)}</dd>
              <dt>Total rows</dt><dd>${Number(batch.total) || 0}</dd>
              <dt>Accepted</dt><dd>${Number(batch.inserted) || 0}</dd>
              <dt>Rejected</dt><dd>${Number(batch.rejected) || 0}</dd>
              <dt>Duplicates</dt><dd>${Number(batch.duplicates) || 0}</dd>
            </dl>`;
          const detailFooter = document.createElement("footer");
          detailFooter.className = "dialog-actions modal-fixed-footer";
          detailFooter.innerHTML = `${Number(batch.rejected) > 0 ? '<button type="button" class="button button-secondary" data-detail-errors>Download rejected CSV</button>' : ""}<button type="button" class="button button-secondary overlay-cancel">Done</button>`;
          openModal({ title: `Import #${batch.id}`, subtitle: "Batch summary", content: detail, footer: detailFooter });
          const detailModal = document.querySelector(".modal-panel:last-child");
          detailModal?.classList.add("incident-import-modal");
          detailFooter.querySelector("[data-detail-errors]")?.addEventListener("click", () => downloadImportErrorFile(batch.id));
        });
      });
    } catch (error) {
      content.innerHTML = `<div class="import-history-error" role="alert"><span class="import-history-error-icon">${iconSvg("alert", 18)}</span><b>Import history could not be loaded.</b><small>${escape(error.message || "Check the connection and try again.")}</small><button type="button" class="button button-secondary import-history-retry">Retry</button></div>`;
      content.querySelector(".import-history-retry").addEventListener("click", load);
    }
  };
  void load();
  return close;
}

function openIncidentImport(main, onSuccess) {
  const content = document.createElement("div");
  content.className = "incident-import-content";
  content.innerHTML = `
    <div class="incident-import-dropzone" role="group" tabindex="0" aria-label="Choose a CSV file or drop it here">
      <input class="sr-only" type="file" accept=".csv,text/csv" aria-label="Choose a CSV incident file">
      <span class="incident-import-drop-icon">${iconSvg("file", 22)}</span>
      <b>Choose a CSV file or drop it here</b>
      <small class="incident-import-limit">CSV only</small>
      <small class="incident-import-size-limit">Maximum size shown after loading</small>
    </div>
    <div class="incident-import-file" hidden>
      <span class="incident-import-file-icon">${iconSvg("file", 16)}</span>
      <div><b class="incident-import-file-name"></b><small class="incident-import-file-size"></small></div>
      <button type="button" class="button button-secondary button-sm incident-import-remove">Remove</button>
    </div>
    <div class="incident-import-error" role="alert" hidden></div>
    <div class="incident-import-progress" role="status" hidden><span class="skeleton"></span><small>Uploading CSV…</small></div>`;
  const footer = document.createElement("footer");
  footer.className = "dialog-actions modal-fixed-footer incident-import-actions";
  footer.innerHTML = '<button type="button" class="button button-secondary overlay-cancel">Cancel</button><button type="button" class="button button-primary incident-import-upload" disabled>Upload</button>';

  let selectedFile = null;
  let maxUploadBytes = null;
  let uploading = false;

  const close = openModal({
    title: "Import incident CSV",
    subtitle: "Add incident records from a CSV file.",
    content,
    footer,
    canClose: () => !uploading,
  });
  document.querySelector(".modal-panel:last-child")?.classList.add("incident-import-modal");

  const fileInput = content.querySelector('input[type="file"]');
  const dropzone = content.querySelector(".incident-import-dropzone");
  const fileRow = content.querySelector(".incident-import-file");
  const error = content.querySelector(".incident-import-error");
  const uploadButton = footer.querySelector(".incident-import-upload");
  const progress = content.querySelector(".incident-import-progress");

  const setError = (message) => {
    error.textContent = message;
    error.hidden = !message;
  };
  const refreshUploadLimit = async () => {
    try {
      const payload = await listImportBatches();
      maxUploadBytes = payload.maxUploadBytes;
      if (!Number.isFinite(maxUploadBytes) || maxUploadBytes <= 0) throw new Error("The upload limit is unavailable.");
      content.querySelector(".incident-import-size-limit").textContent =
        `Up to ${(maxUploadBytes / (1024 * 1024)).toFixed(0)} MB`;
      if (selectedFile) validateSelected(selectedFile);
    } catch (loadError) {
      setError(loadError.message || "The server upload limit could not be loaded.");
    }
  };
  const validateSelected = (file) => {
    selectedFile = file;
    setError("");
    const result = validateCsvFile(file, maxUploadBytes);
    if (!result.valid) {
      selectedFile = null;
      fileRow.hidden = true;
      uploadButton.disabled = true;
      setError(result.message);
      return;
    }
    content.querySelector(".incident-import-file-name").textContent = file.name;
    content.querySelector(".incident-import-file-size").textContent = formatFileSize(file.size);
    fileRow.hidden = false;
    uploadButton.disabled = false;
  };
  const chooseFile = (file) => validateSelected(file);

  fileInput.addEventListener("change", () => chooseFile(fileInput.files?.[0]));
  dropzone.addEventListener("click", (event) => {
    if (!event.target.closest(".incident-import-remove")) fileInput.click();
  });
  dropzone.addEventListener("keydown", (event) => {
    if (event.key === "Enter" || event.key === " ") {
      event.preventDefault();
      fileInput.click();
    }
  });
  dropzone.addEventListener("dragover", (event) => {
    event.preventDefault();
    dropzone.classList.add("is-dragging");
  });
  dropzone.addEventListener("dragleave", () => dropzone.classList.remove("is-dragging"));
  dropzone.addEventListener("drop", (event) => {
    event.preventDefault();
    dropzone.classList.remove("is-dragging");
    chooseFile(event.dataTransfer.files?.[0]);
  });
  content.querySelector(".incident-import-remove").addEventListener("click", () => {
    selectedFile = null;
    fileInput.value = "";
    fileRow.hidden = true;
    uploadButton.disabled = true;
    setError("");
  });

  uploadButton.addEventListener("click", async () => {
    if (!selectedFile || uploading) return;
    uploading = true;
    uploadButton.disabled = true;
    uploadButton.textContent = "Uploading…";
    progress.hidden = false;
    setError("");
    try {
      const result = await uploadIncidentCsv(selectedFile);
      progress.hidden = true;
      await onSuccess();
      content.innerHTML = `
        <div class="incident-import-result" role="status">
          <span class="incident-import-result-icon">${iconSvg("check", 20)}</span>
          <b>CSV import complete</b>
          <div class="incident-import-summary">
            <span><small>Total</small><strong>${Number(result.total) || 0}</strong></span>
            <span><small>Accepted</small><strong>${Number(result.inserted) || 0}</strong></span>
            <span><small>Rejected</small><strong>${Number(result.rejected) || 0}</strong></span>
            <span><small>Duplicates</small><strong>${Number(result.duplicates) || 0}</strong></span>
          </div>
          ${result.rejected > 0
            ? `<button type="button" class="button button-secondary incident-import-errors">${iconSvg("download", 14)}Download rejected rows</button>`
            : '<p class="incident-import-success-note">No rejected rows.</p>'}
          ${Array.isArray(result.first_100_errors) && result.first_100_errors.length
            ? `<div class="incident-import-rejections"><b>Rejected row examples</b>${result.first_100_errors.slice(0, 5).map((item) => `<small>Row ${escape(item.row)}: ${escape(item.message)}</small>`).join("")}</div>`
            : ""}
        </div>`;
      if (result.rejected > 0) {
        content.querySelector(".incident-import-errors").addEventListener("click", () => downloadImportErrorFile(result.batch_id));
      }
      footer.innerHTML = '<button type="button" class="button button-secondary overlay-cancel">Done</button>';
      main.dispatchEvent(new CustomEvent("app:toast", {
        bubbles: true,
        detail: {
          message: `Import complete: ${Number(result.inserted) || 0} accepted, ${Number(result.rejected) || 0} rejected.`,
          type: "success",
        },
      }));
    } catch (uploadError) {
      progress.hidden = true;
      setError(uploadError.message || "The CSV import could not be completed.");
      uploadButton.textContent = "Upload";
    } finally {
      uploading = false;
      if (!selectedFile || progress.hidden === false) return;
      if (uploadButton.isConnected) uploadButton.disabled = false;
    }
  });
  void refreshUploadLimit();
  return close;
}

function currentFilters() {
  const params = new URLSearchParams(location.search);
  return {
    search: params.get("q") || "", barangay: params.get("barangay") || "",
    from: params.get("from") || "", to: params.get("to") || "",
    fireClass: params.get("class") || "", severity: params.get("severity") || "",
    alarmStatus: params.get("alarm_status") || "", minInjured: params.get("min_injured") || "",
    minFatalities: params.get("min_fatalities") || "", minDamagePhp: params.get("min_damage_php") || "",
  };
}

function setFilters(patch, replace = true) {
  const next = new URLSearchParams(location.search);
  const filters = { ...currentFilters(), ...patch };
  const keys = {
    search: "q", barangay: "barangay", from: "from", to: "to", fireClass: "class", severity: "severity",
    alarmStatus: "alarm_status", minInjured: "min_injured", minFatalities: "min_fatalities", minDamagePhp: "min_damage_php",
  };
  for (const [key, query] of Object.entries(keys)) filters[key] ? next.set(query, filters[key]) : next.delete(query);
  next.delete("page");
  history[replace ? "replaceState" : "pushState"](null, "", `${location.pathname}${next.size ? `?${next}` : ""}`);
}

function field(label, input) {
  const wrapper = document.createElement("label");
  wrapper.textContent = label;
  wrapper.append(input);
  return wrapper;
}

function makeSelect(values, selected = "", placeholder = "Choose…") {
  const select = document.createElement("select");
  const hasSelection = selected != null && selected !== "";
  const normalizedSelected = normalizedChoice(selected);
  if (!hasSelection) {
    const blank = document.createElement("option");
    blank.value = ""; blank.textContent = placeholder; select.append(blank);
  }
  for (const value of values) {
    const option = document.createElement("option");
    option.value = value;
    option.textContent = value;
    option.selected = normalizedChoice(value) === normalizedSelected;
    select.append(option);
  }
  if (hasSelection && !values.some((value) => normalizedChoice(value) === normalizedSelected)) {
    const legacy = document.createElement("option");
    legacy.value = String(selected);
    legacy.textContent = String(selected);
    legacy.selected = true;
    select.append(legacy);
  }
  return select;
}

export async function mount(main, user) {
  ensureStyles();
  const canManage = user?.role === "admin" || user?.role === "operations";
  const canImport = rolePermissions[user?.role]?.capabilities?.importIncidents === true;
  main.innerHTML = `<div class="phase4-page phase4-loading"><div class="skeleton phase4-title-skeleton"></div><div class="skeleton incident-filter-skeleton"></div><div class="incident-loading-grid"><div class="skeleton"></div><div class="skeleton"></div></div></div>`;
  const loadData = async () => {
    try {
      const [barangays, riskAreas] = await Promise.all([
        fetchBarangays(),
        fetchRiskAreas().catch((error) => {
          console.error("Barangay boundaries could not be loaded for incident location warnings.", error);
          return [];
        }),
      ]);
      let page = Math.max(1, Number(new URLSearchParams(location.search).get("page")) || 1);
      const requestedPageSize = Number(new URLSearchParams(location.search).get("page_size"));
      let pageSize = [10, 25, 50].includes(requestedPageSize) ? requestedPageSize : 10;
      let sort = { key: new URLSearchParams(location.search).get("sort") || "date", direction: new URLSearchParams(location.search).get("dir") === "asc" ? "asc" : "desc" };
      let allRows = [];
      let totalRows = 0;
      let map;
      let incidentLayerSet;
      let mapRenderRevision = 0;
      let refreshRevision = 0;
      let selected = null;
      let detailsClose;
      const showLoading = () => {
        main.querySelector(".incident-table-content")?.setAttribute("aria-busy", "true");
        main.querySelector(".incident-table-content").innerHTML = `<div class="incident-loading-state" role="status" aria-label="Loading incidents"><span class="skeleton"></span><span class="skeleton"></span><span class="skeleton"></span><span class="skeleton"></span></div>`;
      };
      const renderIncidentMarkers = async () => {
        if (!map) return;
        const revision = ++mapRenderRevision;
        const nextLayerSet = await addMapLayers(map, {
          incidents: allRows,
          visibility: { riskZones: false, incidents: true, hotspots: false, fireStations: false },
          onSelectIncident: (id) => {
            const row = allRows.find((item) => String(item.id) === String(id));
            if (row) openDetails(row);
          },
        });
        if (revision !== mapRenderRevision) {
          nextLayerSet.destroy();
          return;
        }
        incidentLayerSet?.destroy();
        incidentLayerSet = nextLayerSet;
        if (selected) focusIncidentOnMap(selected);
      };
      const refresh = async (focusId = null) => {
        const revision = ++refreshRevision;
        showLoading();
        const result = await listIncidents(currentFilters(), 1, Number.MAX_SAFE_INTEGER, sort);
        if (revision !== refreshRevision) return result;
        allRows = result.rows;
        totalRows = result.total;
        if (selected && !allRows.some((row) => row.id === selected.id)) selected = null;
        if (map) void renderIncidentMarkers();
        page = Math.min(page, Math.max(1, Math.ceil(totalRows / pageSize)));
        paintRows(result.total);
        if (focusId != null) {
          const rowIndex = allRows.findIndex((row) => row.id === focusId);
          if (rowIndex >= 0) {
            page = Math.floor(rowIndex / pageSize) + 1;
            paintRows(result.total);
            const target = [...main.querySelectorAll("[data-row]")].find((row) => row.dataset.row === focusId);
            target?.scrollIntoView({ block: "center", behavior: "smooth" });
          }
        }
        return result;
      };
      const refreshSafely = () => {
        void refresh().catch((error) => {
          console.error("Unable to refresh the incident archive.", error);
          const content = main.querySelector(".incident-table-content");
          if (!content) return;
          content.removeAttribute("aria-busy");
          content.innerHTML = `<div class="incident-refresh-error" role="alert"><b>Incident data could not be refreshed.</b><small>${escape(error.message || "Check the connection and try again.")}</small><button type="button" class="button button-secondary button-sm incident-retry">Retry</button></div>`;
          content.querySelector(".incident-retry").addEventListener("click", refreshSafely);
        });
      };
      const renderPage = () => {
        main.innerHTML = `<div class="phase3-page phase4-page incidents-page"><header class="phase3-heading phase4-heading"><div><span class="eyebrow">OPERATIONS ARCHIVE</span><h1>Historical incidents</h1><p>Investigate fire patterns across time and place.</p></div><div class="incident-header-actions">${canImport ? '<button type="button" class="button button-secondary import-history-action">Import history</button><button type="button" class="button button-primary import-incidents-action">Import CSV</button>' : ""}${canManage ? '<button type="button" class="button button-primary add-incident">＋ Add incident</button>' : ""}</div></header>
          <section class="card surface-card incident-filter-card" aria-label="Filters">
            <div class="incident-filter-body incident-filter-grid">
              <label class="incident-search ui-form-label"><span>Search</span><span class="incident-search-control ui-form-control">${iconSvg("search",14)}<input data-filter="search" placeholder="ID, barangay, location..." aria-label="Search incidents"></span></label>
              <label class="ui-form-label"><span>Barangay</span><select class="ui-form-control" data-filter="barangay"><option value="">All barangays</option></select></label>
              <label class="ui-form-label"><span>Date range</span><select class="date-preset ui-form-control" aria-label="Date range"><option value="custom">Custom</option><option value="7d">Last 7 days</option><option value="30d">Last 30 days</option><option value="2024">Jan-Sep 2024</option></select></label>
              <label class="ui-form-label"><span>Severity</span><select class="ui-form-control" data-filter="severity"><option value="">All severity</option>${severities.map((item) => `<option>${item}</option>`).join("")}</select></label>
              <div class="incident-date-inputs"><label class="custom-date ui-form-label"><span>From (dd/mm/yyyy)</span><input class="ui-form-control" aria-label="From date, day/month/year" lang="en-GB" type="date" data-filter="from"></label><label class="custom-date ui-form-label"><span>To (dd/mm/yyyy)</span><input class="ui-form-control" aria-label="To date, day/month/year" lang="en-GB" type="date" data-filter="to"></label></div>
              <div class="incident-filter-actions"><button type="button" class="button button-secondary button-sm more-filters-toggle" aria-expanded="false">More filters <span class="more-filters-count" hidden></span></button><button type="button" class="button button-secondary button-sm reset-filters clear-filters" disabled>Clear filters</button></div>
            <div class="incident-more-filters" hidden>
              <label class="ui-form-label"><span>Fire class</span><select class="ui-form-control" data-filter="fireClass"><option value="">All fire classes</option>${fireClasses.map((item) => `<option>${escape(item)}</option>`).join("")}</select></label>
              <label class="ui-form-label"><span>Alarm status</span><select class="ui-form-control" data-filter="alarmStatus"><option value="">All alarm statuses</option>${alarmStatuses.map((item) => `<option>${escape(item)}</option>`).join("")}</select></label>
              <label class="ui-form-label"><span>Minimum injured</span><input class="ui-form-control" type="number" min="0" step="1" data-filter="minInjured" placeholder="Any"></label>
              <label class="ui-form-label"><span>Minimum fatalities</span><input class="ui-form-control" type="number" min="0" step="1" data-filter="minFatalities" placeholder="Any"></label>
              <label class="ui-form-label"><span>Minimum damage (PHP)</span><input class="ui-form-control" type="number" min="0" step="0.01" data-filter="minDamagePhp" placeholder="Any"></label>
            </div>
            <div class="incident-filter-chip-row"><div class="incident-filter-chips" aria-live="polite"></div></div>
          </div></section>
          <section class="card surface-card incident-map-card"><header class="incident-map-header"><h2>Incident map</h2><div><button type="button" class="button button-secondary button-sm fit-results">Fit to results</button><button type="button" class="button button-secondary button-sm incident-map-toggle" aria-expanded="true">Hide map</button></div></header>
            <div class="incident-map-content"><div class="map-risk-legend map-risk-legend-overlay" aria-label="Incident map legend"><div><span class="legend-chip risk-low"><i aria-hidden="true"></i><b>Low</b></span><span class="legend-chip risk-moderate"><i aria-hidden="true"></i><b>Moderate</b></span><span class="legend-chip risk-high"><i aria-hidden="true"></i><b>High</b></span><span class="legend-chip risk-veryhigh"><i aria-hidden="true"></i><b>Very high</b></span><span class="legend-chip risk-unknown"><i aria-hidden="true"></i><b>No data</b></span></div></div><div class="incident-side-map"></div></div>
          </section>
          <section class="card surface-card incidents-table-card"><header><div><b class="incident-count">0 Incidents</b></div><div class="incident-header-actions"><button type="button" class="button button-secondary button-sm export-incidents">${iconSvg("download",12)}Export filtered (0)</button></div></header><div class="incident-table-content" aria-live="polite"><div class="incident-loading-state" role="status" aria-label="Loading incidents"><span class="skeleton"></span><span class="skeleton"></span><span class="skeleton"></span><span class="skeleton"></span></div></div></section></div>`;
        const barangayFilter = main.querySelector('[data-filter="barangay"]');
        const allBarangays = document.createElement("option");
        allBarangays.value = "";
        allBarangays.textContent = "All barangays";
        barangayFilter.replaceChildren(allBarangays, ...barangays.map(({ name }) => {
          const option = document.createElement("option");
          option.value = name;
          option.textContent = name;
          return option;
        }));
        const filters = currentFilters();
        for (const [key, value] of Object.entries(filters)) {
          const control = main.querySelector(`[data-filter="${key}"]`);
          if (control) control.value = value;
        }
        const datePreset = main.querySelector(".date-preset");
        const updateDateConstraints = () => {
          const from = main.querySelector('[data-filter="from"]');
          const to = main.querySelector('[data-filter="to"]');
          from.max = to.value;
          to.min = from.value;
        };
        const updateMoreFiltersCount = () => {
          const count = ["fireClass", "alarmStatus", "minInjured", "minFatalities", "minDamagePhp"]
            .filter((key) => Boolean(currentFilters()[key])).length;
          const badge = main.querySelector(".more-filters-count");
          badge.textContent = String(count);
          badge.hidden = count === 0;
        };
        const updateFilterChips = () => {
          const labels = {
            search: "Search", barangay: "Barangay", from: "From", to: "To", fireClass: "Fire class",
            severity: "Severity", alarmStatus: "Alarm", minInjured: "Min. injured",
            minFatalities: "Min. fatalities", minDamagePhp: "Min. damage",
          };
          const chips = main.querySelector(".incident-filter-chips");
          chips.innerHTML = Object.entries(currentFilters()).filter(([, value]) => Boolean(value))
            .map(([key, value]) => `<button type="button" class="incident-filter-chip" data-filter-clear="${key}">${escape(labels[key])}: ${escape(value)} <span aria-hidden="true">×</span></button>`).join("");
          main.querySelector(".clear-filters").disabled = chips.childElementCount === 0;
          updateMoreFiltersCount();
        };
        updateDateConstraints();
        updateFilterChips();
        const filterInput = main.querySelector('[data-filter="search"]');
        filterInput.addEventListener("input", () => { setFilters({ search: filterInput.value }); page = 1; updateFilterChips(); refreshSafely(); });
        main.querySelectorAll('[data-filter]:not([data-filter="search"])').forEach((input) => input.addEventListener("change", () => {
          let value = input.value;
          const patch = { [input.dataset.filter]: value };
          if (input.dataset.filter === "from" || input.dataset.filter === "to") {
            const from = main.querySelector('[data-filter="from"]');
            const to = main.querySelector('[data-filter="to"]');
            if (from.value && to.value && from.value > to.value) {
              if (input.dataset.filter === "from") { to.value = from.value; patch.to = to.value; }
              else { from.value = to.value; patch.from = from.value; }
            }
            updateDateConstraints();
          }
          setFilters(patch);
          page = 1;
          updateFilterChips();
          refreshSafely();
        }));
        datePreset.addEventListener("change", (event) => {
          if (event.target.value === "custom") return;
          const endDate = event.target.value === "2024" ? "2024-09-30" : formatDateInManila();
          const startDate = event.target.value === "2024" ? "2024-01-01" : addDaysInManila(new Date(), event.target.value === "7d" ? -7 : -30);
          main.querySelector('[data-filter="from"]').value = startDate;
          main.querySelector('[data-filter="to"]').value = endDate;
          updateDateConstraints();
          setFilters({ from: startDate, to: endDate });
          page = 1;
          updateFilterChips();
          refreshSafely();
        });
        const reset = (refreshList = true) => {
          setFilters(emptyFilters);
          page = 1;
          datePreset.value = "custom";
          for (const input of main.querySelectorAll("[data-filter]")) input.value = "";
          updateDateConstraints();
          updateFilterChips();
          if (refreshList) refreshSafely();
        };
        main.querySelector(".reset-filters").addEventListener("click", () => reset());
        main.querySelector(".incident-filter-chips").addEventListener("click", (event) => {
          const button = event.target.closest("[data-filter-clear]");
          if (!button) return;
          const key = button.dataset.filterClear;
          const control = main.querySelector(`[data-filter="${key}"]`);
          if (control) control.value = "";
          if (key === "from" || key === "to") datePreset.value = "custom";
          page = 1;
          setFilters({ [key]: "" });
          updateDateConstraints();
          updateFilterChips();
          refreshSafely();
        });
        main.querySelector(".more-filters-toggle").addEventListener("click", (event) => {
          const button = event.currentTarget;
          const panel = main.querySelector(".incident-more-filters");
          panel.hidden = !panel.hidden;
          button.setAttribute("aria-expanded", String(!panel.hidden));
        });
        main.querySelector(".export-incidents").addEventListener("click", () => downloadCsv("sigatacloban-incidents.csv",
          ["Incident ID", "Fire class", "Barangay", "Location details", "Date", "Time", "Severity", "Alarm status", "Injured", "Fatalities", "Damage (PHP)", "Response minutes", "Cause"],
          allRows.map((row) => [row.id,row.fireClass,row.barangay,row.locationText,row.date,row.time,row.severityLabel,row.alarm_status,row.injured,row.fatalities,row.damage_php,row.responseMinutes,row.cause])));
        main.querySelector(".incident-map-toggle").addEventListener("click", (event) => {
          const button = event.currentTarget;
          const content = main.querySelector(".incident-map-content");
          content.hidden = !content.hidden;
          button.textContent = content.hidden ? "Show map" : "Hide map";
          button.setAttribute("aria-expanded", String(!content.hidden));
          if (map) requestAnimationFrame(() => requestAnimationFrame(() => map.invalidateSize({ animate: false, pan: false })));
        });
        main.querySelector(".fit-results").addEventListener("click", () => {
          if (!map) return;
          const points = allRows.filter((row) => row.lat != null && row.lng != null
            && Number.isFinite(Number(row.lat)) && Number.isFinite(Number(row.lng)))
            .map((row) => [Number(row.lat), Number(row.lng)]);
          if (points.length) map.fitBounds(points, { padding: [28, 28], maxZoom: 14 });
        });
        if (canManage) main.querySelector(".add-incident").addEventListener("click", () => openIncidentForm({
          barangays,
          initial: null,
          onSave: createIncident,
          onSaved: async (saved) => {
            sort = { key: "date", direction: "desc" };
            reset(false);
            main.dispatchEvent(new CustomEvent("app:toast", { bubbles: true, detail: { message: "Incident added to the operations archive.", type: "success" } }));
            await refresh(saved.id);
          },
        }));
        if (canImport) {
          main.querySelector(".import-incidents-action").addEventListener("click", () => {
            openIncidentImport(main, async () => {
              sort = { key: "date", direction: "desc" };
              reset(false);
              await refresh();
            });
          });
          main.querySelector(".import-history-action").addEventListener("click", () => openImportHistory(main));
        }
        refreshSafely();
        void createMap(main.querySelector(".incident-side-map")).then(async (created) => {
          map = created.map;
          created.setResetViewAction(() => {
            const points = allRows.filter((row) => row.lat != null && row.lng != null
              && Number.isFinite(Number(row.lat)) && Number.isFinite(Number(row.lng)))
              .map((row) => [Number(row.lat), Number(row.lng)]);
            if (points.length) map.fitBounds(points, { padding: [28, 28], maxZoom: 14 });
            else created.resetToInitialView();
          });
          await renderIncidentMarkers();
          await new Promise((resolve) => requestAnimationFrame(resolve));
          map.invalidateSize({ animate: false, pan: false });
        });
        window.addEventListener("resize", () => {
          if (map) map.invalidateSize({ animate: false, pan: false });
        });
      };
      const paintRows = (total) => {
        const content = main.querySelector(".incident-table-content");
        if (!content) return;
        main.querySelector(".incident-count").textContent = formatIncidentCount(total);
        content.removeAttribute("aria-busy");
        const exportButton = main.querySelector(".export-incidents");
        exportButton.innerHTML = `${iconSvg("download",12)}Export filtered (${total})`;
        exportButton.disabled = total === 0;
        const hasCoordinates = allRows.some((row) => row.lat != null && row.lng != null
          && Number.isFinite(Number(row.lat)) && Number.isFinite(Number(row.lng)));
        main.querySelector(".fit-results").disabled = !hasCoordinates;
        const pages = Math.max(1, Math.ceil(total / pageSize));
        const rows = allRows.slice((page - 1) * pageSize, page * pageSize);
        if (!total) {
          const hasFilters = Object.values(currentFilters()).some(Boolean);
          content.innerHTML = `<div class="incident-empty-table"><div class="empty-state"><span class="empty-icon">${iconSvg("flame", 16)}</span><b>No incidents match your filters</b><small>Try another date range, barangay or severity.</small>${hasFilters ? '<button type="button" class="button button-secondary button-sm empty-clear-filters">Clear filters</button>' : ""}</div></div>`;
          content.querySelector(".empty-clear-filters")?.addEventListener("click", () => main.querySelector(".clear-filters").click());
          return;
        }
        const sortableColumns = [["id","Incident"],["barangay","Location"],["date","Date/Time"],["severity","Severity"],["alarm_status","Alarm"],["injured","Injured"],["fatalities","Fatalities"],["damage_php","Damage (PHP)"],["responseMinutes","Response"]];
        const riskLevel = (row) => {
          const severity = normalizedChoice(row.severity);
          if (severity === "critical") return "veryhigh";
          return ["low", "moderate", "high", "veryhigh"].includes(severity) ? severity : "unknown";
        };
        const severityLabel = (row) => {
          const severity = normalizedChoice(row.severityLabel || row.severity);
          return ({
            low: "Low",
            moderate: "Moderate",
            high: "High",
            veryhigh: "Very high",
          })[severity] || row.severityLabel || "Not recorded";
        };
        const numericCell = (value) => {
          if (value == null || value === "" || !Number.isFinite(Number(value))) return '<span class="incident-not-recorded">—</span>';
          const number = Number(value);
          return `<span class="${number === 0 ? "incident-zero" : "incident-nonzero"}">${escape(value)}</span>`;
        };
        content.innerHTML = `<div class="incident-table-scroll"><table class="incident-table"><thead><tr>${sortableColumns.map(([key,label])=>`<th scope="col" aria-sort="${sort.key===key?(sort.direction==="asc"?"ascending":"descending"):"none"}"><button type="button" class="sort-header" data-sort="${key}" aria-label="Sort by ${label}"><span class="sort-label">${label}</span><span class="sort-indicator" aria-hidden="true">${sort.key===key?(sort.direction==="asc"?"↑":"↓"):"↕"}</span></button></th>`).join("")}</tr></thead><tbody>${rows.map((row)=>`<tr tabindex="0" class="${selected?.id === row.id ? "selected" : ""}" data-row="${escape(row.id)}"><td data-label="Incident"><b>${escape(row.id)}</b><span class="incident-class-caption">${escape(row.fireClass || "Fire incident")}</span></td><td data-label="Location"><span class="incident-location-name">${escape(row.barangay || "Not recorded")}</span>${row.locationText ? `<small>${escape(row.locationText)}</small>` : ""}</td><td data-label="Date/time">${formatIncidentTableDateTime(row.date,row.time)}</td><td data-label="Severity"><span class="risk-chip risk-${riskLevel(row)}">${escape(severityLabel(row))}</span></td><td data-label="Alarm" title="${escape(row.alarm_status || "Not recorded")}">${row.alarm_status ? escape(row.alarm_status) : '<span class="incident-not-recorded">Not recorded</span>'}</td><td data-label="Injured" class="numeric-cell">${numericCell(row.injured)}</td><td data-label="Fatalities" class="numeric-cell">${numericCell(row.fatalities)}</td><td data-label="Damage" class="numeric-cell">${row.damage_php == null || row.damage_php === "" || !Number.isFinite(Number(row.damage_php)) ? '<span class="incident-not-recorded">—</span>' : `<span class="incident-damage-amount">${formatMoney(row.damage_php)}</span>`}</td><td data-label="Response" class="numeric-cell">${row.responseMinutes == null || row.responseMinutes === "" || !Number.isFinite(Number(row.responseMinutes)) ? '<span class="incident-not-recorded">—</span>' : `<span class="${Number(row.responseMinutes) === 0 ? "incident-zero" : ""}">${escape(row.responseMinutes)} min</span>`}</td></tr>`).join("")}</tbody></table></div>${pagination(total,pages)}`;
        content.querySelectorAll("[data-row]").forEach((row) => {
          const selectRow = () => openDetails(allRows.find((item) => String(item.id) === row.dataset.row));
          row.addEventListener("click", selectRow);
          row.addEventListener("keydown", (event) => {
            if (event.key === "Enter" || event.key === " ") {
              event.preventDefault();
              selectRow();
            }
          });
        });
        content.querySelectorAll("[data-sort]").forEach((button) => button.addEventListener("click", () => {
          const key = button.dataset.sort;
          sort = { key, direction: sort.key === key && sort.direction === "desc" ? "asc" : "desc" };
          const params = new URLSearchParams(location.search); params.set("sort",sort.key);params.set("dir",sort.direction);params.delete("page");history.pushState(null,"",`${location.pathname}?${params}`);page=1;refreshSafely();
        }));
        content.querySelectorAll("[data-page]").forEach((button) => button.addEventListener("click", () => { page = Number(button.dataset.page); const params = new URLSearchParams(location.search);params.set("page",String(page));history.pushState(null,"",`${location.pathname}?${params}`);refreshSafely(); }));
        content.querySelector(".incident-page-size").addEventListener("change", (event) => {
          pageSize = Number(event.target.value);
          page = 1;
          const params = new URLSearchParams(location.search);
          params.set("page_size", String(pageSize));
          params.delete("page");
          history.replaceState(null, "", `${location.pathname}?${params}`);
          paintRows(totalRows);
        });
      };
      const pagination = (total, pages) => `<footer class="incident-pagination"><small>Showing ${(page-1)*pageSize+1}–${Math.min(page*pageSize,total)} of ${total}</small><label>Rows <select class="incident-page-size ui-form-control" aria-label="Rows per page">${[10,25,50].map((size)=>`<option value="${size}" ${pageSize===size?"selected":""}>${size}</option>`).join("")}</select></label><div><button type="button" class="button button-secondary button-sm" data-page="${Math.max(1,page-1)}" aria-label="Previous page" ${page<=1?"disabled":""}>${iconSvg("chevronLeft",16)}</button><span>Page ${page} of ${pages}</span><button type="button" class="button button-secondary button-sm" data-page="${Math.min(pages,page+1)}" aria-label="Next page" ${page>=pages?"disabled":""}>${iconSvg("chevronRight",16)}</button></div></footer>`;
      const focusIncidentOnMap = (row) => {
        if (!map || row.lat == null || row.lng == null || !Number.isFinite(Number(row.lat)) || !Number.isFinite(Number(row.lng))) return;
        const point = [Number(row.lat), Number(row.lng)];
        map.setView(point, Math.max(map.getZoom(), 14), { animate: true });
        const incidentGroup = incidentLayerSet?.groups.incidents?.getLayers?.()[0];
        const marker = incidentGroup?.getLayers?.().find((layer) => layer.options?.title === String(row.id));
        if (marker && typeof incidentGroup.zoomToShowLayer === "function") {
          incidentGroup.zoomToShowLayer(marker, () => marker.openPopup());
        } else {
          marker?.openPopup();
        }
      };
      const openDetails = (row) => {
        if (!row) return;
        selected = row;
        const rowIndex = allRows.findIndex((item) => String(item.id) === String(row.id));
        if (rowIndex >= 0) {
          const targetPage = Math.floor(rowIndex / pageSize) + 1;
          if (targetPage !== page) {
            page = targetPage;
            const params = new URLSearchParams(location.search);
            if (page === 1) params.delete("page"); else params.set("page", String(page));
            history.replaceState(null, "", `${location.pathname}${params.size ? `?${params}` : ""}`);
            paintRows(totalRows);
          }
        }
        main.querySelectorAll("[data-row]").forEach((item) => item.classList.toggle("selected", item.dataset.row === String(row.id)));
        [...main.querySelectorAll("[data-row]")].find((item) => item.dataset.row === String(row.id))
          ?.scrollIntoView({ block: "nearest", behavior: "smooth" });
        focusIncidentOnMap(row);
        const normalizedSeverity = normalizedChoice(row.severity);
        const detailLevel = ["low", "moderate", "high", "veryhigh"].includes(normalizedSeverity) ? normalizedSeverity : "unknown";
        const detailValue = (value) => value == null || value === "" ? "Not recorded" : escape(value);
        const detailCount = (value) => value == null || value === "" || !Number.isFinite(Number(value))
          ? "Not recorded" : escape(new Intl.NumberFormat("en-PH").format(Number(value)));
        const detailMoney = (value) => value == null || value === "" ? "Not recorded" : formatMoney(value);
        const hasCoordinates = row.lat != null && row.lng != null
          && Number.isFinite(Number(row.lat)) && Number.isFinite(Number(row.lng));
        const coordinates = hasCoordinates ? `${Number(row.lat).toFixed(5)}, ${Number(row.lng).toFixed(5)}` : "";
        const areaId = row.areaId == null || row.areaId === "" ? "" : String(row.areaId);
        const detail = document.createElement("div");
        detail.className = "incident-detail";
        detail.innerHTML = `<div class="incident-detail-layout">
          <div class="incident-detail-copy">
            <section class="incident-detail-stats" aria-label="Incident impact">
              <article class="card surface-card trend-kpi ${Number(row.injured) > 0 ? "is-emphasized" : ""}"><small>Injured</small><strong>${detailCount(row.injured)}</strong></article>
              <article class="card surface-card trend-kpi ${Number(row.fatalities) > 0 ? "is-emphasized" : ""}"><small>Fatalities</small><strong>${detailCount(row.fatalities)}</strong></article>
              <article class="card surface-card trend-kpi"><small>Damage (PHP)</small><strong>${detailMoney(row.damage_php)}</strong></article>
              <article class="card surface-card trend-kpi"><small>Response time</small><strong>${row.responseMinutes == null || row.responseMinutes === "" ? "Not recorded" : `${escape(row.responseMinutes)} min`}</strong></article>
            </section>
            <dl>
              <dt>Date &amp; time</dt><dd>${escape(formatIncidentDateTime(row.date, row.time))}</dd>
              <dt>Location details</dt><dd>${detailValue(row.locationText)}</dd>
              <dt>Alarm status</dt><dd>${detailValue(row.alarm_status)}</dd>
              <dt>Cause</dt><dd>${detailValue(row.cause)}</dd>
              <dt>Notes</dt><dd>${detailValue(row.notes)}</dd>
            </dl>
          </div>
          <section class="incident-detail-location" aria-label="Incident location">
            <div class="incident-detail-map"></div>
            <div class="incident-detail-map-actions">
              <button type="button" class="button button-secondary button-sm copy-detail-coordinates" ${hasCoordinates ? "" : "disabled"}>Copy coordinates</button>
              ${areaId ? `<a class="button button-secondary button-sm open-risk-map" href="risk-map.html?area=${encodeURIComponent(areaId)}">Open in Risk Map</a>` : ""}
            </div>
            <small class="incident-detail-coordinate" aria-live="polite">${hasCoordinates ? `Lat ${Number(row.lat).toFixed(5)}, Lng ${Number(row.lng).toFixed(5)}` : "Location not recorded"}</small>
          </section>
        </div>`;
        const detailFooter = document.createElement("footer");
        detailFooter.className = "modal-fixed-footer incident-detail-actions";
        const editButton = document.createElement("button");
        editButton.type = "button";
        editButton.className = "button button-primary edit-incident";
        editButton.textContent = "Edit incident";
        const deleteButton = document.createElement("button");
        deleteButton.type = "button";
        deleteButton.className = "button button-danger delete-incident";
        deleteButton.textContent = "Delete";
        const closeButton = document.createElement("button");
        closeButton.type = "button";
        closeButton.className = "button button-secondary overlay-cancel";
        closeButton.textContent = "Close";
        if (canManage) detailFooter.append(deleteButton, editButton);
        detailFooter.append(closeButton);
        let detailMapClosed = false;
        let destroyDetailMap;
        detailsClose = openOverlay({
          title: row.id,
          subtitle: `${row.fireClass ? `${row.fireClass} fire` : "Fire incident"} · ${row.barangay || "Barangay not recorded"}, Tacloban City`,
          kind: "modal",
          content: detail,
          footer: detailFooter,
          onClose: () => { detailMapClosed = true; destroyDetailMap?.(); },
        });
        const detailPanel = document.querySelector(".modal-backdrop:last-child .modal-panel");
        detailPanel?.classList.add("incident-detail-modal");
        const headingCopy = detailPanel?.querySelector(".modal-heading-copy");
        if (headingCopy) {
          const severityBadge = document.createElement("span");
          severityBadge.className = `risk-chip risk-${detailLevel} incident-detail-severity`;
          severityBadge.textContent = row.severityLabel || "Not recorded";
          headingCopy.insertBefore(severityBadge, headingCopy.querySelector("p"));
        }
        detail.querySelector(".copy-detail-coordinates").addEventListener("click", async (event) => {
          const button = event.currentTarget;
          try {
            await navigator.clipboard.writeText(coordinates);
            button.textContent = "Copied";
            detail.querySelector(".incident-detail-coordinate").textContent = `Copied: ${coordinates}`;
            window.setTimeout(() => { if (button.isConnected) button.textContent = "Copy coordinates"; }, 1600);
          } catch (error) {
            main.dispatchEvent(new CustomEvent("app:toast", {
              bubbles: true,
              detail: { message: error.message || "Coordinates could not be copied.", type: "error" },
            }));
          }
        });
        void createMap(detail.querySelector(".incident-detail-map"), { zoom: 14 }).then(async ({ map: detailMap, L, destroy }) => {
          destroyDetailMap = destroy;
          if (detailMapClosed) { destroy(); return; }
          if (hasCoordinates) {
            const point = [Number(row.lat), Number(row.lng)];
            detailMap.setView(point, 14);
            const icon = L.divIcon({
              className: `incident-marker incident-marker-${detailLevel}`,
              html: `<span>${iconSvg("flame", 14)}</span>`,
              iconSize: [24, 24],
              iconAnchor: [12, 12],
            });
            L.marker(point, { icon, title: String(row.id) })
              .bindPopup(`<div class="incident-popup"><b>${escape(row.id)}</b><span>${escape(row.barangay || "Barangay not recorded")}</span><span class="incident-popup-severity incident-popup-severity-${detailLevel}">${escape(row.severityLabel || "Not recorded")}</span><small>Damage: ${detailMoney(row.damage_php)}</small></div>`)
              .addTo(detailMap);
          }
          await new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve)));
          if (!detailMapClosed) detailMap.invalidateSize({ animate: false, pan: false });
        }).catch((error) => {
          if (detailMapClosed) return;
          console.error("Unable to load the incident detail map.", error);
          detail.querySelector(".incident-detail-map").textContent = "The location map could not be loaded.";
        });
        editButton.addEventListener("click", () => openIncidentForm({
          barangays,
          initial: row,
          onSave: async (data) => { await updateIncident(row.id, data); await refresh(); },
          onSaved: async () => { detailsClose?.(); },
        }));
        deleteButton.addEventListener("click", () => {
          const confirmation = document.createElement("div");
          confirmation.className = "incident-delete-confirm";
          confirmation.innerHTML = `<p>Delete <strong>${escape(row.id)}</strong>? This can't be undone and will update the risk index for <strong>${escape(row.barangay || "the selected barangay")}</strong>.</p><small class="incident-delete-error" role="alert" hidden></small>`;
          const confirmationFooter = document.createElement("footer");
          confirmationFooter.className = "modal-fixed-footer incident-delete-actions";
          const cancelDelete = document.createElement("button");
          cancelDelete.type = "button";
          cancelDelete.className = "button button-secondary overlay-cancel";
          cancelDelete.textContent = "Cancel";
          const confirmDelete = document.createElement("button");
          confirmDelete.type = "button";
          confirmDelete.className = "button button-danger";
          confirmDelete.textContent = "Delete";
          confirmationFooter.append(cancelDelete, confirmDelete);
          const closeConfirmation = openOverlay({
            title: "Delete incident?",
            subtitle: "This action cannot be undone.",
            content: confirmation,
            footer: confirmationFooter,
            initialFocus: cancelDelete,
          });
          document.querySelector(".modal-backdrop:last-child .modal-panel")?.classList.add("incident-delete-confirm-modal");
          confirmDelete.addEventListener("click", async () => {
            confirmDelete.disabled = true;
            cancelDelete.disabled = true;
            let deleted = false;
            try {
              await deleteIncident(row.id);
              deleted = true;
              closeConfirmation();
              detailsClose?.();
              await refresh();
              main.dispatchEvent(new CustomEvent("app:toast", {
                bubbles: true,
                detail: { message: "Incident deleted.", type: "success" },
              }));
            } catch (error) {
              if (deleted) {
                console.error("Incident was deleted but the list could not be refreshed.", error);
                main.dispatchEvent(new CustomEvent("app:toast", {
                  bubbles: true,
                  detail: { message: `Incident deleted, but the list could not be refreshed: ${error.message || "Unknown error."}`, type: "error" },
                }));
                return;
              }
              confirmDelete.disabled = false;
              cancelDelete.disabled = false;
              const errorText = confirmation.querySelector(".incident-delete-error");
              errorText.textContent = error.message || "Incident could not be deleted.";
              errorText.hidden = false;
            }
          });
        });
      };
      const openIncidentForm = async ({barangays,initial,onSave,onSaved}) => {
        const content=document.createElement("form");
        content.id="incident-form";
        content.className="incident-form-grid";
        content.noValidate=true;
        const errorBanner=document.createElement("div");
        errorBanner.className="incident-form-error-banner";
        errorBanner.setAttribute("role","alert");
        errorBanner.hidden=true;
        const details=document.createElement("section");
        details.className="incident-form-section";
        details.innerHTML='<h3>Incident details</h3>';
        let fieldIndex=0;
        const fieldRow=(className="")=>{const row=document.createElement("div");row.className=`incident-form-row ${className}`.trim();details.append(row);return row;};
        const createField=(labelText,control,{required=false,typeName=control.tagName.toLowerCase()}={})=>{
          const wrapper=document.createElement("div");
          wrapper.className="incident-field";
          const id=`incident-${typeName}-${++fieldIndex}`;
          const label=document.createElement("label");label.className="ui-form-label";label.htmlFor=id;label.textContent=labelText;
          if(required){const star=document.createElement("span");star.className="required-mark";star.setAttribute("aria-hidden","true");star.textContent=" *";label.append(star);control.required=true;}
          control.id=id;control.classList.add("ui-form-control");control.setAttribute("aria-describedby",`${id}-error`);
          const error=document.createElement("small");error.id=`${id}-error`;error.className="incident-field-error";error.hidden=true;
          wrapper.append(label,control,error);
          return {wrapper,control,error};
        };
        const initialBarangay=barangays.find((item)=>item.name===initial?.barangay||String(item.id)===String(initial?.areaId))?.name??initial?.barangay??"";
        const areaSelect=makeSelect(barangays.map(({name})=>name),initialBarangay,"Unknown / Not recorded");
        const incidentId=document.createElement("input");incidentId.placeholder="BFP incident reference";incidentId.maxLength=64;incidentId.value=initial?.id??"";incidentId.readOnly=Boolean(initial);
        const classSelect=makeSelect(fireClasses,initial?.fireClass??"Residential");
        const severitySelect=makeSelect(severities,initial?.severityLabel??"High");
        const date=document.createElement("input");date.type="date";date.value=initial?.date??formatDateInManila();
        date.max=formatDateInManila();
        const cause=document.createElement("input");cause.placeholder="e.g. Electrical short circuit";cause.minLength=2;cause.value=initial?.cause??"";
        const alarmStatus=makeSelect(alarmStatuses,initial?.alarm_status??"","Not recorded");
        const time=document.createElement("input");time.type="time";time.value=initial?.time??formatTimeInManila();
        const response=document.createElement("input");response.type="number";response.min="0";response.max="180";response.value=initial?.responseMinutes??"";
        const injured=document.createElement("input");injured.type="number";injured.min="0";injured.step="1";injured.value=initial?.injured??"";
        const fatalities=document.createElement("input");fatalities.type="number";fatalities.min="0";fatalities.step="1";fatalities.value=initial?.fatalities??"";
        const initialDamage=initial?.damage_php;
        const initialDamageNumber=Number(initialDamage);
        const damage=document.createElement("input");damage.type="text";damage.inputMode="decimal";damage.autocomplete="off";damage.value=initialDamage==null||initialDamage===""?"":Number.isFinite(initialDamageNumber)?new Intl.NumberFormat("en-PH",{maximumFractionDigits:2}).format(initialDamageNumber):String(initialDamage);
        const locationText=document.createElement("input");locationText.maxLength=255;locationText.placeholder="Street, landmark or location details";locationText.value=initial?.locationText??"";
        const incidentIdField=createField("Incident ID",incidentId,{required:true});
        const barangayField=createField("Barangay",areaSelect);
        const classField=createField("Fire class",classSelect,{required:true});
        const severityField=createField("Severity",severitySelect,{required:true});
        const dateField=createField("Date",date,{required:true});
        const causeField=createField("Cause",cause);
        const alarmField=createField("Alarm status",alarmStatus);
        const timeField=createField("Time",time,{required:true});
        const responseField=createField("Response time",response);
        const injuredField=createField("Injured",injured);
        const fatalitiesField=createField("Fatalities",fatalities);
        const damageField=createField("Damage (PHP)",damage);
        const locationTextField=createField("Location details",locationText);
        incidentIdField.wrapper.classList.toggle("incident-id-readonly",Boolean(initial));
        if(initial){
          const lockHint=document.createElement("small");
          lockHint.className="incident-field-hint";
          lockHint.innerHTML=`${iconSvg("lock",11)} ID is locked after creation`;
          incidentIdField.wrapper.append(lockHint);
        }
        damageField.wrapper.classList.add("incident-money-field");
        responseField.wrapper.classList.add("incident-suffix-field","incident-minutes-field");
        for(const item of [incidentIdField,barangayField,classField,severityField,dateField,causeField,alarmField,timeField,responseField,injuredField,fatalitiesField,damageField,locationTextField]){
          item.control.addEventListener("input",()=>{if(item.control.checkValidity()){item.error.hidden=true;item.control.setAttribute("aria-invalid","false");item.wrapper.classList.remove("has-error");}});
          item.control.addEventListener("change",()=>{if(item.control.checkValidity()){item.error.hidden=true;item.control.setAttribute("aria-invalid","false");item.wrapper.classList.remove("has-error");}});
        }
        fieldRow("incident-form-row-three incident-id-row").append(incidentIdField.wrapper,barangayField.wrapper,classField.wrapper);
        fieldRow("incident-form-row-three").append(severityField.wrapper,alarmField.wrapper,responseField.wrapper);
        fieldRow("incident-form-row-three").append(dateField.wrapper,timeField.wrapper,damageField.wrapper);
        fieldRow("incident-form-row-three").append(injuredField.wrapper,fatalitiesField.wrapper,causeField.wrapper);
        const requiredNote=document.createElement("small");requiredNote.className="incident-required-note";requiredNote.innerHTML='<span class="required-mark">*</span> required';
        content.append(errorBanner,requiredNote,details);
        const notesSection=document.createElement("section");notesSection.className="incident-form-section incident-notes-section";
        const notes=document.createElement("textarea");notes.rows=3;notes.maxLength=500;notes.placeholder="Add incident notes";notes.value=initial?.notes??"";
        const notesField=createField("Notes",notes,{typeName:"notes"});
        const counter=document.createElement("small");counter.className="incident-notes-counter";counter.textContent=`${notes.value.length}/500`;
        notesField.wrapper.append(counter);notesSection.append(notesField.wrapper);content.append(notesSection);
        notes.addEventListener("input",()=>{counter.textContent=`${notes.value.length}/500`;});
        const locationSection=document.createElement("section");locationSection.className="incident-form-section location-picker";locationSection.tabIndex=-1;
        locationSection.innerHTML=`<h3>Location</h3><b class="location-picker-title">Pick location on map</b><small class="location-picker-help">Click the map to place the pin.</small><div class="location-picker-map"></div><div class="location-picker-meta"><button type="button" class="picked-location" aria-live="polite" disabled></button><button type="button" class="button button-secondary button-sm reset-location">Reset to barangay center</button></div>`;
        const boundaryWarning=document.createElement("small");boundaryWarning.className="location-boundary-warning";boundaryWarning.setAttribute("role","status");boundaryWarning.hidden=true;locationSection.append(boundaryWarning);
        locationSection.append(locationTextField.wrapper);
        const locationError=document.createElement("small");locationError.className="incident-field-error";locationError.setAttribute("role","alert");locationError.hidden=true;locationSection.append(locationError);
        content.append(locationSection);
        const areaCenter=(name)=>{
          const center=barangays.find(item=>item.name===name)?.center;
          if(Array.isArray(center)&&center.length===2&&center.every(value=>Number.isFinite(Number(value))))return [Number(center[0]),Number(center[1])];
          if(center&&Number.isFinite(Number(center.lat))&&Number.isFinite(Number(center.lng)))return [Number(center.lat),Number(center.lng)];
          return null;
        };
        const hasInitialCoordinates=initial?.lat!=null&&initial.lat!==""&&initial?.lng!=null&&initial.lng!=="";
        const initialPoint=hasInitialCoordinates&&Number.isFinite(Number(initial.lat))&&Number.isFinite(Number(initial.lng))?[Number(initial.lat),Number(initial.lng)]:null;
        let chosenPoint=initialPoint??areaCenter(areaSelect.value);
        let dirty=false;
        let pin=null;
        let pickMap;
        let save;
        let coordinateCopyTimer=0;
        const updateCoordinate=(coords)=>{
          chosenPoint=coords;
          locationError.hidden=true;
          errorBanner.hidden=true;
          boundaryWarning.hidden=true;
          const coordinateButton=locationSection.querySelector(".picked-location");
          coordinateButton.textContent=`Lat ${coords[0].toFixed(5)}, Lng ${coords[1].toFixed(5)}`;
          coordinateButton.disabled=false;
          const selectedBarangay=barangays.find((item)=>item.name===areaSelect.value);
          const boundary=riskAreas.find((area)=>String(area.id)===String(selectedBarangay?.id)||area.name===areaSelect.value);
          const inside=geometryContainsPoint(boundary?.geometry,coords[0],coords[1]);
          if(inside===false){
            boundaryWarning.textContent=`This pin appears to be outside ${areaSelect.value}. You can still save it if the location is correct.`;
            boundaryWarning.hidden=false;
          }
          pin?.remove();
          if(!pickMap)return;
          const level=normalizedChoice(severitySelect.value);
          const markerLevel=["low","moderate","high","veryhigh"].includes(level)?level:"unknown";
          const icon=window.L.divIcon({
            className:`incident-marker incident-marker-${markerLevel}`,
            html:`<span>${iconSvg("flame",14)}</span>`,
            iconSize:[24,24],
            iconAnchor:[12,12],
          });
          pin=window.L.marker(coords,{draggable:true,icon}).addTo(pickMap);
          pin.on("dragend",()=>{markDirty();updateCoordinate([pin.getLatLng().lat,pin.getLatLng().lng]);});
        };
        const footer=document.createElement("footer");footer.className="modal-fixed-footer incident-form-actions";
        const cancel=document.createElement("button");cancel.type="button";cancel.className="button button-secondary overlay-cancel";cancel.textContent="Cancel";
        save=document.createElement("button");save.type="submit";save.className="button button-primary";save.textContent=initial?"Save changes":"Add incident";save.disabled=Boolean(initial);
        save.setAttribute("form",content.id);
        footer.append(cancel,save);
        const markDirty=()=>{dirty=true;if(initial)save.disabled=false;};
        let pickerDestroyed=false;
        let destroyPickerMap=null;
        let centerLookup=0;
        const locateBarangayCenter=async(name)=>{
          const request=++centerLookup;
          if(!name||name==="Unknown")return null;
          let center=areaCenter(name);
          if(!center){
            locationSection.querySelector(".location-picker-help").textContent="Looking up the selected barangay center…";
            try{
              const matches=await nominatimSearch(`${name}, Tacloban City, Philippines`);
              const result=matches.find(item=>Number.isFinite(item.lat)&&Number.isFinite(item.lng)&&item.lat>=11.10&&item.lat<=11.35&&item.lng>=124.90&&item.lng<=125.10);
              if(result)center=[result.lat,result.lng];
            }catch(error){
              console.error("Unable to find the barangay map center.",error);
            }
          }
          if(request!==centerLookup||areaSelect.value!==name)return null;
          if(!center){
            locationSection.querySelector(".location-picker-help").textContent="Barangay center unavailable. Click the map to set the incident location.";
            return null;
          }
          locationSection.querySelector(".location-picker-help").textContent="Selected barangay center. Drag the pin or click the map to adjust it.";
          if(pickMap)pickMap.setView(center,14);
          updateCoordinate(center);
          return center;
        };
        damage.addEventListener("focus",()=>{damage.value=damage.value.replace(/,/g,"");});
        damage.addEventListener("blur",()=>{
          const value=damage.value.trim().replace(/,/g,"");
          if(value!==""&&Number.isFinite(Number(value))&&Number(value)>=0)damage.value=new Intl.NumberFormat("en-PH",{maximumFractionDigits:2}).format(Number(value));
        });
        locationSection.querySelector(".picked-location").addEventListener("click",async(event)=>{
          const button=event.currentTarget;
          if(!chosenPoint)return;
          const value=`${chosenPoint[0].toFixed(5)}, ${chosenPoint[1].toFixed(5)}`;
          try{
            await navigator.clipboard.writeText(value);
            button.textContent="Copied";
            window.clearTimeout(coordinateCopyTimer);
            coordinateCopyTimer=window.setTimeout(()=>{if(button.isConnected)button.textContent=`Lat ${chosenPoint[0].toFixed(5)}, Lng ${chosenPoint[1].toFixed(5)}`;},1600);
          }catch(error){
            main.dispatchEvent(new CustomEvent("app:toast",{bubbles:true,detail:{message:error.message||"Coordinates could not be copied.","type":"error"}}));
          }
        });
        content.addEventListener("input",()=>{markDirty();errorBanner.hidden=true;});
        content.addEventListener("change",(event)=>{
          markDirty();
          errorBanner.hidden=true;
          if(event.target===areaSelect){
            centerLookup++;
            pin?.remove();
            pin=null;
            chosenPoint=null;
            const coordinateButton=locationSection.querySelector(".picked-location");
            coordinateButton.textContent="";
            coordinateButton.disabled=true;
            boundaryWarning.hidden=true;
            void locateBarangayCenter(areaSelect.value);
          }else if(event.target===severitySelect&&chosenPoint){
            updateCoordinate(chosenPoint);
          }
        });
        content.addEventListener("keydown",(event)=>{if(event.key==="Enter"&&event.target instanceof HTMLSelectElement)event.preventDefault();});
        const close=openOverlay({title:initial?"Edit incident":"Add incident",subtitle:initial?"Update this fire incident record":"Record a fire incident for the archive.",content,footer,initialFocus:barangayField.control,canClose:()=>!dirty||window.confirm("Discard your unsaved incident changes?"),onClose:()=>{pickerDestroyed=true;destroyPickerMap?.();}});
        document.querySelector(".modal-backdrop:last-child .modal-panel")?.classList.add("incident-form-modal");
        let mapCreated;
        try{
          mapCreated=await createMap(locationSection.querySelector(".location-picker-map"),{zoom:14});
        }catch(error){
          console.error("Unable to initialize the incident location picker.",error);
          locationSection.querySelector(".location-picker-help").textContent="The map could not be loaded. Check your connection and try again.";
          main.dispatchEvent(new CustomEvent("app:toast",{bubbles:true,detail:{message:error.message||"The incident map could not be loaded.","type":"error"}}));
          return;
        }
        destroyPickerMap=mapCreated.destroy;
        if(pickerDestroyed){destroyPickerMap();return;}
        pickMap=mapCreated.map;
        pickMap.scrollWheelZoom.disable();
        const mapContainer=pickMap.getContainer();
        mapContainer.tabIndex=0;
        mapContainer.setAttribute("aria-label","Incident location picker. Focus or click the map to enable scroll-wheel zoom.");
        const enableWheelZoom=()=>pickMap?.scrollWheelZoom.enable();
        mapContainer.addEventListener("focusin",enableWheelZoom);
        mapContainer.addEventListener("click",enableWheelZoom);
        if(chosenPoint)pickMap.setView(chosenPoint,14);
        if(chosenPoint)updateCoordinate(chosenPoint);
        pickMap.on("click",(event)=>{markDirty();updateCoordinate([event.latlng.lat,event.latlng.lng]);});
        locationSection.querySelector(".reset-location").addEventListener("click",()=>{markDirty();void locateBarangayCenter(areaSelect.value);});
        if(!initialPoint&&areaSelect.value)void locateBarangayCenter(areaSelect.value);
        await new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(()=>setTimeout(resolve,180))));
        pickMap.invalidateSize({animate:false,pan:false});
        content.addEventListener("submit",async(event)=>{
          event.preventDefault();
          if(initial&&!dirty)return;
          let valid=true;
          for(const item of [incidentIdField,barangayField,classField,severityField,dateField,causeField,alarmField,timeField,responseField,injuredField,fatalitiesField,damageField]){
            const control=item.control;
            const damageValue=damage.value.trim().replace(/,/g,"");
            const damageInvalid=control===damage&&damageValue!==""&&!/^\d+(?:\.\d{1,2})?$/.test(damageValue);
            const message=control.validity.valueMissing?"This field is required.":control.validity.tooShort?"Enter at least 2 characters.":control.validity.tooLong?"Enter no more than 64 characters.":control===date&&control.validity.rangeOverflow?"Date cannot be in the future.":control.validity.badInput||damageInvalid?"Enter a valid non-negative number.":control.validity.rangeUnderflow||control.validity.rangeOverflow?(control===response?"Enter a response time between 0 and 180 minutes.":"Enter a non-negative value."):"";
            item.error.textContent=message;item.error.hidden=!message;control.setAttribute("aria-invalid",String(Boolean(message)));item.wrapper.classList.toggle("has-error",Boolean(message));
            if(message)valid=false;
          }
          if(!valid){[incidentIdField,barangayField,classField,severityField,dateField,causeField,alarmField,timeField,responseField,injuredField,fatalitiesField,damageField].find(item=>!item.error.hidden)?.control.focus();return;}
          if(!chosenPoint){const message="Select a location on the map or choose a barangay with a known center.";locationError.textContent=message;locationError.hidden=false;errorBanner.textContent=message;errorBanner.hidden=false;locationSection.focus();return;}
          save.disabled=true;save.textContent="Saving…";
          let saved;
          try{const barangay=barangays.find(item=>item.name===areaSelect.value);saved=await onSave({incidentId:incidentId.value.trim(),barangay:areaSelect.value||null,barangayId:barangay?.id??null,locationText:locationText.value.trim()||null,fireClass:classSelect.value,severityLabel:severitySelect.value,date:date.value,time:time.value,cause:cause.value.trim()||null,alarm_status:alarmStatus.value||null,responseMinutes:response.value===""?null:Number(response.value),injured:injured.value===""?null:Number(injured.value),fatalities:fatalities.value===""?null:Number(fatalities.value),damage_php:damage.value.trim()===""?null:Number(damage.value.replace(/,/g,"")),notes:notes.value,lat:chosenPoint[0],lng:chosenPoint[1]});}
          catch(error){
            save.disabled=Boolean(initial)&&!dirty;save.textContent=initial?"Save changes":"Add incident";
            errorBanner.textContent=error.message||"Incident could not be saved.";
            errorBanner.hidden=false;
            const payload=error.payload;
            const detail=[...(Array.isArray(payload?.detail)?payload.detail:[]),...(Array.isArray(payload?.error?.details)?payload.error.details:[])].find((item)=>item?.loc||item?.field);
            const fieldName=detail?.field??(Array.isArray(detail?.loc)?detail.loc[detail.loc.length-1]:null);
            const fields={incident_id:incidentIdField,barangay_id:barangayField,fire_class:classField,severity:severityField,incident_datetime:dateField,date:dateField,time:timeField,response_time_min:responseField,injured:injuredField,fatalities:fatalitiesField,damage_php:damageField};
            const code=payload?.error?.code;
            const field=({INCIDENT_ID_EXISTS:incidentIdField,BARANGAY_NOT_FOUND:barangayField,INVALID_BARANGAY:barangayField,FUTURE_INCIDENT_DATE:dateField})[code]??fields[fieldName]??(code==="VALIDATION_ERROR"&&date.value>formatDateInManila()?dateField:null);
            const fieldMessage=detail?.msg??detail?.message??error.message??"Incident could not be saved.";
            if(field){field.error.textContent=fieldMessage;field.error.hidden=false;field.control.setAttribute("aria-invalid","true");field.wrapper.classList.add("has-error");field.control.focus();}
            if(code==="INVALID_LOCATION"||fieldName==="latitude"||fieldName==="longitude"){
              locationError.textContent=fieldMessage;locationError.hidden=false;locationSection.focus();
            }
            return;
          }
          dirty=false;
          close();
          if(initial){
            main.dispatchEvent(new CustomEvent("app:toast",{bubbles:true,detail:{message:"Incident changes saved.","type":"success"}}));
          }
          if(onSaved){
            try{await onSaved(saved);}
            catch(error){
              console.error("Incident was saved but the list could not be refreshed.",error);
              main.dispatchEvent(new CustomEvent("app:toast",{bubbles:true,detail:{message:`Incident saved, but the list could not be refreshed: ${error.message||"Unknown error."}`,type:"error"}}));
            }
          }
        });
      };
      renderPage();
    } catch (error) {
      console.error("Unable to load the incident archive.", error);
      main.innerHTML=`<div class="phase4-page"><div class="query-error" role="alert"><b>Incident archive data could not be loaded.</b><button class="button button-primary">Retry</button></div></div>`;
      main.querySelector("button").addEventListener("click",loadData);
    }
  };
  await loadData();
}
