import { fetchRiskAreas } from "../api/risk.js?v=2026-12-15-10-40";
import { fetchIncidents } from "../api/incidents.js?v=2026-12-15-10-40";
import { fetchDashboardStats } from "../api/stats.js?v=2026-12-15-10-40";
import { fetchWeather } from "../api/weather.js?v=2026-12-15-10-40";
import { createMap } from "../maps/map-view.js?v=2026-12-15-10-40";
import { addMapLayers } from "../maps/layers.js?v=2026-12-15-10-40";
import { loadChartJs, chartColors, chartBaseOptions, chartGradient, describeChart } from "../charts/theme.js?v=2026-12-15-10-40";
import { renderGauge } from "../ui/gauge.js?v=2026-12-15-10-40";
import { createWeatherStat } from "../ui/weather-stat.js?v=2026-12-15-10-40";
import { createEmptyState } from "../ui/empty-state.js?v=2026-12-15-10-40";
import { iconSvg, weatherIconSvg } from "../ui/icons.js?v=2026-12-15-10-40";
import { escapeHtml } from "../utils/dom.js?v=2026-12-15-10-40";
import { formatDisplayDate as formatSharedDisplayDate } from "../utils/date.js?v=2026-12-15-10-40";
import { canAccessRoute } from "../core/permissions.js?v=2026-12-15-10-40";

const styles = ["phase3-pages.css", "dashboard.css", "dashboard-responsive.css", "layout-overrides.css"];
let monthlyChart;
let monthlyChartFocusCleanup;

const riskLabels = Object.freeze({ low: "Low", moderate: "Moderate", high: "High", veryhigh: "Very high" });
const fullCurrencyFormat = new Intl.NumberFormat("en-PH", { style: "currency", currency: "PHP", maximumFractionDigits: 0 });
const incidentsDamageFormat = new Intl.NumberFormat("en-PH", { style: "currency", currency: "PHP", maximumFractionDigits: 2 });
const compactCurrencyFormat = new Intl.NumberFormat("en-PH", {
  style: "currency",
  currency: "PHP",
  notation: "compact",
  maximumFractionDigits: 1,
});

function formatRiskLevel(value) {
  const raw = String(value ?? "").trim();
  const key = raw.toLowerCase().replace(/[\s_-]+/g, "");
  const label = Object.prototype.hasOwnProperty.call(riskLabels, key) ? riskLabels[key] : "";
  return {
    key: label ? key : "unknown",
    label: label || raw || "Unknown",
  };
}

function formatCurrency(value) {
  if (value == null || value === "") return { display: "—", full: "" };
  const amount = Number(value);
  if (!Number.isFinite(amount)) return { display: "—", full: "" };
  const full = fullCurrencyFormat.format(amount);
  return {
    display: Math.abs(amount) >= 1_000_000 ? compactCurrencyFormat.format(amount) : full,
    full,
  };
}

function formatDashboardDamage(value) {
  if (value == null || value === "") return { display: "—", full: "" };
  const amount = Number(value);
  if (!Number.isFinite(amount)) return { display: "—", full: "" };
  const full = incidentsDamageFormat.format(amount);
  return { display: full, full };
}

function incidentTimestamp(incident) {
  const date = String(incident?.date || "");
  const time = String(incident?.time || "00:00");
  if (/^\d{4}-\d{2}-\d{2}$/.test(date)) {
    return Date.parse(`${date}T${time}:00+08:00`);
  }
  const raw = incident?.incident_datetime_utc || incident?.incident_datetime || incident?.occurredAt || incident?.createdAt;
  return raw ? new Date(raw).getTime() : Number.NaN;
}

function formatIncidentDate(incident) {
  const timestamp = incidentTimestamp(incident);
  return Number.isFinite(timestamp) ? formatSharedDisplayDate(timestamp, true) : "Date unavailable";
}

