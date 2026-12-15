import { fetchWeatherAnalysis, fetchWeatherRiskDays, fetchWeatherCorrelation } from "../api/weatherAnalysis.js?v=2026-12-15-10-40";
import { fetchRiskAreas } from "../api/risk.js?v=2026-12-15-10-40";
import { loadChartJs, chartBaseOptions, chartColors, describeChart } from "../charts/theme.js?v=2026-12-15-10-40";
import { createWeatherStat } from "../ui/weather-stat.js?v=2026-12-15-10-40";
import { iconSvg, weatherIconSvg } from "../ui/icons.js?v=2026-12-15-10-40";
import { escapeHtml } from "../utils/dom.js?v=2026-12-15-10-40";
import { formatDisplayDate } from "../utils/date.js?v=2026-12-15-10-40";
import { WEATHER_CONDITIONS } from "../weather-conditions.js?v=2026-12-15-10-40";

const styles = ["phase3-pages.css", "weather.css", "phase3-responsive.css", "charts.css"];
let correlationChart;
let correlationChartResizeObserver;
const conditionIcons = {
  high_temp: "thermometer",
  low_humidity: "droplet",
  low_rain: "rain",
  strong_wind: "wind",
};

function ensureStyles() {
  for (const file of styles) {
    const id = file === "charts.css" ? "site-chart-css" : `phase3-${file}`;
    if (document.getElementById(id)) continue;
    const link = document.createElement("link");
    link.id = id; link.rel = "stylesheet"; link.href = `assets/css/${file}?v=${file === "weather.css" ? "2026-12-14-22-00" : "2026-12-12-11-07"}`; document.head.append(link);
  }
}

function getWeatherMetricIcon(icon) {
  return iconSvg(icon);
}
function showError(main, retry) {
  main.innerHTML = `<div class="phase3-page"><div class="query-error" role="alert"><b>Weather analysis could not be loaded.</b><button type="button" class="button button-primary">Retry</button></div></div>`;
  main.querySelector("button").addEventListener("click", retry);
}
function relativeUpdatedAt(value) {
  const timestamp = Date.parse(value);
  if (!Number.isFinite(timestamp)) return "Update time unavailable";
  const elapsedMinutes = Math.max(0, Math.floor((Date.now() - timestamp) / 60000));
  if (elapsedMinutes < 1) return "Updated just now";
  if (elapsedMinutes < 60) return `Updated ${elapsedMinutes} ${elapsedMinutes === 1 ? "minute" : "minutes"} ago`;
  const elapsedHours = Math.floor(elapsedMinutes / 60);
  if (elapsedHours < 24) return `Updated ${elapsedHours} ${elapsedHours === 1 ? "hour" : "hours"} ago`;
  const elapsedDays = Math.floor(elapsedHours / 24);
  return `Updated ${elapsedDays} ${elapsedDays === 1 ? "day" : "days"} ago`;
}
function titleCaseCondition(value) {
  const text = String(value ?? "").trim();
  if (!text) return "No conditions available";
  if (text.toLowerCase() === "sun") return "Sunny";
  if (text.toLowerCase() === "rain") return "Rainy";
  return text[0].toUpperCase() + text.slice(1);
}
function formatWeatherDate(value) {
  const formatted = formatDisplayDate(value, true);
  return formatted || "Timestamp unavailable";
}
function formatCorrelationDate(value) {
  const formatted = formatDisplayDate(value);
  return formatted ? formatted.replace(/\s+\d{4}$/, "") : "Date unavailable";
}
function weatherConditionChip(key, condition) {
  const operators = { ">=": "≥", "<=": "≤" };
  const unit = condition.unit === "C" ? "°C" : condition.unit;
  const spacing = condition.unit === "%" ? "" : " ";
  const label = `${condition.label}: ${condition.measure} ${operators[condition.operator] || condition.operator} ${condition.threshold}${spacing}${unit}`;
  return `<span class="chip">${iconSvg(conditionIcons[key], 16)}<span>${escapeHtml(label)}</span></span>`;
}

