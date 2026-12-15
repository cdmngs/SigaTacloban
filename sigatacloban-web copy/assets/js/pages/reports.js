import {
  createReport,
  deleteReport,
  downloadReportPdf,
  getReport,
  listReports,
} from "../api/reports.js?v=2026-12-15-10-40";
import { fetchRiskAreas } from "../api/risk.js?v=2026-12-15-10-40";
import { fetchBarangays } from "../api/barangays.js?v=2026-12-15-10-40";
import { openOverlay } from "../ui/overlays.js?v=2026-12-15-10-40";
import { escapeHtml } from "../utils/dom.js?v=2026-12-15-10-40";
import { iconSvg } from "../ui/icons.js?v=2026-12-15-10-40";
import {
  addDaysInManila,
  formatDateInManila,
  yearInManila,
  yearMonthInManila,
} from "../utils/date.js?v=2026-12-15-10-40";

const styles = ["phase4-pages.css", "reports.css", "reports-snapshot.css"];
const sections = [
  ["executiveSummary", "Executive summary"],
  ["cityRisk", "City risk overview"],
  ["highRiskAreas", "Highest-risk barangays"],
  ["incidentHistory", "Incident history"],
  ["trends", "Trends"],
  ["coverage", "Station coverage"],
  ["mlSummary", "Model evaluation summary"],
];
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

function lastFullMonthRange() {
  const { year, month } = yearMonthInManila();
  const lastDay = new Date(Date.UTC(year, month - 1, 0));
  const firstDay = new Date(Date.UTC(lastDay.getUTCFullYear(), lastDay.getUTCMonth(), 1));
  return [formatDateInManila(firstDay), formatDateInManila(lastDay)];
}

function defaultSettings(areaId = "") {
  const [dateStart, dateEnd] = lastFullMonthRange();
  return {
    title: "Tacloban City Fire Risk Assessment",
    dateStart,
    dateEnd,
    areaId,
    sections: sections.map(([key]) => key),
  };
}

function formatReportDate(value) {
  return new Date(value).toLocaleDateString("en-GB", {
    day: "2-digit",
    month: "short",
    year: "numeric",
    timeZone: "Asia/Manila",
  });
}

function formatGeneratedAt(value) {
  return new Date(value).toLocaleString("en-PH", {
    dateStyle: "medium",
    timeStyle: "short",
    timeZone: "Asia/Manila",
  });
}

function formatMoney(value) {
  if (value == null) return "—";
  return `PHP ${Number(value).toLocaleString("en-PH", {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  })}`;
}

function formatKnown(value) {
  return value == null ? "—" : esc(value);
}

function renderTable(headers, rows) {
  if (!rows.length) return '<p class="report-empty">No data available for this section.</p>';
  return `<table class="report-mini-table"><thead><tr>${headers.map((header) => `<th>${esc(header)}</th>`).join("")}</tr></thead><tbody>${rows.map((row) => `<tr>${row.map((cell) => `<td>${formatKnown(cell)}</td>`).join("")}</tr>`).join("")}</tbody></table>`;
}

function renderNoData(reason) {
  return `<div class="report-empty"><b>No data available</b><p>${esc(reason || "No reason was provided.")}</p></div>`;
}