function formatWeatherTimestamp(value) {
  const timestamp = value == null || value === "" ? Number.NaN : new Date(value).getTime();
  return Number.isFinite(timestamp) ? formatSharedDisplayDate(timestamp, true) : "Timestamp unavailable";
}

function formatBarangayName(value) {
  const name = String(value ?? "").trim();
  if (!name) return "";
  return `Brgy. ${name.replace(/^(?:brgy|barangay)\.?\s*/i, "").trim()}`;
}

function severityPresentation(incident) {
  const presentation = formatRiskLevel(incident?.severity || incident?.severityLabel);
  return { className: `risk-${presentation.key}`, label: presentation.label };
}

function dashboardQualityMessage(stats) {
  if (!stats.includes_mock_fields) return "";
  return stats.note || "Some incident fields are mock data and are not verified observations.";
}

function riskPresentationForScore(score) {
  if (!Number.isFinite(score)) return { key: "unknown", label: "Unknown" };
  if (score < 40) return { key: "low", label: "Low" };
  if (score < 60) return { key: "moderate", label: "Moderate" };
  if (score < 80) return { key: "high", label: "High" };
  return { key: "veryhigh", label: "Very high" };
}

async function ensureStyles() {
  const pending = [];
  for (const file of styles) {
    const id = `phase3-${file}`;
    let link = document.getElementById(id);
    if (link?.sheet) continue;
    if (!link) {
      link = document.createElement("link");
      link.id = id;
      link.rel = "stylesheet";
      link.href = file === "dashboard.css"
        ? `assets/css/${file}?v=2026-12-15-10-40`
        : `assets/css/${file}?v=2026-12-15-10-40`;
    }
    const loaded = new Promise((resolve, reject) => {
      link.addEventListener("load", resolve, { once: true });
      link.addEventListener("error", () => reject(new Error(`Unable to load Dashboard stylesheet: ${file}`)), { once: true });
    });
    pending.push(loaded);
    if (!link.isConnected) document.head.append(link);
  }
  await Promise.all(pending);
}

function firstName(name) { return String(name || "Chief").split(" ")[0]; }
function greeting(hour) { return hour < 12 ? "Good morning" : hour < 18 ? "Good afternoon" : "Good evening"; }

function renderError(main, retry, error, user) {
  const reason = error?.message == null ? "The request failed." : String(error.message);
  const incidentsHref = canAccessRoute(user?.role, "/incidents")
    ? '<a href="incidents.html" aria-label="View all incidents">View all</a>'
    : "";
  const errorAlert = (title) => `<div class="dashboard-card-error" role="alert"><span aria-hidden="true">${iconSvg("info", 16)}</span><div><b>${title}</b><small>${escapeHtml(reason)}</small></div></div>`;
  main.innerHTML = `<div class="dashboard-content"><div class="dashboard-lower-grid dashboard-bottom-row">
    <section class="surface-card recent-incidents-card dashboard-bottom-card">
      <div class="panel-heading dashboard-bottom-heading"><div><h2>Latest activity</h2><p class="dashboard-panel-subtitle">Recent incidents</p></div>${incidentsHref}</div>
      ${errorAlert("Latest activity could not be loaded.")}
      <button type="button" class="button button-secondary dashboard-error-retry">Retry</button>
    </section>
    <section class="surface-card top-risk-card dashboard-bottom-card">
      <div class="panel-heading dashboard-bottom-heading"><div><h2>Computed risk index</h2><p class="dashboard-panel-subtitle">Barangay ranking</p></div><a href="risk-map.html" aria-label="View risk map">View map ${iconSvg("arrow", 11)}</a></div>
      ${errorAlert("Risk ranking could not be loaded.")}
    </section>
  </div></div>`;
  main.querySelector(".dashboard-error-retry").addEventListener("click", retry);
}

