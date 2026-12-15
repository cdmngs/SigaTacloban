import { fetchTrends } from "../api/trends.js?v=2026-12-15-10-40";
import { fetchRiskAreas, RISK_THRESHOLDS } from "../api/risk.js?v=2026-12-15-10-40";
import { loadChartJs, chartBaseOptions, chartColors, chartGradient, describeChart } from "../charts/theme.js?v=2026-12-15-10-40";
import { downloadCsv } from "../utils/csv.js?v=2026-12-15-10-40";
import { escapeHtml } from "../utils/dom.js?v=2026-12-15-10-40";
import { iconSvg } from "../ui/icons.js?v=2026-12-15-10-40";
import { createEmptyState } from "../ui/empty-state.js?v=2026-12-15-10-40";
import { createRiskChip } from "../ui/risk-chip.js?v=2026-12-15-10-40";

const styles = ["phase3-pages.css", "trends.css", "phase3-responsive.css"];
function trendYearOptions(data) {
  const years = [...new Set((data.availableYears ?? []).map(Number).filter(Number.isInteger))].sort((a, b) => a - b);
  const selectedYear = data.year;
  if (selectedYear !== "all" && Number.isInteger(Number(selectedYear)) && !years.includes(Number(selectedYear))) {
    years.push(Number(selectedYear));
    years.sort((a, b) => a - b);
  }
  return `<option value="all"${selectedYear === "all" ? " selected" : ""}>All time</option>${years.map((year) => `<option value="${year}"${String(year) === selectedYear ? " selected" : ""}>Year: ${year}</option>`).join("")}`;
}
function ensureStyles() {
  for (const file of styles) {
    const id = `phase3-${file}`;
    if (document.getElementById(id)) continue;
    const link = document.createElement("link");
    link.id = id; link.rel = "stylesheet"; link.href = `assets/css/${file}?v=${file === "trends.css" ? "2026-12-15-06-49" : "2026-12-12-11-07"}`; document.head.append(link);
  }
}
function showError(main, retry) {
  main.innerHTML = `<div class="phase3-page"><div class="query-error" role="alert"><b>Trend data could not be loaded.</b><button type="button" class="button button-primary">Retry</button></div></div>`;
  main.querySelector("button").addEventListener("click", retry);
}
export async function mount(main) {
  ensureStyles();
  main.innerHTML = `<div class="phase3-page phase3-loading"><div class="skeleton phase3-title-skeleton"></div><div class="trend-skeleton-kpis">${Array.from({ length: 6 }, () => '<div class="skeleton"></div>').join("")}</div><div class="trend-skeleton-panels"><div class="skeleton"></div><div class="skeleton"></div></div></div>`;
  await load(main, "latest");
}
async function load(main, year, period = year === "all" ? "all" : year === "latest" ? "latest" : "year") {
  try {
    const [trends, areas] = await Promise.all([fetchTrends(year), fetchRiskAreas()]);
    render(main, trends, areas, period);
  } catch (error) {
    console.error("Unable to load trend data.", error);
    showError(main, () => load(main, year));
  }
}
function render(main, data, areas, requestedPeriod) {
  const kpis = data.kpis ?? {};
  const points = data.points ?? [];
  const ranked = areas.filter((area) => area.score != null).sort((a, b) => b.score - a.score).slice(0, 5);
  const value = (item) => item == null ? "—" : String(item);
  const money = (item) => item == null ? "—" : new Intl.NumberFormat("en-PH", { style: "currency", currency: "PHP", maximumFractionDigits: 0 }).format(item);
  const yearLabel = data.yearLabel ?? "All time";
  const hasPeakMonth = kpis.peak_month != null && String(kpis.peak_month).trim() !== "";
  const previousYearIncidents = Number(data.previousYearIncidents);
  const currentIncidents = Number(kpis.incidents);
  const hasPreviousYearComparison = Number.isFinite(previousYearIncidents)
    && previousYearIncidents > 0
    && Number.isFinite(currentIncidents)
    && Number.isInteger(Number(data.previousYear));
  const yearChange = hasPreviousYearComparison
    ? `${((currentIncidents - previousYearIncidents) / previousYearIncidents >= 0 ? "+" : "")}${Math.round(((currentIncidents - previousYearIncidents) / previousYearIncidents) * 100)}% vs ${data.previousYear}`
    : "";
  const averageRisk = Number(kpis.average_risk);
  const riskLevel = Number.isFinite(averageRisk)
    ? averageRisk >= RISK_THRESHOLDS.veryHigh ? "Very high risk average"
      : averageRisk >= RISK_THRESHOLDS.high ? "High risk average"
        : averageRisk >= RISK_THRESHOLDS.moderate ? "Moderate risk average" : "Low risk average"
    : "";
  const selectedYear = data.year === "all" ? "all" : String(data.year);
  const period = requestedPeriod;
  main.innerHTML = `<div class="phase3-page trends-page"><header class="phase3-heading"><div><span class="eyebrow">PATTERN INTELLIGENCE</span><h1>Fire risk trends</h1><p>Explore historical incident frequency and risk estimates for the selected period.</p></div><div class="trends-header-actions"><label class="period-select"><span class="visually-hidden">Year</span><select class="ui-form-control" aria-label="Year">${trendYearOptions(data)}</select></label><div class="segmented-control trend-period-toggle" role="group" aria-label="Trend period"><button type="button" data-period="all" aria-pressed="${period === "all"}" class="${period === "all" ? "active" : ""}">All time</button><button type="button" data-period="latest" aria-pressed="${period === "latest" ? "true" : "false"}" class="${period === "latest" ? "active" : ""}">Last 12 months</button></div><button class="button button-primary export-csv-button" type="button" ${points.length ? "" : 'disabled title="No data to export"'}>${iconSvg("download", 14)}Export CSV</button></div></header>
    <div class="trend-kpis">${[
      { label: `Incidents · ${yearLabel}`, metric: value(kpis.incidents), footer: yearChange || "Selected time window", tone: "bad" },
      { label: "Avg. risk index", metric: value(kpis.average_risk), footer: riskLevel || "Current risk level", tone: "good" },
      { label: "Total damage", metric: money(kpis.total_damage_php), footer: "Reported property damage", tone: "bad" },
      { label: "Casualties", metric: value(kpis.total_casualties), footer: "Injuries and fatalities", tone: "bad" },
      { label: "Peak month", metric: hasPeakMonth ? formatPeakMonth(kpis.peak_month) : "—", footer: hasPeakMonth && kpis.peak_month_incidents != null ? `${value(kpis.peak_month_incidents)} ${incidentWord(kpis.peak_month_incidents)}` : "Peak month incidents", tone: "bad" },
      { label: "Risk estimate", metric: "—", footer: "Computed risk estimate", tone: "good" },
    ].map(({ label, metric, footer, tone }) => `<article class="surface-card stat-card trend-kpi trend-${tone}"><small>${escapeHtml(label)}</small><strong>${escapeHtml(metric)}</strong><span class="trend-kpi-footer">${escapeHtml(footer)}</span></article>`).join("")}</div>
    <div class="trend-charts-grid"><section class="surface-card chart-card trend-line-card"><header class="chart-card-heading"><div><span class="eyebrow">INCIDENT FREQUENCY</span><h2>Monthly incident distribution</h2></div><div class="segmented-control trend-chart-toggle" role="group" aria-label="Chart aggregation"><button type="button" data-chart-view="monthly" aria-pressed="true" class="active">Monthly</button><button type="button" data-chart-view="quarterly" aria-pressed="false">Quarterly</button></div></header><div class="trend-line-wrap" role="group" tabindex="0" aria-label="Monthly incident counts"><canvas></canvas><p class="trend-zero-message" hidden>No incidents in this period</p><div class="trend-chart-keyboard-tooltip" role="status" aria-live="polite"></div></div><div class="trend-chart-legend" aria-label="Chart legend"><span><i class="trend-legend-incidents"></i><span class="trend-incident-label">Incidents per month</span></span><span><i class="trend-legend-average"></i><span class="trend-average-label">Monthly average: —</span></span></div></section>
      <section class="surface-card barangay-ranking-card"><header class="ranking-heading"><div><span class="eyebrow">COMPUTED RISK INDEX</span><h2>Top 5 at-risk barangays</h2></div><a href="risk-map.html" class="trend-ranking-link">View full ranking ${iconSvg("arrow", 14)}</a></header>${ranked.length ? `<ol class="barangay-ranking">${ranked.map((area, index) => {
        const incidentCount = Number(area.incidentCount);
        const incidentLabel = Number.isFinite(incidentCount)
          ? `${incidentCount} ${incidentCount === 1 ? "incident" : "incidents"}`
          : `${value(area.incidentCount)} incidents`;
        const analysisWindow = `${area.analysisWindow?.start_year ?? "—"}–${area.analysisWindow?.end_year ?? "—"}`;
        const numericScore = Number(area.score);
        const scoreLabel = Number.isFinite(numericScore) ? numericScore.toFixed(2) : String(area.score);
        return `<li><a class="dashboard-ranked-row trend-ranked-row" href="risk-map.html?area=${encodeURIComponent(area.id)}"><span class="ranking-number dashboard-ranked-leading">${index + 1}</span><span class="ranking-copy"><b class="ranking-name">${escapeHtml(area.name)}</b><small class="ranking-subtext">${escapeHtml(incidentLabel)} · ${escapeHtml(analysisWindow)}</small></span><b class="dashboard-ranked-value ranking-score risk-score risk-${escapeHtml(area.level)}">${escapeHtml(scoreLabel)}</b></a></li>`;
      }).join("")}</ol>` : '<div class="trend-ranking-empty"></div>'}</section></div></div>`;
  main.querySelectorAll(".barangay-ranking li>a").forEach((row, index) => {
    const score = row.querySelector(".ranking-score");
    if (!score) throw new Error("Trend ranking score element is missing.");
    const pill = createRiskChip(ranked[index].level);
    pill.classList.add("dashboard-severity-pill");
    score.before(pill);
  });
  main.querySelector(".trend-ranking-empty")?.replaceWith(createEmptyState("No barangay ranking", "Barangay rankings appear when risk data is available.", "map"));
  main.querySelector(".period-select select").addEventListener("change", (event) => {
    void load(main, event.target.value, event.target.value === "all" ? "all" : "year");
  });
  main.querySelectorAll(".trend-period-toggle button").forEach((button) => {
    button.addEventListener("click", () => { void load(main, button.dataset.period, button.dataset.period); });
  });
  const chartWrap = main.querySelector(".trend-line-wrap");
  let chartView = "monthly";
  main.querySelectorAll(".trend-chart-toggle button").forEach((button) => {
    button.addEventListener("click", () => {
      chartView = button.dataset.chartView;
      main.querySelectorAll(".trend-chart-toggle button").forEach((toggle) => {
        const active = toggle === button;
        toggle.classList.toggle("active", active);
        toggle.setAttribute("aria-pressed", String(active));
      });
      renderTrendChart(chartWrap, points, yearLabel, chartView, selectedYear, kpis.incidents);
    });
  });
  main.querySelector(".export-csv-button").addEventListener("click", () => {
    if (!points.length) return;
    downloadCsv(`sigatacloban-trends-${data.year}.csv`, ["Month", "Incidents"], points.map((point) => [point.month, point.incident_count]));
  });
  renderTrendChart(chartWrap, points, yearLabel, chartView, selectedYear, kpis.incidents);
}
function renderTrendChart(chartWrap, points, yearLabel, view, selectedYear, incidentKpi) {
  void drawChart(chartWrap, points, yearLabel, view, selectedYear, incidentKpi).catch((error) => {
    console.error("Unable to render trend chart.", error);
    let message = chartWrap.querySelector(".trend-chart-error");
    if (!message) {
      message = document.createElement("p");
      message.className = "trend-chart-error";
      message.setAttribute("role", "alert");
      chartWrap.append(message);
    }
    message.textContent = error.message || "Trend chart could not be displayed.";
  });
}
function formatPeakMonth(value) {
  const match = /^(\d{4})-(\d{2})(?:-\d{2})?$/.exec(String(value ?? ""));
  if (!match) return String(value ?? "—");
  const year = Number(match[1]);
  const month = Number(match[2]);
  if (month < 1 || month > 12) return String(value);
  const name = new Intl.DateTimeFormat("en-PH", { month: "short", timeZone: "UTC" })
    .format(new Date(Date.UTC(year, month - 1, 1)));
  return `${name} ${year}`;
}
function formatTrendMonth(value) {
  const match = /^(\d{4})-(\d{2})$/.exec(String(value ?? ""));
  if (!match) return String(value ?? "");
  const year = Number(match[1]);
  const month = Number(match[2]);
  if (month < 1 || month > 12) return String(value);
  const name = new Intl.DateTimeFormat("en-PH", { month: "short", timeZone: "UTC" })
    .format(new Date(Date.UTC(year, month - 1, 1)));
  return `${name} '${String(year).slice(-2)}`;
}
function monthlySeries(points, selectedYear) {
  const counts = new Map(points.map((point) => [point.month, Number(point.incident_count)]));
  const validMonths = [...counts.keys()].filter((month) => /^\d{4}-\d{2}$/.test(month)).sort();
  if (!validMonths.length && selectedYear !== "all" && Number.isInteger(Number(selectedYear))) {
    return Array.from({ length: 12 }, (_, index) => ({
      month: `${selectedYear}-${String(index + 1).padStart(2, "0")}`,
      incident_count: 0,
    }));
  }
  if (!validMonths.length) return [];
  let [firstYear, firstMonth] = validMonths[0].split("-").map(Number);
  let [lastYear, lastMonth] = validMonths[validMonths.length - 1].split("-").map(Number);
  if (selectedYear !== "all" && Number.isInteger(Number(selectedYear))) {
    firstYear = Number(selectedYear);
    firstMonth = 1;
    lastYear = Number(selectedYear);
    lastMonth = 12;
  }
  const series = [];
  for (let year = firstYear; year <= lastYear; year += 1) {
    const startMonth = year === firstYear ? firstMonth : 1;
    const endMonth = year === lastYear ? lastMonth : 12;
    for (let month = startMonth; month <= endMonth; month += 1) {
      const key = `${year}-${String(month).padStart(2, "0")}`;
      series.push({ month: key, incident_count: counts.get(key) ?? 0 });
    }
  }
  return series;
}
function quarterlySeries(points) {
  const quarters = new Map();
  for (const point of points) {
    const match = /^(\d{4})-(\d{2})$/.exec(point.month);
    if (!match) continue;
    const year = Number(match[1]);
    const month = Number(match[2]);
    const quarter = Math.ceil(month / 3);
    const key = `${year}-Q${quarter}`;
    quarters.set(key, (quarters.get(key) ?? 0) + Number(point.incident_count || 0));
  }
  return [...quarters].map(([key, count]) => {
    const [year, quarter] = key.split("-");
    return { month: `${year}-${quarter}`, incident_count: count };
  });
}
async function drawChart(chartWrap, points, yearLabel, view, selectedYear, incidentKpi) {
  const Chart = await loadChartJs();
  const canvas = chartWrap.querySelector("canvas");
  chartWrap.querySelector(".trend-chart-error")?.remove();
  Chart.getChart(canvas)?.destroy();
  const monthlyPoints = monthlySeries(points, selectedYear);
  const chartPoints = view === "quarterly" ? quarterlySeries(monthlyPoints) : monthlyPoints;
  const monthlyTotal = monthlyPoints.reduce((total, point) => total + Number(point.incident_count), 0);
  if (Number.isFinite(Number(incidentKpi)) && monthlyTotal !== Number(incidentKpi)) {
    throw new Error(`Monthly incident total (${monthlyTotal}) does not match the Incidents KPI (${incidentKpi}).`);
  }
  const noIncidents = monthlyPoints.length === 0 || monthlyTotal === 0;
  const displayPoints = chartPoints.length ? chartPoints : [{ month: "", incident_count: 0 }];
  const summary = chartPoints.length
    ? chartPoints.map((point) => `${formatChartLabel(point.month, view) || "Month"}: ${point.incident_count} ${incidentWord(point.incident_count)}`).join("; ")
    : "No monthly incident data is available.";
  const numericPoints = monthlyPoints.filter((point) => Number.isFinite(Number(point.incident_count)));
  const peak = monthlyTotal > 0
    ? numericPoints.reduce((highest, point) => Number(point.incident_count) > Number(highest.incident_count) ? point : highest, numericPoints[0])
    : undefined;
  const ariaLabel = noIncidents
    ? `${view === "quarterly" ? "Quarterly" : "Monthly"} incidents for ${yearLabel}; no incidents in this period.`
    : peak
      ? `${view === "quarterly" ? "Quarterly" : "Monthly"} incidents for ${yearLabel}, peak ${Number(peak.incident_count)} in ${formatTrendMonth(peak.month)}.`
      : `${view === "quarterly" ? "Quarterly" : "Monthly"} incidents for ${yearLabel}.`;
  describeChart(canvas, ariaLabel, summary);
  chartWrap.querySelector(".trend-zero-message").hidden = !noIncidents;
  const keyboardTooltip = chartWrap.querySelector(".trend-chart-keyboard-tooltip");
  keyboardTooltip.textContent = "";
  keyboardTooltip.dataset.active = "false";
  chartWrap.setAttribute("aria-label", `${ariaLabel} Use the left and right arrow keys to inspect data points.`);
  chartWrap.onkeydown = (event) => {
    if (!["ArrowLeft", "ArrowRight", "Home", "End"].includes(event.key) || !chartPoints.length) return;
    event.preventDefault();
    const current = Number(keyboardTooltip.dataset.index ?? 0);
    const index = event.key === "Home" ? 0
      : event.key === "End" ? chartPoints.length - 1
        : (current + (event.key === "ArrowRight" ? 1 : -1) + chartPoints.length) % chartPoints.length;
    keyboardTooltip.dataset.index = String(index);
    keyboardTooltip.dataset.active = "true";
    const point = chartPoints[index];
    const isPeak = view === "monthly"
      ? point.month === peak?.month
      : Number(point.incident_count) === Math.max(...chartPoints.map((item) => Number(item.incident_count)));
    keyboardTooltip.textContent = `${formatTooltipLabel(point.month, view)}: ${point.incident_count} ${incidentWord(point.incident_count)}${isPeak ? " (Peak)" : ""}`;
  };
  const chartTotal = chartPoints.reduce((total, point) => total + Number(point.incident_count), 0);
  const average = chartPoints.length ? chartTotal / chartPoints.length : 0;
  const averageLabel = view === "quarterly" ? "Quarterly average" : "Monthly average";
  chartWrap.closest(".trend-line-card").querySelector(".trend-average-label").textContent = `${averageLabel}: ${average.toFixed(1)}`;
  chartWrap.closest(".trend-line-card").querySelector(".trend-incident-label").textContent = view === "quarterly" ? "Incidents per quarter" : "Incidents per month";
  const tooltipStyles = getComputedStyle(document.documentElement);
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
        enabled: chartPoints.length > 0,
        filter: (item) => item.datasetIndex === 0,
        backgroundColor: tooltipStyles.getPropertyValue("--ui-color-surface").trim(),
        titleColor: tooltipStyles.getPropertyValue("--ui-color-text-primary").trim(),
        bodyColor: tooltipStyles.getPropertyValue("--ui-color-text-muted").trim(),
        borderColor: tooltipStyles.getPropertyValue("--ui-color-border-contrast").trim(),
        borderWidth: Number.parseFloat(tooltipStyles.getPropertyValue("--ui-border-width")) || 1,
        cornerRadius: Number.parseFloat(tooltipStyles.getPropertyValue("--ui-control-radius")) || 8,
        displayColors: false,
        titleFont: { ...chartBaseOptions.plugins.tooltip.titleFont, size: 12 },
        bodyFont: { ...chartBaseOptions.plugins.tooltip.bodyFont, size: 12 },
        callbacks: {
          title: (items) => {
            if (!items.length) return "";
            const point = chartPoints[items[0].dataIndex];
            const isPeak = view === "monthly"
              ? point.month === peak?.month
              : Number(point.incident_count) === Math.max(...chartPoints.map((item) => Number(item.incident_count)));
            return `${formatTooltipLabel(point.month, view)}: ${point.incident_count} ${incidentWord(point.incident_count)}${isPeak ? " (Peak)" : ""}`;
          },
          label: () => "",
        },
      },
    },
    scales: {
      ...chartBaseOptions.scales,
      x: {
        ...chartBaseOptions.scales.x,
        ticks: {
          ...chartBaseOptions.scales.x.ticks,
          autoSkip: false,
          maxRotation: 0,
          minRotation: 0,
        },
      },
      y: {
        ...chartBaseOptions.scales.y,
        beginAtZero: true,
        grid: { ...chartBaseOptions.scales.y.grid, borderDash: [3, 4] },
        ticks: {
          ...chartBaseOptions.scales.y.ticks,
          precision: 0,
          stepSize: 1,
          callback: (tick) => Number.isInteger(Number(tick)) ? tick : "",
        },
      },
    },
  };
  const chart = new Chart(chartWrap.querySelector("canvas"), {
    type: "line",
    data: {
      labels: displayPoints.map((point) => formatChartLabel(point.month, view)),
      datasets: [
        {
          label: view === "quarterly" ? "Incidents per quarter" : "Incidents per month",
          data: displayPoints.map((point) => point.incident_count),
          borderColor: chartColors.brandAccent,
          backgroundColor: (context) => chartGradient(context, chartColors.brandAccent, 0.18),
          fill: true,
          tension: 0,
          borderWidth: 2,
          pointRadius: displayPoints.map((point) => point.month === peak?.month || (view === "quarterly" && Number(point.incident_count) === Math.max(...chartPoints.map((item) => Number(item.incident_count)))) ? 5 : 3),
          pointHoverRadius: 6,
          pointHitRadius: 12,
          pointBackgroundColor: chartColors.brandAccent,
          pointBorderColor: "#FFFFFF",
          pointBorderWidth: 2,
        },
        {
          label: averageLabel,
          data: displayPoints.map(() => average),
          borderColor: chartColors.info,
          borderDash: [6, 5],
          borderWidth: 1.5,
          pointRadius: 0,
          fill: false,
        },
      ],
    },
    options,
  });
  requestAnimationFrame(() => chart.resize());
}
function formatChartLabel(value, view) {
  if (view === "quarterly") {
    const match = /^(\d{4})-(Q[1-4])$/.exec(String(value ?? ""));
    return match ? `${match[2]} '${match[1].slice(-2)}` : String(value ?? "");
  }
  return formatTrendMonth(value);
}
function formatTooltipLabel(value, view) {
  if (view === "quarterly") return String(value ?? "").split("-")[1] ?? String(value ?? "");
  const match = /^(\d{4})-(\d{2})$/.exec(String(value ?? ""));
  if (!match) return String(value ?? "");
  const year = Number(match[1]);
  const month = Number(match[2]);
  if (month < 1 || month > 12) return String(value);
  return new Intl.DateTimeFormat("en-PH", { month: "short", timeZone: "UTC" })
    .format(new Date(Date.UTC(year, month - 1, 1)));
}
function incidentWord(count) {
  return Number(count) === 1 ? "incident" : "incidents";
}