function renderSnapshotSection(key, snapshot) {
  const status = snapshot.sectionStatus?.[key];
  if (!status?.available) return renderNoData(status?.reason);
  const summary = snapshot.summary;

  if (key === "executiveSummary") {
    return `<p>This snapshot covers <b>${summary.incidentCount}</b> recorded incidents for ${esc(snapshot.area.name)}. Reported damage: <b>${formatMoney(summary.totalDamagePhp)}</b>; reported casualties: <b>${formatKnown(summary.totalCasualties)}</b>.</p><p>Unknown values are shown as unknown and are not counted as zero.</p>`;
  }
  if (key === "cityRisk") {
    const risk = snapshot.cityRisk;
    const selected = risk.selectedArea;
    return `<div class="report-stat-box"><div><b>${selected ? `${esc(selected.barangay)} baseline risk index` : "Average baseline risk index"}</b><strong>${selected ? formatKnown(selected.riskIndex) : formatKnown(risk.averageRiskIndex)}</strong></div><div><b>Computed barangays</b><strong>${risk.scoredBarangayCount}/${risk.barangayCount}</strong></div></div><p>${esc(risk.basis)}</p>`;
  }
  if (key === "highRiskAreas") {
    return `${renderTable(["Barangay", "Risk index", "Incidents"], snapshot.highRiskAreas.items.map((item) => [item.barangay, Number(item.riskIndex).toFixed(2), item.incidentCount]))}<p>${esc(snapshot.highRiskAreas.basis)}</p>`;
  }
  if (key === "incidentHistory") {
    return renderTable(
      ["Incident", "Date (Manila)", "Barangay", "Injured", "Fatalities", "Damage PHP"],
      snapshot.incidentHistory.items.map((item) => [
        item.incidentId,
        item.date,
        item.barangay,
        item.injured,
        item.fatalities,
        item.damagePhp == null ? null : formatMoney(item.damagePhp),
      ]),
    );
  }
  if (key === "trends") {
    return renderTable(
      ["Month", "Incidents", "Damage PHP", "Casualties"],
      snapshot.trends.byMonth.map((item) => [
        item.month,
        item.incidentCount,
        item.damagePhp == null ? null : formatMoney(item.damagePhp),
        item.casualties,
      ]),
    );
  }
  return renderNoData("This section is not backed by stored report data.");
}

function renderSnapshot(snapshot) {
  if (!snapshot) {
    return '<div class="report-empty"><b>Snapshot not generated</b><p>Generate and save a report snapshot to preview the same data that will be stored in its PDF.</p></div>';
  }
  const sectionHtml = snapshot.settings.sections.map((key) => {
    const label = sections.find(([sectionKey]) => sectionKey === key)?.[1] || key;
    return `<article class="report-page report-section-page"><header class="report-paper-brand"><span class="report-logo"><img src="assets/img/logo.png" alt="SigaTacloban" width="28"></span><strong>BUREAU OF FIRE PROTECTION</strong></header><section class="report-section-content"><h2>${esc(label)}</h2>${renderSnapshotSection(key, snapshot)}</section><footer>Risk estimates are decision-support information, not predictions.</footer></article>`;
  }).join("");
  const riskValue = snapshot.cityRisk.selectedArea?.riskIndex ?? snapshot.cityRisk.averageRiskIndex;
  const mockNote = snapshot.summary.includesMockFields
    ? `<p class="report-data-note">Data note: ${snapshot.summary.mockIncidentCount} included incident records contain fields marked as mock.</p>`
    : "";
  return `<article class="report-page report-cover-page"><div class="report-paper-brand"><span class="report-logo"><img src="assets/img/logo.png" alt="SigaTacloban" width="34"></span><strong>BUREAU OF FIRE PROTECTION</strong></div><div class="report-cover-content"><span class="report-eyebrow">FIRE RISK REPORT · ASIA/MANILA</span><h2>${esc(snapshot.title)}</h2><p>${esc(snapshot.window.label)}</p><p>${esc(snapshot.area.name)}</p><div class="cover-risk-box${riskValue == null ? " cover-risk-no-data" : ""}"><strong>${formatKnown(riskValue)}${riskValue == null ? "" : "<small>/100</small>"}</strong><span><b>Baseline risk index</b><small>${esc(snapshot.cityRisk.selectedArea ? `${snapshot.cityRisk.selectedArea.incidentCount} incidents` : snapshot.cityRisk.basis)}</small></span></div><div class="report-stat-box"><div><b>Incidents</b><strong>${snapshot.summary.incidentCount}</strong></div><div><b>Damage</b><strong>${formatMoney(snapshot.summary.totalDamagePhp)}</strong></div><div><b>Casualties</b><strong>${formatKnown(snapshot.summary.totalCasualties)}</strong></div></div><small>Generated ${esc(formatGeneratedAt(snapshot.generatedAt))}</small></div><footer>Prepared for BFP Tacloban City · SigaTacloban decision support</footer></article>${sectionHtml}${mockNote}`;
}

export async function mount(main, user) {
  ensureStyles();
  main.innerHTML = '<div class="phase4-page phase4-loading"><div class="skeleton phase4-title-skeleton"></div><div class="reports-skeleton"><div class="skeleton"></div><div class="skeleton"></div></div><div class="skeleton reports-past-skeleton"></div></div>';
  const retry = () => mount(main, user);
  try {
    const [past, risk, barangays] = await Promise.all([listReports(), fetchRiskAreas(), fetchBarangays()]);
    render(main, user, { past, risk, barangays });
  } catch (error) {
    main.innerHTML = '<div class="phase4-page"><div class="query-error" role="alert"><b>Report data could not be loaded.</b><button class="button button-primary">Retry</button></div></div>';
    main.querySelector("button").addEventListener("click", retry);
  }
}