export async function mount(main, user) {
  await ensureStyles();
  const rankedSkeletonRows = Array.from({ length: 5 }, () => `<li><div class="dashboard-ranked-row dashboard-ranked-skeleton" aria-hidden="true"><span class="dashboard-skeleton-leading skeleton"></span><span class="dashboard-skeleton-copy"><i class="skeleton"></i><i class="skeleton"></i></span><i class="dashboard-skeleton-pill skeleton"></i><i class="dashboard-skeleton-value skeleton"></i></div></li>`).join("");
  main.innerHTML = `<div class="dashboard-skeleton"><div class="skeleton skeleton-title"></div><div class="skeleton-kpis">${Array.from({ length: 4 }, () => '<div class="skeleton"></div>').join("")}</div><div class="skeleton-row">${Array.from({ length: 2 }, () => '<div class="skeleton"></div>').join("")}</div><div class="dashboard-lower-grid dashboard-bottom-row">
    <section class="surface-card recent-incidents-card dashboard-bottom-card" aria-label="Loading latest activity"><div class="dashboard-skeleton-heading"><i class="skeleton"></i><i class="skeleton"></i></div><ul class="dashboard-ranked-list">${rankedSkeletonRows}</ul></section>
    <section class="surface-card top-risk-card dashboard-bottom-card" aria-label="Loading computed risk index"><div class="dashboard-skeleton-heading"><i class="skeleton"></i><i class="skeleton"></i></div><ul class="dashboard-ranked-list">${rankedSkeletonRows}</ul></section>
  </div><div class="skeleton skeleton-map"></div></div>`;
  let requests;
  const load = async () => {
    try {
      requests = await Promise.all([
        fetchRiskAreas(),
        fetchIncidents(),
        fetchWeather().catch((error) => {
          console.error("Dashboard weather is unavailable.", error);
          return null;
        }),
        fetchDashboardStats(),
      ]);
      render(main, user, requests);
    } catch (error) {
      console.error("Unable to load dashboard data.", error);
      renderError(main, load, error, user);
    }
  };
  await load();
}