export async function mount(main) {
  ensureStyles();
  main.innerHTML = `<div class="phase3-page phase3-loading"><div class="skeleton phase3-title-skeleton"></div><div class="skeleton weather-hero-skeleton"></div><div class="skeleton weather-forecast-skeleton"></div><div><div class="skeleton"></div><div class="skeleton"></div></div></div>`;
  const load = async () => {
    try {
      const [currentResult, forecastResult, historyResult, areaResult] = await Promise.allSettled([
        fetchWeatherAnalysis(),
        fetchWeatherRiskDays(),
        fetchWeatherCorrelation(30),
        fetchRiskAreas().catch(() => []),
      ]);
      if (currentResult.status === "rejected") {
        showError(main, load);
        return;
      }
      const current = currentResult.value;
      const days = forecastResult.status === "fulfilled" ? forecastResult.value : [];
      const correlation = historyResult.status === "fulfilled" ? historyResult.value : [];
      const areas = areaResult.status === "fulfilled" ? areaResult.value : [];
      render(main, { current, days, correlation, areas, correlationUnavailable: historyResult.status === "rejected" });
    } catch (error) {
      console.error("Weather page rendering failed.", error);
      showError(main, load);
    }
  };
  await load();
}

function render(main, data) {
  correlationChartResizeObserver?.disconnect();
  correlationChart?.destroy();
  correlationChart = null;
  const { current, days, correlation, areas, correlationUnavailable = false } = data;
  const hasCurrent = current && (
    current.updatedAt
    || current.currentTime
    || current.fetchedAt
  ) && current.temperatureC !== null && current.temperatureC !== undefined;
  const currentValue = (key) => {
    const value = current?.[key];
    return hasCurrent && value !== null && value !== undefined && Number.isFinite(Number(value)) ? value : "--";
  };
  const highRiskAreas = areas.filter((area) => area.score != null && area.score >= 60).length;
  const fetchedAt = current?.fetchedAt || current?.updatedAt || null;
  main.innerHTML = `<div class="weather-page">
    <header class="page-heading"><div class="page-heading-copy"><span class="eyebrow">TACLOBAN CITY · WEATHER</span><h1>Weather risk analysis</h1><p>Review current weather and historical incident counts; no daily risk forecast is available.</p></div><button type="button" class="button button-secondary weather-refresh" aria-label="Refresh weather">${iconSvg("refresh", 16)}<span>${relativeUpdatedAt(fetchedAt)}</span></button></header>
    <section class="surface-card card weather-hero"><div class="weather-hero-meta"><span class="card__eyebrow eyebrow">CURRENT CONDITIONS</span><div class="weather-hero-source"><p class="weather-attribution">Source: ${escapeHtml(current?.source || "Open-Meteo")} · Fetched ${escapeHtml(fetchedAt ? formatWeatherDate(fetchedAt) : "time unavailable")}</p>${current?.stale ? '<span class="weather-stale-badge">Stale — using the last cached reading</span>' : ""}</div></div><div class="weather-hero-body"><div class="weather-hero-condition"><span class="weather-hero-sun">${weatherIconSvg(current?.weatherCode ?? current?.weather_code)}</span><div class="weather-current"><strong>${hasCurrent ? `${currentValue("temperatureC")}°C` : "-- C"}</strong><b>${escapeHtml(hasCurrent ? titleCaseCondition(current?.condition) : "No conditions available")}</b><small>Feels like ${hasCurrent ? `${currentValue("feelsLikeC")}°` : "-- C"}</small></div></div><div class="weather-hero-stats"></div></div></section>
    <section class="surface-card card weather-forecast-card"><header class="card__header forecast-title"><div><span class="card__eyebrow eyebrow">WEATHER FORECAST</span><h2 class="card__subtitle">7-day forecast</h2></div></header><div class="forecast-days">${days.length ? days.map((day) => `<div class="forecast-day"><b>${escapeHtml(day.label)}</b><span class="forecast-day-icon">${weatherIconSvg(day.weatherCode ?? day.weather_code)}</span><strong>${day.highC == null ? "—" : `${day.highC}°`}</strong><small>${escapeHtml(day.description ?? titleCaseCondition(day.condition))}</small></div>`).join("") : '<div class="empty-state"><strong>No forecast available for this period.</strong></div>'}</div></section>
    <div class="weather-analysis-grid"><section class="surface-card card chart-card weather-chart-card"><header class="card__header chart-card-heading"><div><span class="card__eyebrow">30-DAY CORRELATION</span><h2 class="card__subtitle">Temperature and incidents</h2></div><div class="card__actions segmented segmented-control" role="group" aria-label="Correlation range"><button type="button" data-period="7">7 days</button><button type="button" data-period="30" class="active">30 days</button></div></header><div class="chart-legend" aria-label="Chart legend"><span><i class="legend-risk" aria-hidden="true"></i>Incidents per day</span><span><i class="legend-temperature" aria-hidden="true"></i>Mean temperature</span></div><div class="weather-chart-wrap"><canvas aria-label="Temperature and incident counts over 30 days" role="img"></canvas><div class="chart-empty-note" role="status"><div class="empty-state"><strong>No data yet</strong></div></div></div><p class="correlation-data-note note" hidden></p></section>
      <section class="surface-card card risk-conditions-card"><header class="card__header chart-card-heading"><div><span class="card__eyebrow">RISK PATTERN</span><h2 class="card__subtitle">Conditions that elevate risk</h2></div><a href="risk-map.html" class="btn">View affected areas</a></header><div class="condition-chips">${Object.entries(WEATHER_CONDITIONS).map(([key, condition]) => weatherConditionChip(key, condition)).join("")}</div><p class="risk-pattern-stat"><strong>${highRiskAreas}</strong><span>barangays with computed risk index ≥ 60</span></p></section></div>
  </div>`;
  const stats = main.querySelector(".weather-hero-stats");
  stats.append(
    createWeatherStat({ icon: document.createRange().createContextualFragment(getWeatherMetricIcon("droplet")), value: currentValue("humidityPercent"), suffix: "%", label: "Humidity" }),
    createWeatherStat({ icon: document.createRange().createContextualFragment(getWeatherMetricIcon("droplets")), value: current?.precipitationMm ?? currentValue("rainfallMm"), suffix: "mm", label: "Precipitation" }),
    createWeatherStat({ icon: document.createRange().createContextualFragment(getWeatherMetricIcon("wind")), value: currentValue("windKph"), suffix: "km/h", label: "Wind" }),
    createWeatherStat({ icon: document.createRange().createContextualFragment(getWeatherMetricIcon("gauge")), value: currentValue("pressureHpa"), suffix: "hPa", label: "Pressure" }),
  );
  let latestCorrelation = correlation;
  const draw = async (points, period) => {
    const Chart = await loadChartJs();
    correlationChart?.destroy();
    const canvas = main.querySelector(".weather-chart-wrap canvas");
    const summary = points.length
      ? points.map((point) => `${formatCorrelationDate(point.day)}: ${point.incidentCount == null ? "unknown" : Number(point.incidentCount)} incidents, temperature ${point.temperatureC == null ? "unknown" : Number(point.temperatureC)} degrees`).join("; ")
      : correlationUnavailable
        ? "Correlation data could not be loaded. Use the Weather refresh button to retry."
        : "No weather and incident history series is available.";
    describeChart(canvas, `Temperature and incident counts over ${period} days`, summary);
    const emptyNote = main.querySelector(".chart-empty-note");
    const hasTemperature = points.some((point) => point.temperatureC != null && Number.isFinite(Number(point.temperatureC)));
    const hasAllIncidentCounts = points.length > 0 && points.every((point) => point.incidentCount != null && Number.isFinite(Number(point.incidentCount)));
    const hasUnknownIncidentCounts = points.some((point) => point.incidentCount == null || !Number.isFinite(Number(point.incidentCount)));
    const noIncidentsRecorded = hasAllIncidentCounts && points.every((point) => Number(point.incidentCount) === 0);
    if (emptyNote) {
      emptyNote.hidden = hasTemperature;
      emptyNote.querySelector("strong").textContent = correlationUnavailable ? "Correlation unavailable" : "No data yet";
    }
    const dataNote = main.querySelector(".correlation-data-note");
    dataNote.hidden = !(correlationUnavailable || (hasTemperature && (hasUnknownIncidentCounts || noIncidentsRecorded)));
    const noteText = correlationUnavailable
      ? "Use the Refresh button to try again."
      : noIncidentsRecorded
        ? "No incidents recorded in this period."
        : "Incident counts are unknown for this period; showing measured temperatures only.";
    dataNote.innerHTML = `${iconSvg("info", 16)}<span>${escapeHtml(noteText)}</span>`;
    const chartCrimson = getComputedStyle(document.documentElement).getPropertyValue("--color-brand-crimson").trim();
    const chartSecondary = getComputedStyle(document.documentElement).getPropertyValue("--color-text-secondary").trim();
    correlationChart = new Chart(canvas, {
      type: "bar",
      data: { labels: points.map((point) => formatCorrelationDate(point.day)), datasets: [
        { type: "bar", label: "Incidents per day", data: points.map((point) => point.incidentCount), backgroundColor: chartCrimson, borderColor: chartCrimson, borderWidth: 0, maxBarThickness: 8, yAxisID: "incidents" },
        { type: "line", label: "Mean temperature", data: points.map((point) => point.temperatureC), borderColor: chartSecondary, backgroundColor: chartSecondary, fill: false, tension: 0.3, borderWidth: 2, pointRadius: 0, pointHoverRadius: 4, yAxisID: "temperature" },
      ] },
      options: { ...chartBaseOptions, interaction: { mode: "index", intersect: false }, plugins: {
        ...chartBaseOptions.plugins,
        legend: { ...chartBaseOptions.plugins.legend, display: false },
        tooltip: { ...chartBaseOptions.plugins.tooltip, mode: "index", intersect: false, filter: (_item, index) => index === 0, callbacks: {
          title: (items) => items[0]?.label ?? "",
          label: (context) => {
            const incidentCount = context.chart.data.datasets[0].data[context.dataIndex];
            const temperature = context.chart.data.datasets[1].data[context.dataIndex];
            return [
              `Incidents per day: ${incidentCount == null ? "unknown" : Number(incidentCount)}`,
              `Mean temperature: ${temperature == null ? "unknown" : `${Number(temperature)}°`}`,
            ];
          },
        } },
      }, scales: {
        x: { ...chartBaseOptions.scales.x, ticks: { ...chartBaseOptions.scales.x.ticks, autoSkip: true, maxTicksLimit: period === 7 ? 7 : 8, minRotation: 0, maxRotation: 0 } },
        incidents: { type: "linear", position: "left", beginAtZero: true, suggestedMax: 2, grid: { color: chartColors.grid, borderDash: [3, 4] }, border: { display: false }, ticks: { color: chartColors.muted, font: chartBaseOptions.scales.x.ticks.font, precision: 0, stepSize: 1, maxTicksLimit: 6, callback: (value) => Number.isInteger(Number(value)) ? value : "" } },
        temperature: { type: "linear", position: "right", grid: { color: chartColors.grid, drawOnChartArea: false }, border: { display: false }, ticks: { color: chartColors.muted, font: chartBaseOptions.scales.x.ticks.font, maxTicksLimit: 5, callback: (value) => `${value}°` } },
      } },
    });
    correlationChart.resize();
  };
  const chartWrap = main.querySelector(".weather-chart-wrap");
  if (typeof ResizeObserver !== "undefined") {
    correlationChartResizeObserver = new ResizeObserver(() => correlationChart?.resize());
    correlationChartResizeObserver.observe(chartWrap);
  }
  void draw(correlation, 30);
  main.querySelectorAll("[data-period]").forEach((button) => button.addEventListener("click", async () => {
    const period = Number(button.dataset.period);
    main.querySelectorAll("[data-period]").forEach((item) => item.classList.toggle("active", item === button));
    let points;
    try {
      points = await fetchWeatherCorrelation(period);
    } catch {
      if (period === 7 && latestCorrelation.length >= 7) {
        points = latestCorrelation.slice(-7);
        main.dispatchEvent(new CustomEvent("app:toast", { bubbles: true, detail: { message: "7-day data was unavailable; showing the latest 7 days from the 30-day results.", type: "error" } }));
      } else {
        main.dispatchEvent(new CustomEvent("app:toast", { bubbles: true, detail: { message: "Weather correlation could not be loaded.", type: "error" } }));
        return;
      }
    }
    if (period === 30) latestCorrelation = points;
    await draw(points, period);
  }));
  main.querySelector(".weather-refresh").addEventListener("click", () => {
    main.querySelector(".weather-refresh span:last-child").textContent = "Refreshing…";
    void Promise.allSettled([fetchWeatherAnalysis(), fetchWeatherRiskDays(), fetchWeatherCorrelation(30), fetchRiskAreas().catch(() => [])])
      .then(([nextResult, nextDaysResult, nextCorrelationResult, nextAreasResult]) => {
        if (nextResult.status === "rejected") {
          showError(main, () => mount(main));
          return;
        }
        render(main, {
          current: nextResult.value,
          days: nextDaysResult.status === "fulfilled" ? nextDaysResult.value : [],
          correlation: nextCorrelationResult.status === "fulfilled" ? nextCorrelationResult.value : [],
          areas: nextAreasResult.status === "fulfilled" ? nextAreasResult.value : [],
          correlationUnavailable: nextCorrelationResult.status === "rejected",
        });
      })
      .catch((error) => {
        console.error("Weather refresh failed.", error);
        showError(main, () => mount(main));
      });
  });
}