function render(main, user, data) {
  const queryArea = new URLSearchParams(location.search).get("area") ?? "";
  const state = {
    settings: defaultSettings(queryArea),
    datePreset: "lastFullMonth",
    currentReport: null,
    dirty: true,
    generating: false,
    downloading: false,
    menuReport: null,
  };

  const setDirty = () => {
    state.dirty = true;
    const status = main.querySelector(".snapshot-status");
    if (status) status.textContent = "Settings changed. Generate a new snapshot to update the preview and stored PDF.";
  };

  const paint = () => {
    const snapshot = state.currentReport?.snapshot ?? null;
    const reportList = data.past.length
      ? data.past.map((report) => `<article class="past-report-row" data-report="${esc(report.id)}"><span>${iconSvg("file", 15)}</span><div><b>${esc(report.title)}</b><small>PDF · ${esc(report.sizeLabel || "—")} · Generated by ${esc(report.generatedBy || "BFP User")}</small></div><time>${formatReportDate(report.generatedAt)}</time><button aria-label="Download ${esc(report.title)}" data-download="${esc(report.id)}">${iconSvg("download", 13)}</button><div class="past-report-menu"><button aria-label="More actions for ${esc(report.title)}" data-menu="${esc(report.id)}">⋯</button>${state.menuReport === report.id ? `<div><button data-preview="${esc(report.id)}">Preview saved snapshot</button><button data-duplicate="${esc(report.id)}">Duplicate settings</button><button class="danger" data-delete="${esc(report.id)}">Delete</button></div>` : ""}</div></article>`).join("")
      : '<p class="empty-list-state">No past reports yet.</p>';

    main.innerHTML = `<div class="phase4-page reports-page"><header class="phase4-heading"><div><span class="eyebrow">DECISION SUPPORT</span><h1>Reports</h1><p>Build and export a saved snapshot of Tacloban fire-risk data.</p></div><button class="button button-primary new-report">${iconSvg("plus", 14)}New report</button></header><div class="report-workspace">
      <section class="card report-builder-card"><span class="eyebrow">CONFIGURE YOUR DOCUMENT</span><h2>Report builder</h2><label class="builder-label">Report title<input aria-label="Report title" value="${esc(state.settings.title)}"></label>
       <div class="builder-select-row"><label class="builder-label">Date range<select aria-label="Date range" class="date-range"><option value="lastFullMonth"${state.datePreset === "lastFullMonth" ? " selected" : ""}>Last full month</option><option value="last30"${state.datePreset === "last30" ? " selected" : ""}>Last 30 days</option><option value="ytd"${state.datePreset === "ytd" ? " selected" : ""}>Year to date</option><option value="custom"${state.datePreset === "custom" ? " selected" : ""}>Custom range</option></select></label><label class="builder-label">Area<select aria-label="Report area" class="report-area"><option value="">All barangays</option>${data.barangays.map((area) => `<option value="${esc(area.id)}"${String(area.id) === String(state.settings.areaId) ? " selected" : ""}>${esc(area.name)}</option>`).join("")}</select></label></div>
       ${state.datePreset === "custom" ? `<div class="builder-select-row custom-date-range"><label class="builder-label">Start date<input type="date" aria-label="Start date" value="${esc(state.settings.dateStart)}"></label><label class="builder-label">End date<input type="date" aria-label="End date" value="${esc(state.settings.dateEnd)}"></label></div>` : ""}
       <span class="builder-section-label">Include sections</span><div class="report-section-checks">${sections.map(([key, label]) => `<label><input type="checkbox" data-section="${key}"${state.settings.sections.includes(key) ? " checked" : ""}><span class="custom-check">✓</span>${label}</label>`).join("")}</div><button class="button button-primary update-preview-button"${state.generating ? " disabled" : ""}>${state.generating ? "Generating snapshot…" : `${iconSvg("refresh", 14)}Generate & save snapshot`}</button></section>
      <section class="report-preview-panel" aria-label="Saved report snapshot preview"><header><div><b>Snapshot preview</b><small>A4 · saved data snapshot</small></div><button class="button button-primary export-pdf"${state.generating || state.downloading ? " disabled" : ""}>${state.downloading ? "Preparing download…" : "Download PDF"}</button></header><p class="snapshot-status">${state.dirty ? "Generate a snapshot to preview and download the saved report." : snapshot ? `Preview from saved snapshot · generated ${formatGeneratedAt(snapshot.generatedAt)}` : "This legacy report has no stored snapshot."}</p>${state.generating ? '<div class="preview-loading"><div class="skeleton"></div><div class="skeleton"></div></div>' : `<div class="report-pages-scroll">${renderSnapshot(snapshot)}</div>`}</section></div>
      <section class="card past-reports-card"><span class="eyebrow">RECENTLY GENERATED</span><h2>Past reports</h2><div class="past-report-list">${reportList}</div></section></div>`;

    main.querySelector(".new-report").addEventListener("click", () => {
      state.settings = defaultSettings(queryArea);
      state.datePreset = "lastFullMonth";
      state.currentReport = null;
      state.dirty = true;
      state.menuReport = null;
      paint();
    });
    main.querySelector('[aria-label="Report title"]').addEventListener("input", (event) => {
      state.settings.title = event.target.value;
      setDirty();
    });
    main.querySelector(".report-area").addEventListener("change", (event) => {
      state.settings.areaId = event.target.value;
      setDirty();
      paint();
    });
    main.querySelector(".date-range").addEventListener("change", (event) => {
      state.datePreset = event.target.value;
      if (state.datePreset === "lastFullMonth") {
        [state.settings.dateStart, state.settings.dateEnd] = lastFullMonthRange();
      } else if (state.datePreset === "last30") {
        state.settings.dateEnd = formatDateInManila();
        state.settings.dateStart = addDaysInManila(new Date(), -29);
      } else if (state.datePreset === "ytd") {
        state.settings.dateStart = `${yearInManila()}-01-01`;
        state.settings.dateEnd = formatDateInManila();
      }
      setDirty();
      paint();
    });
    main.querySelectorAll(".custom-date-range input").forEach((input) => {
      input.addEventListener("change", (event) => {
        if (event.target.getAttribute("aria-label") === "Start date") state.settings.dateStart = event.target.value;
        else state.settings.dateEnd = event.target.value;
        setDirty();
      });
    });
    main.querySelectorAll("[data-section]").forEach((input) => {
      input.addEventListener("change", () => {
        state.settings.sections = input.checked
          ? [...new Set([...state.settings.sections, input.dataset.section])]
          : state.settings.sections.filter((item) => item !== input.dataset.section);
        setDirty();
        paint();
      });
    });
    main.querySelector(".update-preview-button").addEventListener("click", () => {
      void saveReportSnapshot(main, user, data, state, paint, false);
    });
    main.querySelector(".export-pdf").addEventListener("click", () => {
      void saveReportSnapshot(main, user, data, state, paint, true);
    });
    main.querySelectorAll("[data-menu]").forEach((button) => {
      button.addEventListener("click", () => {
        state.menuReport = state.menuReport === button.dataset.menu ? null : button.dataset.menu;
        paint();
      });
    });
    main.querySelectorAll("[data-preview]").forEach((button) => {
      button.addEventListener("click", () => {
        void previewPastReport(main, button.dataset.preview, state, paint);
      });
    });
    main.querySelectorAll("[data-duplicate]").forEach((button) => {
      button.addEventListener("click", () => {
        const report = data.past.find((item) => item.id === button.dataset.duplicate);
        if (!report?.settings) return;
        state.settings = { ...report.settings, sections: [...report.settings.sections] };
        state.datePreset = "custom";
        state.currentReport = null;
        state.dirty = true;
        state.menuReport = null;
        paint();
      });
    });
    main.querySelectorAll("[data-delete]").forEach((button) => {
      button.addEventListener("click", () => {
        const report = data.past.find((item) => item.id === button.dataset.delete);
        if (report) confirmDelete(main, data, report, state, paint);
      });
    });
    main.querySelectorAll("[data-download]").forEach((button) => {
      button.addEventListener("click", () => {
        void downloadPast(main, data.past.find((item) => item.id === button.dataset.download));
      });
    });
  };

  paint();
}