function render(main, user, [areas, incidents, weather, stats]) {
  const canCreateReports = canAccessRoute(user?.role, "/reports");
  const canViewIncidents = canAccessRoute(user?.role, "/incidents");
  const ranked = areas.filter((area) => area.score != null).sort((a, b) => b.score - a.score);
  const today = formatSharedDisplayDate(Date.now());
  const highRiskCount = ranked.filter((area) => area.score >= 60).length;
  const monthly = stats.monthly_incidents ?? [];
  const recentIncidents = [...incidents]
    .sort((a, b) => {
      const first = incidentTimestamp(a);
      const second = incidentTimestamp(b);
      return (Number.isFinite(second) ? second : 0) - (Number.isFinite(first) ? first : 0);
    })
    .slice(0, 5);
  const count = (value) => value == null ? "—" : String(value);
  const damage = formatDashboardDamage(stats.total_damage_php);
  const metrics = [
    ["incidents", "Total incidents", count(stats.total_incidents), "Selected time window", "neutral"],
    ["damage", "Total damage", damage.display, "Reported property damage", "neutral"],
    ["casualties", "Total casualties", count(stats.total_casualties), "Injuries and fatalities", "danger"],
    ["areas", "High-risk areas", count(highRiskCount), "Computed risk index ≥ 60", "danger"],
  ];
  const hour = Number(new Intl.DateTimeFormat("en-PH", { timeZone: "Asia/Manila", hour: "numeric", hourCycle: "h23" }).format(new Date()));
  main.innerHTML = `<div class="dashboard-content">
    <header class="phase3-heading dashboard-heading"><div><span class="eyebrow">${today}</span><h1>${greeting(hour)}, ${escapeHtml(firstName(user?.name))}</h1></div>${canCreateReports?`<a class="button button-secondary create-report-button" href="reports.html">${iconSvg("file", 15)}Create report</a>`:""}</header>
    <div class="dashboard-kpis">${metrics.map(([key, label, value, detail]) => `<article data-metric="${key}" class="surface-card stat-card trend-kpi trend-bad"><small>${escapeHtml(label)}</small><strong data-value>${escapeHtml(value)}</strong><span>${escapeHtml(detail)}</span></article>`).join("")}</div>
    <div class="dashboard-middle-grid">
      <section class="surface-card city-risk-card"><div class="risk-title-row chart-card-heading"><div><span class="eyebrow">RISK ESTIMATE · NEXT 24 HOURS</span><h2>Overall city risk</h2></div></div><div class="gauge-slot"></div></section>
      <section class="surface-card dashboard-weather"><div class="dashboard-card-heading weather-card-heading chart-card-heading"><div><span class="eyebrow">CURRENT CONDITIONS</span><h2>Current weather</h2></div></div><div class="weather-meta"><small>${escapeHtml(weather?.source || "Open-Meteo")}</small><time>${weather?.fetchedAt ? escapeHtml(formatWeatherTimestamp(weather.fetchedAt)) : "Timestamp unavailable"}</time></div>${weather?.stale ? '<p class="weather-stale-badge">Stale — using the last cached reading</p>' : ""}<div class="weather-conditions"><div class="weather-primary"><span class="weather-sun-icon">${weatherIconSvg(weather?.weatherCode ?? weather?.weather_code)}</span><div class="weather-current"><strong>${weather ? `${escapeHtml(weather.temperatureC)}°C` : "—"}</strong><b>${weather ? escapeHtml(weather.condition) : "Weather unavailable"}</b><small>Feels like ${weather ? `${escapeHtml(weather.feelsLikeC)}°C` : "—"}</small></div></div></div><div class="weather-metrics"></div></section>
      <section class="surface-card monthly-card"><div class="dashboard-card-heading monthly-heading chart-card-heading"><div><span class="eyebrow">INCIDENT FREQUENCY</span><h2>Monthly incidents</h2></div><label class="period-select year-select"><span class="sr-only">Incident frequency period</span><select class="dashboard-year" aria-label="Incident frequency period">${yearOptions("last12", stats.available_years)}</select></label></div><div class="monthly-chart"><canvas tabindex="0" aria-label="Monthly incidents" role="img"></canvas><p class="dashboard-monthly-zero" aria-live="polite" hidden>No incidents in this period</p><div class="dashboard-chart-focus-tooltip" role="tooltip" hidden></div></div></section>
    </div>
    <div class="dashboard-lower-grid dashboard-bottom-row">
      <section class="surface-card recent-incidents-card dashboard-bottom-card">
        <div class="panel-heading chart-card-heading dashboard-bottom-heading">
          <div><h2>Latest activity</h2><p class="dashboard-panel-subtitle">Recent incidents</p></div>
          ${canViewIncidents ? `<a href="incidents.html" aria-label="View all incidents">View all ${iconSvg("arrow", 11)}</a>` : ""}
        </div>
        ${recentIncidents.length ? `<ul class="recent-incident-list dashboard-ranked-list">${recentIncidents.map((incident) => {
          const severity = severityPresentation(incident);
          const rowTag = canViewIncidents ? "a" : "div";
          const rowHref = canViewIncidents ? ` href="incidents.html?incident=${encodeURIComponent(incident.id)}"` : "";
          const barangay = formatBarangayName(incident.barangay);
          const displayName = barangay || String(incident.class || "Incident");
          const incidentId = incident.id == null || String(incident.id).trim() === "" ? "—" : String(incident.id);
          const accessibleName = `View incident ${displayName}, ${formatIncidentDate(incident)}, ID ${incidentId}`;
          return `<li><${rowTag}${rowHref}${canViewIncidents ? ` aria-label="${escapeHtml(accessibleName)}"` : ""} class="dashboard-ranked-row recent-incident"><span class="recent-incident-icon dashboard-ranked-leading ${severity.className}" aria-hidden="true">${iconSvg("flame", 16)}</span><span class="recent-incident-copy"><b class="ranking-name">${escapeHtml(displayName)}</b><small class="ranking-subtext">${escapeHtml(formatIncidentDate(incident))}</small></span><span class="risk-chip dashboard-severity-pill ${severity.className}" title="${escapeHtml(severity.label)}"><i aria-hidden="true"></i><span>${escapeHtml(severity.label)}</span></span><strong class="dashboard-ranked-value incident-id">${escapeHtml(incidentId)}</strong></${rowTag}></li>`;
        }).join("")}</ul>` : '<div class="dashboard-recent-empty"></div>'}
      </section>
      <section class="surface-card top-risk-card dashboard-bottom-card">
        <div class="panel-heading chart-card-heading dashboard-bottom-heading">
          <div><h2>Computed risk index</h2><p class="dashboard-panel-subtitle">Barangay ranking</p></div>
          <a href="risk-map.html" aria-label="View risk map">View map ${iconSvg("arrow", 11)}</a>
        </div>
        ${ranked.length ? `<ol class="top-risk-list dashboard-ranked-list">${ranked.slice(0, 5).map((area, index) => {
          const rowRisk = riskPresentationForScore(Number(area.score));
          const score = Number(area.score);
          const scoreLabel = Number.isFinite(score) ? score.toFixed(2) : "—";
          const incidentCount = Number(area.incidentCount);
          const incidentLabel = Number.isFinite(incidentCount) ? `${incidentCount} ${incidentCount === 1 ? "incident" : "incidents"}` : "Incident count unavailable";
          const window = area.analysisWindow?.start_year != null && area.analysisWindow?.end_year != null ? `${area.analysisWindow.start_year}–${area.analysisWindow.end_year}` : "";
          const barangay = formatBarangayName(area.name) || String(area.name ?? "");
          return `<li><a class="dashboard-ranked-row top-risk-row" href="risk-map.html?area=${encodeURIComponent(area.id)}" aria-label="View risk map for ${escapeHtml(barangay)}"><span class="risk-rank dashboard-ranked-leading">${index + 1}</span><span class="risk-name"><b class="ranking-name">${escapeHtml(barangay)}</b><small class="ranking-subtext">${escapeHtml(incidentLabel)}${window ? ` · ${escapeHtml(window)}` : ""}</small></span><span class="risk-chip dashboard-severity-pill risk-${rowRisk.key}"><i aria-hidden="true"></i><span>${escapeHtml(rowRisk.label)}</span></span><strong class="dashboard-ranked-value risk-score ranking-score risk-${rowRisk.key}">${scoreLabel}</strong></a></li>`;
        }).join("")}</ol>` : '<div class="dashboard-top-risk-empty"></div>'}
      </section>
    </div>
    <section class="surface-card risk-overview-card"><div class="panel-heading chart-card-heading"><div><span class="eyebrow">RISK MAP · TACLOBAN CITY</span><h2>Risk overview</h2></div><a class="button button-secondary dashboard-open-map" href="risk-map.html">${iconSvg("map", 12)}Open map</a></div><div class="mini-map-frame"><div class="dashboard-mini-map"></div><div class="dashboard-map-legend" aria-label="Risk level legend"><span><i class="risk-low"></i>Low</span><span><i class="risk-moderate"></i>Moderate</span><span><i class="risk-high"></i>High</span><span><i class="risk-veryhigh"></i>Very high</span></div></div></section>
    ${stats.includes_mock_fields ? `<aside class="dashboard-quality-note" aria-label="Dashboard data quality">${iconSvg("info", 16)}<p>${escapeHtml(dashboardQualityMessage(stats))}</p></aside>` : ""}
  </div>`;
  main.querySelector(".dashboard-top-risk-empty")?.replaceWith(createEmptyState("No barangays to rank", "Highest-risk areas appear when risk data is available.", "map"));
  main.querySelector(".dashboard-recent-empty")?.replaceWith(createEmptyState("No recent incidents", "New incidents will appear here when available.", "activity"));
  if (Number.isFinite(Number(ranked[0]?.score)) && Number(ranked[0].score) >= 0 && Number(ranked[0].score) <= 100) {
    const score = Number(ranked[0].score);
    const risk = riskPresentationForScore(score);
    const riskWarning = document.createElement("div");
    riskWarning.className = `risk-warning risk-warning-${risk.key}`;
    const copy = document.createElement("span");
    const title = document.createElement("b");
    const detail = document.createElement("small");
    title.textContent = `${risk.label} fire risk · next 24h.`;
    detail.textContent = `Current outlook: ${score}/100.`;
    copy.append(title, detail);
    riskWarning.append(document.createRange().createContextualFragment(iconSvg("flame", 15)), copy);
    main.querySelector(".city-risk-card").append(riskWarning);
  }
  renderGauge(main.querySelector(".gauge-slot"), ranked[0]?.score ?? null);
  const gaugeLabel = main.querySelector(".risk-gauge > small");
  if (gaugeLabel) {
    gaugeLabel.textContent = formatRiskLevel(gaugeLabel.textContent).label;
  }
  const metricElements = main.querySelector(".weather-metrics");
  metricElements.append(
    createWeatherStat({ icon: document.createRange().createContextualFragment(iconSvg("droplets", 20)), value: weather?.humidityPercent ?? null, suffix: "%", label: "Humidity" }),
    createWeatherStat({ icon: document.createRange().createContextualFragment(iconSvg("rain", 20)), value: weather?.precipitationMm ?? weather?.rainfallMm ?? null, suffix: "mm", label: "Precipitation" }),
    createWeatherStat({ icon: document.createRange().createContextualFragment(iconSvg("wind", 20)), value: weather?.windKph ?? null, suffix: "km/h", label: "Wind" }),
  );
  destroyMonthlyChart();
  void renderMonthlyChart(main.querySelector(".monthly-chart canvas"), monthly, "last12");
  main.querySelector(".dashboard-year").addEventListener("change", async (event) => {
    const select = event.currentTarget;
    const selection = select.value;
    select.disabled = true;
    try {
      const next = await fetchDashboardStats(selection === "last12" ? "all" : selection);
      updateDashboardStats(main, next, highRiskCount, selection);
    } catch (error) {
      console.error("Unable to load dashboard year.", error);
      main.dispatchEvent(new CustomEvent("app:toast", { bubbles: true, detail: { message: error.message || "Dashboard data could not be loaded.", type: "error" } }));
    } finally {
      select.disabled = false;
    }
  });
  void renderMap(main.querySelector(".dashboard-mini-map"), areas);
}