async function saveReportSnapshot(main, user, data, state, paint, download) {
  if (!state.dirty && state.currentReport) {
    if (download) {
      state.downloading = true;
      paint();
      try {
        await downloadReportPdf(state.currentReport);
        main.dispatchEvent(new CustomEvent("app:toast", {
          bubbles: true,
          detail: { message: "Saved report PDF downloaded.", type: "success" },
        }));
      } catch (error) {
        main.dispatchEvent(new CustomEvent("app:toast", {
          bubbles: true,
          detail: { message: error.message || "PDF download failed. Please try again.", type: "error" },
        }));
      } finally {
        state.downloading = false;
        paint();
      }
    }
    return;
  }
  state.generating = true;
  paint();
  let report;
  try {
    report = await createReport(
      { ...state.settings, sections: [...state.settings.sections] },
      user?.name ?? "BFP User",
    );
    state.currentReport = report;
    state.dirty = false;
  } catch (error) {
    console.error("Report snapshot generation failed.", error);
    main.dispatchEvent(new CustomEvent("app:toast", {
      bubbles: true,
      detail: { message: error.message || "Report snapshot could not be generated.", type: "error" },
    }));
    return;
  } finally {
    state.generating = false;
    paint();
  }

  try {
    const updated = await listReports();
    data.past.splice(0, data.past.length, ...updated);
  } catch (error) {
    console.error("Past reports could not be refreshed after saving.", error);
    main.dispatchEvent(new CustomEvent("app:toast", {
      bubbles: true,
      detail: { message: "Report was saved, but the past-report list could not be refreshed.", type: "error" },
    }));
  }

  if (download) {
    state.downloading = true;
    paint();
    try {
      await downloadReportPdf(report);
      main.dispatchEvent(new CustomEvent("app:toast", {
        bubbles: true,
        detail: { message: "Saved report PDF downloaded.", type: "success" },
      }));
    } catch (error) {
      main.dispatchEvent(new CustomEvent("app:toast", {
        bubbles: true,
        detail: { message: `Report was saved, but PDF download failed: ${error.message || "Please try again."}`, type: "error" },
      }));
    } finally {
      state.downloading = false;
      paint();
    }
  } else {
    paint();
    main.dispatchEvent(new CustomEvent("app:toast", {
      bubbles: true,
      detail: { message: "Report snapshot saved.", type: "success" },
    }));
  }
}