function yearOptions(selectedPeriod, availableYears = []) {
  const years = [...new Set(availableYears.map(Number).filter(Number.isInteger))].sort((a, b) => a - b);
  if (selectedPeriod != null && !["all", "last12"].includes(String(selectedPeriod)) && Number.isInteger(Number(selectedPeriod)) && !years.includes(Number(selectedPeriod))) {
    years.push(Number(selectedPeriod));
    years.sort((a, b) => a - b);
  }
  return `<option value="last12"${selectedPeriod === "last12" ? " selected" : ""}>Last 12 months</option><option value="all"${selectedPeriod === "all" ? " selected" : ""}>All time</option>${years.map((year) => `<option value="${year}"${Number(selectedPeriod) === year ? " selected" : ""}>${year}</option>`).join("")}`;
}

function updateDashboardStats(main, stats, highRiskCount, selectedPeriod) {
  const count = (value) => value == null ? "—" : String(value);
  const damage = formatDashboardDamage(stats.total_damage_php);
  const values = {
    incidents: count(stats.total_incidents),
    areas: String(highRiskCount),
    damage: damage.display,
    casualties: count(stats.total_casualties),
  };
  for (const [key, value] of Object.entries(values)) {
    const target = main.querySelector(`[data-metric="${key}"] [data-value]`);
    if (target) {
      target.textContent = value;
      if (key === "damage") {
        if (damage.full) target.title = damage.full;
        else target.removeAttribute("title");
      }
    }
  }
  const qualityMessage = dashboardQualityMessage(stats);
  const qualityNote = main.querySelector(".dashboard-quality-note");
  if (qualityNote && qualityMessage) qualityNote.querySelector("p").textContent = qualityMessage;
  const select = main.querySelector(".dashboard-year");
  select.innerHTML = yearOptions(selectedPeriod, stats.available_years);
  destroyMonthlyChart();
  const points = stats.monthly_incidents ?? [];
  void renderMonthlyChart(main.querySelector(".monthly-chart canvas"), points, selectedPeriod);
}

function monthlyChartData(points, selectedPeriod) {
  const counts = new Map();
  for (const point of points) {
    const year = Number(point.year);
    const month = Number(point.month);
    if (!Number.isInteger(year) || !Number.isInteger(month) || month < 1 || month > 12) continue;
    const count = point.count == null || point.count === "" ? null : Number(point.count);
    counts.set(`${year}-${month}`, Number.isFinite(count) ? count : null);
  }
  const formatLabel = (year, month) => {
    const name = new Intl.DateTimeFormat("en-PH", { month: "short", timeZone: "UTC" })
      .format(new Date(Date.UTC(year, month - 1, 1)));
    return `${name} '${String(year).slice(-2)}`;
  };
  let startYear;
  let startMonth;
  let monthCount;
  const selectedYear = Number(selectedPeriod);
  if (selectedPeriod === "last12") {
    const currentParts = new Intl.DateTimeFormat("en-CA", {
      timeZone: "Asia/Manila", year: "numeric", month: "2-digit",
    }).formatToParts(new Date());
    const currentYear = Number(currentParts.find((part) => part.type === "year")?.value);
    const currentMonth = Number(currentParts.find((part) => part.type === "month")?.value);
    const start = new Date(Date.UTC(currentYear, currentMonth - 1 - 11, 1));
    startYear = start.getUTCFullYear();
    startMonth = start.getUTCMonth() + 1;
    monthCount = 12;
  } else if (Number.isInteger(selectedYear) && selectedYear > 0) {
    startYear = selectedYear;
    startMonth = 1;
    monthCount = 12;
  } else {
    const keys = [...counts.keys()].map((key) => key.split("-").map(Number));
    if (!keys.length) return [];
    keys.sort((a, b) => a[0] - b[0] || a[1] - b[1]);
    startYear = keys[0][0];
    startMonth = keys[0][1];
    const last = keys[keys.length - 1];
    monthCount = (last[0] - startYear) * 12 + last[1] - startMonth + 1;
  }
  return Array.from({ length: monthCount }, (_, index) => {
    const date = new Date(Date.UTC(startYear, startMonth - 1 + index, 1));
    const year = date.getUTCFullYear();
    const month = date.getUTCMonth() + 1;
    const key = `${year}-${month}`;
    return { label: formatLabel(year, month), count: counts.has(key) ? counts.get(key) : 0 };
  });
}