async function previewPastReport(main, id, state, paint) {
  try {
    const report = await getReport(id);
    state.currentReport = report;
    state.settings = { ...report.settings, sections: [...report.settings.sections] };
    state.datePreset = "custom";
    state.dirty = false;
    state.menuReport = null;
    paint();
  } catch (error) {
    main.dispatchEvent(new CustomEvent("app:toast", {
      bubbles: true,
      detail: { message: error.message || "Saved report could not be loaded.", type: "error" },
    }));
  }
}

async function downloadSavedReport(main, report) {
  try {
    await downloadReportPdf(report);
  } catch (error) {
    main.dispatchEvent(new CustomEvent("app:toast", {
      bubbles: true,
      detail: { message: error.message || "PDF download failed. Please try again.", type: "error" },
    }));
  }
}

async function downloadPast(main, report) {
  if (report) await downloadSavedReport(main, report);
}

function confirmDelete(main, data, report, state, paint) {
  const content = document.createElement("p");
  content.textContent = `Delete ${report.title} and its stored PDF?`;
  openOverlay({
    title: "Delete past report?",
    content,
    kind: "confirm",
    confirmLabel: "Delete report",
    onConfirm: async () => {
      try {
        await deleteReport(report.id);
        data.past.splice(data.past.indexOf(report), 1);
        if (state.currentReport?.id === report.id) {
          state.currentReport = null;
          state.dirty = true;
        }
        state.menuReport = null;
        paint();
        main.dispatchEvent(new CustomEvent("app:toast", {
          bubbles: true,
          detail: { message: "Past report and stored PDF deleted.", type: "success" },
        }));
      } catch (error) {
        main.dispatchEvent(new CustomEvent("app:toast", {
          bubbles: true,
          detail: { message: error.message || "Past report could not be deleted.", type: "error" },
        }));
      }
    },
  });
}