async function renderMonthlyChart(canvas, points, selectedPeriod) {
  const Chart = await loadChartJs();
  const current = monthlyChartData(points, selectedPeriod);
  const noIncidents = current.length === 0 || current.every((point) => point.count === 0);
  const chartPoints = current.length ? current : [{ label: "", count: 0 }, { label: "", count: 0 }];
  const summary = current.length
    ? current.map((point) => `${point.label}: ${point.count == null ? "unknown" : point.count} incidents`).join("; ")
    : "No monthly incident data is available.";
  describeChart(canvas, "Monthly incidents by month", summary);
  const emptyMessage = canvas.parentElement.querySelector(".dashboard-monthly-zero");
  if (!emptyMessage) throw new Error("Dashboard monthly chart empty-state element is missing.");
  emptyMessage.hidden = !noIncidents;
  const options = {
    ...chartBaseOptions,
    interaction: { mode: "index", intersect: false },
    plugins: {
      ...chartBaseOptions.plugins,
      legend: { display: false },
      tooltip: {
        ...chartBaseOptions.plugins.tooltip,
        mode: "index",
        intersect: false,
        enabled: current.length > 0,
        titleFont: { ...chartBaseOptions.plugins.tooltip.titleFont, size: 12 },
        bodyFont: { ...chartBaseOptions.plugins.tooltip.bodyFont, size: 12 },
      },
    },
    scales: {
      ...chartBaseOptions.scales,
      y: {
        ...chartBaseOptions.scales.y,
        beginAtZero: true,
        grid: { ...chartBaseOptions.scales.y.grid, borderDash: [3, 4] },
        ticks: {
          ...chartBaseOptions.scales.y.ticks,
          precision: 0,
          stepSize: 1,
          callback: (value) => Number.isInteger(Number(value)) ? value : "",
        },
      },
    },
  };
  monthlyChart = new Chart(canvas, {
    type: "line",
    data: { labels: chartPoints.map((point) => point.label), datasets: [{
      label: "Incidents",
      data: chartPoints.map((point) => point.count),
      borderColor: chartColors.brandAccent,
      backgroundColor: (context) => chartGradient(context, chartColors.brandAccent, 0.18),
      fill: true,
      cubicInterpolationMode: "monotone",
      tension: 0,
      borderWidth: 3,
      pointRadius: 0,
      pointHoverRadius: 0,
      pointHitRadius: 16,
      pointBackgroundColor: chartColors.brandAccent,
      pointBorderColor: chartColors.brandAccent,
    }] },
    options,
  });
  requestAnimationFrame(() => monthlyChart?.resize());
  monthlyChartFocusCleanup = enableMonthlyChartKeyboardTooltip(monthlyChart, canvas, current.length);
}

function destroyMonthlyChart() {
  monthlyChartFocusCleanup?.();
  monthlyChartFocusCleanup = null;
  monthlyChart?.destroy();
  monthlyChart = null;
}

function enableMonthlyChartKeyboardTooltip(chart, canvas, pointCount) {
  if (pointCount === 0) return null;
  const tooltip = canvas.parentElement.querySelector(".dashboard-chart-focus-tooltip");
  if (!tooltip) throw new Error("Dashboard monthly chart keyboard tooltip is missing.");
  let activeIndex = 0;
  const showTooltip = () => {
    const label = chart.data.labels[activeIndex] || "Month";
    const value = chart.data.datasets[0].data[activeIndex];
    tooltip.textContent = `${label}: ${value == null ? "unknown" : value} incidents`;
    tooltip.hidden = false;
  };
  const clearTooltip = () => { tooltip.hidden = true; };
  const moveTooltip = (event) => {
    if (!["ArrowLeft", "ArrowRight"].includes(event.key)) return;
    event.preventDefault();
    const direction = event.key === "ArrowRight" ? 1 : -1;
    activeIndex = (activeIndex + direction + pointCount) % pointCount;
    showTooltip();
  };
  canvas.addEventListener("focus", showTooltip);
  canvas.addEventListener("blur", clearTooltip);
  canvas.addEventListener("keydown", moveTooltip);
  return () => {
    canvas.removeEventListener("focus", showTooltip);
    canvas.removeEventListener("blur", clearTooltip);
    canvas.removeEventListener("keydown", moveTooltip);
  };
}

async function renderMap(container, areas) {
  const { map, L } = await createMap(container, { interactive: false, zoom: 12.1, controls: false });
  await addMapLayers(map, { areas, incidents: [], hotspots: [], stations: [], visibility: { riskZones: true, incidents: false, hotspots: false, fireStations: false }, boundariesOnly: true });
  const boundaryBounds = L.geoJSON(areas.filter((area) => area.geometry).map((area) => area.geometry)).getBounds();
  if (boundaryBounds.isValid()) map.setMaxBounds(boundaryBounds.pad(0.08));
  await new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve)));
  map.invalidateSize();
  if (boundaryBounds.isValid()) map.fitBounds(boundaryBounds, { padding: [16, 16] });
}
