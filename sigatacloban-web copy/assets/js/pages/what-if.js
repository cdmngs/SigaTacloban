import { fetchBarangayWeather, fetchBarangayWeatherDetail } from "../api/weatherBarangays.js?v=2026-12-15-10-40";
import { fetchRiskAreas, RISK_THRESHOLDS } from "../api/risk.js?v=2026-12-15-10-40";
import { createEmptyState } from "../ui/empty-state.js?v=2026-12-15-10-40";
import { createRiskChip } from "../ui/risk-chip.js?v=2026-12-15-10-40";
import { iconSvg } from "../ui/icons.js?v=2026-12-15-10-40";
import { sortBarangays, searchBarangays } from "../utils/barangay-sort.js?v=2026-12-15-10-40";
import { escapeHtml } from "../utils/dom.js?v=2026-12-15-10-40";
import { WEATHER_CONDITIONS } from "../weather-conditions.js?v=2026-12-15-10-40";
import { computeWeatherScenarios } from "../utils/weather-scenarios.js?v=2026-12-15-10-40";
import { openConfirm, openModal } from "../ui/overlays.js?v=2026-12-15-10-40";
import {
  createWhatIfScenario,
  deleteWhatIfScenario,
  listWhatIfScenarios,
  renameWhatIfScenario,
} from "../api/what-if-scenarios.js?v=2026-12-15-10-40";
import { buildWhatIfScenarioPayload } from "../utils/what-if-storage.js?v=2026-12-15-10-40";
import {
  APPROVED_MODEL_STALE_DAYS,
  auditModelOutputView,
  fetchBarangayModelPrediction,
} from "../api/models.js?v=2026-12-15-10-40";

const styles = ["phase3-pages.css", "weather-barangays.css", "whatif.css", "model-output.css"];
const FORECAST_CACHE_TTL_MS = 60 * 60 * 1000;
const forecastCache = new Map();
const forecastRequests = new Map();
const conditionRows = [
  { key: "high_temp", field: "temp_max", label: "Max temperature", unit: "°C", digits: 1 },
  { key: "low_humidity", field: "humidity_mean", label: "Mean humidity", unit: "%", digits: 0 },
  { key: "low_rain", field: "precipitation_sum", label: "Rain", unit: "mm", digits: 1 },
  { key: "strong_wind", field: "wind_max", label: "Max wind", unit: "km/h", digits: 1 },
];

function ensureStyles() {
  for (const file of styles) {
    const id = `phase3-${file}`;
    if (document.getElementById(id)) continue;
    const link = document.createElement("link");
    link.id = id;
    link.rel = "stylesheet";
    link.href = `assets/css/${file}?v=${file === "whatif.css" ? "2026-12-14-23-30" : "2026-12-12-11-07"}`;
    document.head.append(link);
  }
}

function areaId(area) {
  return String(area.id ?? area.barangay_id);
}

function getRiskLevel(value) {
  const score = Number(value);
  if (!Number.isFinite(score)) return null;
  if (score >= RISK_THRESHOLDS.veryHigh) return "veryhigh";
  if (score >= RISK_THRESHOLDS.high) return "high";
  if (score >= RISK_THRESHOLDS.moderate) return "moderate";
  return "low";
}

function readAreaParam() {
  return new URLSearchParams(window.location.search).get("area");
}

function updateAreaParam(id) {
  const url = new URL(window.location.href);
  if (id) url.searchParams.set("area", id);
  else url.searchParams.delete("area");
  window.history.replaceState(window.history.state, "", `${url.pathname}${url.search}${url.hash}`);
}

function planningConditions() {
  return {
    high_temp: Number(WEATHER_CONDITIONS.high_temp.threshold),
    low_humidity: Number(WEATHER_CONDITIONS.low_humidity.threshold),
    low_rain: Number(WEATHER_CONDITIONS.low_rain.threshold),
    strong_wind: Number(WEATHER_CONDITIONS.strong_wind.threshold),
    forecast_days: 7,
  };
}

function scenarioScore(area) {
  const score = Number(area?.risk_index);
  return Number.isFinite(score) ? Math.max(0, Math.min(100, score)) : null;
}

function optionsMarkup(select, state) {
  const matches = searchBarangays(state.areas, state.query);
  const selected = state.areas.find((area) => areaId(area) === state.selectedId);
  if (selected && !matches.some((area) => areaId(area) === state.selectedId)) {
    matches.unshift(selected);
  }
  const options = matches.map((area) => {
    const id = areaId(area);
    return `<option value="${escapeHtml(id)}">${escapeHtml(area.name)}</option>`;
  });
  select.innerHTML = `<option value="">Select a barangay</option>${options.join("")}`;
  select.value = state.selectedId ?? "";
}

function renderRiskPill(target, area) {
  target.replaceChildren();
  if (!area || area.risk_index == null || !Number.isFinite(Number(area.risk_index))) {
    const pill = document.createElement("span");
    pill.className = "ui-neutral-pill whatif-index-pill";
    pill.innerHTML = '<i aria-hidden="true"></i><span>Not enough data</span>';
    target.append(pill);
    return;
  }
  const level = getRiskLevel(area.risk_index);
  if (!level) {
    const pill = document.createElement("span");
    pill.className = "ui-neutral-pill whatif-index-pill";
    pill.innerHTML = '<i aria-hidden="true"></i><span>Not enough data</span>';
    target.append(pill);
    return;
  }
  const score = String(area.risk_index);
  const chip = createRiskChip(level);
  chip.classList.add("whatif-index-pill");
  chip.setAttribute("aria-label", `Historical risk index ${score} out of 100`);
  chip.title = `Historical risk index: ${score}/100`;
  chip.querySelector("span").textContent = `${chip.querySelector("span").textContent} · ${score}/100`;
  target.append(chip);
}

function formatNumber(value, digits) {
  if (value == null || !Number.isFinite(Number(value))) return "—";
  return new Intl.NumberFormat("en", {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  }).format(Number(value));
}

function formatMeasure(value, unit, digits) {
  const formatted = formatNumber(value, digits);
  if (formatted === "—") return formatted;
  if (unit === "%" || unit === "°C") return `${formatted}${unit}`;
  return `${formatted} ${unit}`;
}

function thresholdCaption(key) {
  const condition = WEATHER_CONDITIONS[key];
  if (!condition) return "Threshold unavailable";
  const unit = condition.unit === "C" ? "°C" : condition.unit;
  const digits = condition.unit === "mm" && !Number.isInteger(Number(condition.threshold)) ? 1 : 0;
  const formatted = formatMeasure(condition.threshold, unit, digits);
  if (condition.operator === "<") {
    return `Threshold: less than ${formatted}`;
  }
  const comparator = condition.operator === ">=" ? "or higher" : "or lower";
  return `Threshold: ${formatted} ${comparator}`;
}

function forecastDateCaption(date) {
  if (typeof date !== "string" || !/^\d{4}-\d{2}-\d{2}$/.test(date)) return "Date unavailable";
  const parsed = new Date(`${date}T00:00:00Z`);
  if (!Number.isFinite(parsed.getTime())) return "Date unavailable";
  const parts = new Intl.DateTimeFormat("en-GB", {
    weekday: "short",
    day: "numeric",
    month: "short",
    timeZone: "UTC",
  }).formatToParts(parsed);
  const part = (type) => parts.find((item) => item.type === type)?.value ?? "";
  return `${part("weekday")} ${part("day")} ${part("month")}`;
}

function relativeUpdatedAt(value) {
  const timestamp = Date.parse(value);
  if (!Number.isFinite(timestamp)) return "Updated time unavailable";
  const minutes = Math.max(0, Math.floor((Date.now() - timestamp) / 60000));
  if (minutes < 1) return "Updated just now";
  return `Updated ${minutes} ${minutes === 1 ? "minute" : "minutes"} ago`;
}

function readForecastCache(id) {
  const entry = forecastCache.get(id);
  if (!entry) return null;
  if (Date.now() - entry.cachedAt >= FORECAST_CACHE_TTL_MS) {
    forecastCache.delete(id);
    return null;
  }
  return entry.payload;
}

function fetchForecast(id) {
  const cached = readForecastCache(id);
  if (cached) return Promise.resolve(cached);
  if (forecastRequests.has(id)) return forecastRequests.get(id);
  const request = fetchBarangayWeatherDetail(id).then((payload) => {
    if (!Array.isArray(payload?.days) || payload.days.length !== 7) {
      const error = new Error("The barangay weather response did not contain seven forecast days.");
      error.payload = payload;
      throw error;
    }
    forecastCache.set(id, { cachedAt: Date.now(), payload });
    return payload;
  }).finally(() => {
    forecastRequests.delete(id);
  });
  forecastRequests.set(id, request);
  return request;
}

function riskBasisFromArea(area) {
  const values = new Map((area.factors ?? []).map((factor) => [factor.label, factor.value]));
  return {
    risk_index: area.score,
    incident_count: area.incidentCount,
    analysis_window: area.analysisWindow,
    components: {
      frequency_index: values.get("Incident frequency"),
      severity_index: values.get("Incident severity"),
      recent_index: values.get("Recent activity"),
    },
  };
}

function cardHeading(eyebrow, title, caption = "") {
  return `<header class="chart-card-heading whatif-card-heading">
    <div><span class="eyebrow">${eyebrow}</span>${title ? `<h2>${title}</h2>` : ""}</div>
    ${caption ? `<span class="ranking-subtext whatif-card-date">${caption}</span>` : ""}
  </header>`;
}

function conditionPillMarkup(met) {
  const label = met ? "Met" : "Not met";
  return `<span class="ui-neutral-pill whatif-condition-pill${met ? " is-met" : ""}"><i aria-hidden="true"></i><span>${label}</span></span>`;
}

function conditionRowMarkup(day, condition) {
  const met = Array.isArray(day.conditions_met) && day.conditions_met.includes(condition.key);
  return `<article class="whatif-condition-tile">
    <header class="whatif-condition-tile-heading">
      <span class="ranking-name">${condition.label}</span>
      ${conditionPillMarkup(met)}
    </header>
    <strong class="whatif-condition-value">${escapeHtml(formatMeasure(day[condition.field], condition.unit, condition.digits))}</strong>
    <span class="ranking-subtext">${escapeHtml(thresholdCaption(condition.key))}</span>
  </article>`;
}

function renderBaselineCard(main, area, state) {
  const card = document.createElement("section");
  card.className = "surface-card whatif-stage2-card whatif-baseline-card";
  card.setAttribute("aria-labelledby", "whatif-baseline-title");
  const day = state.forecast?.days?.[0];
  const caption = day ? forecastDateCaption(day.date) : "";
  card.innerHTML = cardHeading(
    "BASELINE CONDITIONS",
    `Today's planning conditions for ${escapeHtml(area.name)}`,
    caption,
  );
  card.querySelector("h2").id = "whatif-baseline-title";

  if (state.forecastLoading || (!state.forecast && !state.forecastError)) {
    card.setAttribute("aria-busy", "true");
    card.insertAdjacentHTML("beforeend", `
      <div class="whatif-condition-list whatif-skeleton-rows" aria-hidden="true">
        ${conditionRowsSkeleton()}
      </div>
      <span class="skeleton whatif-skeleton-summary"></span>`);
    return card;
  }
  if (state.forecastError) {
    card.innerHTML += `<div class="whatif-card-error" role="alert">
      <p class="ranking-subtext">Could not load weather for ${escapeHtml(area.name)}.</p>
      <button type="button" class="button button-secondary" data-action="retry-weather">Retry</button>
    </div>`;
    card.querySelector('[data-action="retry-weather"]').addEventListener("click", () => {
      loadSelected(main, state, { retry: true });
    });
    return card;
  }

  const conditions = day.conditions_met ?? [];
  card.insertAdjacentHTML("beforeend", `
    <div class="whatif-condition-list">
      ${conditionRows.map((condition) => conditionRowMarkup(day, condition)).join("")}
    </div>
    <p class="ranking-subtext whatif-conditions-summary">${conditions.length} of 4 conditions met today.</p>`);
  return card;
}

function conditionRowsSkeleton() {
  return conditionRows.map(() => `<article class="whatif-condition-tile" aria-hidden="true">
    <header class="whatif-condition-tile-heading">
      <span class="skeleton whatif-skeleton-label"></span>
      <span class="skeleton whatif-skeleton-pill"></span>
    </header>
    <span class="skeleton whatif-skeleton-value"></span>
    <span class="skeleton whatif-skeleton-caption"></span>
  </article>`).join("");
}

function formatRiskScore(value) {
  if (value == null || !Number.isFinite(Number(value))) return "—";
  return new Intl.NumberFormat("en", { maximumFractionDigits: 2 }).format(Number(value));
}

function renderRiskComponents(basis) {
  const components = [
    { key: "frequency_index", label: "Incident frequency" },
    { key: "severity_index", label: "Incident severity" },
    { key: "recent_index", label: "Recent activity" },
  ];
  return components.map(({ key, label }) => {
    const rawValue = basis.components?.[key];
    const value = rawValue == null ? Number.NaN : Number(rawValue);
    const percent = Number.isFinite(value) ? Math.min(100, Math.max(0, value)) : 0;
    const display = Number.isFinite(value) ? `${formatRiskScore(value)}%` : "—";
    return `<div class="dna-row whatif-component-row">
      <span class="ranking-name whatif-component-label">${label}</span>
      <span class="dna-track" role="progressbar" aria-label="${label}" aria-valuemin="0" aria-valuemax="100"${Number.isFinite(value) ? ` aria-valuenow="${percent}"` : ""}><i style="width:${percent}%"></i></span>
      <b>${escapeHtml(display)}</b>
    </div>`;
  }).join("");
}

function incidentWindowCaption(basis) {
  const count = Number(basis.incident_count) || 0;
  const window = basis.analysis_window ?? {};
  const years = Number.isFinite(Number(window.start_year)) && Number.isFinite(Number(window.end_year))
    ? `${window.start_year}-${window.end_year}`
    : "analysis window unavailable";
  return `Based on ${count} ${count === 1 ? "incident" : "incidents"} · ${years}`;
}

function renderRiskBasisCard(state) {
  const card = document.createElement("section");
  card.className = "surface-card whatif-stage2-card whatif-risk-basis";
  card.setAttribute("aria-labelledby", "whatif-risk-basis-title");
  card.innerHTML = cardHeading("RISK INDEX BASIS", "Historical baseline");
  card.querySelector("h2").id = "whatif-risk-basis-title";

  if (state.riskLoading || (!state.riskBasis && !state.riskError)) {
    card.setAttribute("aria-busy", "true");
    card.insertAdjacentHTML("beforeend", `
      <div class="whatif-risk-layout whatif-risk-skeleton" aria-hidden="true">
        <div class="whatif-risk-primary"><span class="skeleton whatif-skeleton-score"></span></div>
        <div class="whatif-risk-components">${Array.from({ length: 3 }, () => `
          <div class="dna-row whatif-component-row">
            <span class="skeleton whatif-skeleton-label"></span>
            <span class="skeleton whatif-skeleton-bar"></span>
            <span class="skeleton whatif-skeleton-percent"></span>
          </div>`).join("")}</div>
      </div>`);
  } else if (state.riskError) {
    card.insertAdjacentHTML("beforeend", '<p class="ranking-subtext" role="alert">Could not load the historical risk index.</p>');
  } else {
    const basis = state.riskBasis;
    if (basis.risk_index == null || !Number.isFinite(Number(basis.risk_index))) {
      card.insertAdjacentHTML("beforeend", `
        <div class="whatif-risk-layout">
          <div class="whatif-risk-primary">
            <div class="whatif-risk-summary"><span class="ui-neutral-pill whatif-index-pill"><i aria-hidden="true"></i><span>Not enough data</span></span></div>
            <div class="whatif-risk-caption"><p>No qualifying incidents</p><p>Historical baseline from recorded incidents, for planning use only.</p></div>
          </div>
          <div class="whatif-risk-components"></div>
        </div>`);
    } else {
      const score = Number(basis.risk_index);
      const level = getRiskLevel(score);
      card.insertAdjacentHTML("beforeend", `
        <div class="whatif-risk-layout">
          <div class="whatif-risk-primary">
            <div class="whatif-risk-summary selected-risk-summary">
              <div class="trend-kpi selected-risk-number whatif-risk-number"><strong class="risk-level-${escapeHtml(level)}">${escapeHtml(formatRiskScore(score))}/100</strong></div>
              <span class="whatif-risk-chip-slot"></span>
            </div>
            <p class="ranking-subtext whatif-risk-incidents">${escapeHtml(incidentWindowCaption(basis))}</p>
          </div>
          <div class="whatif-risk-components">${renderRiskComponents(basis)}</div>
        </div>
        `);
      if (level) {
        card.querySelector(".whatif-risk-chip-slot").append(createRiskChip(level));
      }
    }
  }
  card.insertAdjacentHTML("beforeend", '<p class="ranking-subtext whatif-risk-footnote">Historical baseline from recorded incidents, for planning use only.</p>');
  return card;
}

function dayCountCell(count, unavailable = false) {
  const className = unavailable
    ? "whatif-outlook-count-value is-unavailable"
    : `whatif-outlook-count-value whatif-outlook-count-${count}`;
  return `<strong class="${className}" aria-hidden="true">${unavailable ? "-" : count}</strong>`;
}

function outlookDayMarkup(day, validDays) {
  const complete = validDays.includes(day);
  const date = forecastDateCaption(day.date);
  const count = complete ? Math.min(4, day.conditions_met.length) : null;
  const ariaLabel = complete
    ? `${date}, ${count} ${count === 1 ? "condition" : "conditions"} met`
    : `Planning data unavailable on ${date}`;
  const tooltip = complete && count === 0
    ? "No conditions met"
    : complete
      ? `${count} of 4 conditions met`
      : "Planning data unavailable";
  const countClass = complete ? ` weather-day-count-${count}` : " whatif-outlook-day-unavailable";
  return `<article class="whatif-outlook-day${countClass}" aria-label="${escapeHtml(ariaLabel)}" title="${escapeHtml(tooltip)}">
    <div class="whatif-outlook-day-heading"><span class="ranking-name">${escapeHtml(date)}</span></div>
    <div class="weather-barangay-legend whatif-outlook-count">${dayCountCell(count, !complete)}</div>
  </article>`;
}

function outlookLegendMarkup() {
  const counts = [0, 1, 2, 3, 4].map((count) => `
    <span class="weather-barangay-legend-item"><span class="weather-day-count weather-day-count-${count}" aria-label="${count} conditions met">${count}</span></span>`).join("");
  return `<div class="weather-barangay-legend whatif-outlook-legend" role="group" aria-label="Legend: number of conditions met, from 0 to 4">
    <span class="weather-barangay-legend-label">Conditions met</span>${counts}
  </div>`;
}

function renderOutlookCard(state, area) {
  const card = document.createElement("section");
  card.className = "surface-card whatif-stage3-card whatif-week-outlook";
  card.setAttribute("aria-labelledby", "whatif-week-outlook-title");
  const updated = relativeUpdatedAt(state.forecast.fetched_at);
  card.innerHTML = cardHeading(
    "WEEK OUTLOOK",
    `Conditions met for ${escapeHtml(area.name)}`,
    `<span class="whatif-updated-label"><span aria-hidden="true">${iconSvg("refresh", 12)}</span><span>${escapeHtml(updated)}</span></span>`,
  );
  card.querySelector("h2").id = "whatif-week-outlook-title";

  const scenarios = computeWeatherScenarios(state.forecast.days);
  const allCountsZero = scenarios.validDays.length === 7 && scenarios.maximumConditions === 0;
  card.insertAdjacentHTML("beforeend", `
    <div class="whatif-outlook-scroll" role="region" aria-label="Seven-day conditions met" tabindex="0">
      <div class="whatif-outlook-days">
        ${state.forecast.days.map((day) => outlookDayMarkup(day, scenarios.validDays)).join("")}
      </div>
    </div>
    <footer class="whatif-outlook-footer">
      ${outlookLegendMarkup()}
      ${allCountsZero ? '<span class="ranking-subtext">No conditions met this week.</span>' : ""}
      ${scenarios.incompleteCount ? '<span class="ranking-subtext">Some days have missing data.</span>' : ""}
    </footer>`);
  return { card, scenarios };
}

function thresholdValue(key) {
  const condition = WEATHER_CONDITIONS[key];
  const unit = condition.unit === "C" ? "°C" : condition.unit;
  const digits = Number.isInteger(Number(condition.threshold)) ? 0 : 1;
  return formatMeasure(condition.threshold, unit, digits);
}

function scenarioThresholdCaption(key) {
  return `Threshold: ${thresholdValue(key)}`;
}

function scenarioThresholdContext(day, key) {
  const condition = WEATHER_CONDITIONS[key];
  const value = Number(day[condition.field]);
  const threshold = Number(condition.threshold);
  const unit = condition.unit === "C" ? "°C" : condition.unit;
  const difference = formatMeasure(Math.abs(value - threshold), unit, condition.unit === "%" ? 0 : 1);
  const limit = thresholdValue(key);
  const met = Array.isArray(day.conditions_met) && day.conditions_met.includes(key);
  let context;

  if (value === threshold && condition.operator === "<") {
    context = `At the ${limit} threshold`;
  } else {
    const position = value < threshold ? "below" : "above";
    context = `${difference} ${position} the ${limit} threshold`;
  }

  return { met, text: context };
}

function highlightRowMarkup(label, day, value, caption, context, status = "not-met") {
  const badgeLabel = status === "met" ? "Met" : status === "partial" ? "Partial" : "Not met";
  return `<article class="whatif-highlight-card">
    <header class="whatif-highlight-heading">
      <div><span class="ranking-name">${escapeHtml(label)}</span><span class="ranking-subtext">${escapeHtml(day)}</span></div>
      <span class="ui-neutral-pill whatif-condition-pill whatif-highlight-status is-${status}"><i aria-hidden="true"></i><span>${badgeLabel}</span></span>
    </header>
    <strong class="whatif-highlight-value">${escapeHtml(value)}</strong>
    <span class="ranking-subtext whatif-highlight-caption">${escapeHtml(caption)}</span>
    <span class="ranking-subtext whatif-highlight-context">${escapeHtml(context)}</span>
  </article>`;
}

function renderScenarioHighlights(scenarios) {
  const card = document.createElement("section");
  card.className = "surface-card whatif-stage3-card whatif-highlights-card";
  card.setAttribute("aria-labelledby", "whatif-highlights-title");
  card.innerHTML = cardHeading("SCENARIO HIGHLIGHTS", "");
  card.querySelector(".eyebrow").id = "whatif-highlights-title";
  card.insertAdjacentHTML("beforeend", '<p class="ranking-subtext whatif-card-subtitle">Key days this week</p>');

  const mostDay = scenarios.mostConditions;
  const mostCount = scenarios.maximumConditions;
  let mostDate = "Planning data unavailable";
  let mostValue = "Unavailable";
  let mostContext = "Planning data unavailable";
  if (mostCount === 0) {
    mostDate = "None";
    mostValue = "0 of 4";
    mostContext = "No day meets any condition";
  } else if (mostDay) {
    mostDate = forecastDateCaption(mostDay.date);
    mostValue = `${mostCount} of 4`;
    mostContext = `${mostCount} of 4 conditions met`;
  }
  const rows = [
    highlightRowMarkup(
      "Most conditions met",
      mostDate,
      mostValue,
      "Highest daily condition count",
      mostContext,
      mostCount === 4 ? "met" : "partial",
    ),
    ...[
      { key: "hottest", label: "Hottest day", condition: "high_temp" },
      { key: "driest", label: "Driest day", condition: "low_rain" },
      { key: "windiest", label: "Windiest day", condition: "strong_wind" },
    ].map(({ key, label, condition }) => {
      const day = scenarios[key];
      if (!day) {
        return highlightRowMarkup(
          label,
          "Planning data unavailable",
          "Unavailable",
          scenarioThresholdCaption(condition),
          "Forecast data unavailable",
          "not-met",
        );
      }
      const weatherCondition = WEATHER_CONDITIONS[condition];
      const unit = weatherCondition.unit === "C" ? "°C" : weatherCondition.unit;
      const context = scenarioThresholdContext(day, condition);
      return highlightRowMarkup(
        label,
        forecastDateCaption(day.date),
        formatScenarioMeasure(day[weatherCondition.field], unit, 1),
        scenarioThresholdCaption(condition),
        context.text,
        context.met ? "met" : "not-met",
      );
    }),
  ];
  card.insertAdjacentHTML("beforeend", `<div class="whatif-highlights-rows">${rows.join("")}</div>`);
  return card;
}

function formatScenarioMeasure(value, unit, digits) {
  const formatted = formatMeasure(value, unit, digits);
  return formatted === "—" ? "Unavailable" : formatted;
}

function loadingOutlookCard() {
  const card = document.createElement("section");
  card.className = "surface-card whatif-stage3-card whatif-week-outlook";
  card.setAttribute("aria-busy", "true");
  card.innerHTML = `${cardHeading("WEEK OUTLOOK", "Conditions met per day", "")}
    <div class="whatif-outlook-scroll" aria-hidden="true">
      <div class="whatif-outlook-days">${Array.from({ length: 7 }, () => `
        <div class="whatif-outlook-day">
          <span class="skeleton whatif-skeleton-day-heading"></span>
          <span class="skeleton whatif-skeleton-day-count"></span>
        </div>`).join("")}</div>
    </div>
    <span class="skeleton whatif-skeleton-summary"></span>`;
  return card;
}

function loadingScenarioHighlights() {
  const card = document.createElement("section");
  card.className = "surface-card whatif-stage3-card whatif-highlights-card";
  card.setAttribute("aria-busy", "true");
  card.innerHTML = `${cardHeading("SCENARIO HIGHLIGHTS", "")}
    <p class="ranking-subtext whatif-card-subtitle">Key days this week</p>
    <div class="whatif-highlights-rows" aria-hidden="true">${Array.from({ length: 4 }, () => `
      <article class="whatif-highlight-card">
        <span class="skeleton whatif-skeleton-highlight-label"></span>
        <span class="skeleton whatif-skeleton-highlight-value"></span>
        <span class="skeleton whatif-skeleton-highlight-context"></span>
      </article>`).join("")}</div>`;
  return card;
}

function renderScenarioCards(main, state) {
  const area = state.areas.find((item) => areaId(item) === state.selectedId);
  const content = main.querySelector("#scenario-content");
  const elements = [renderBaselineCard(main, area, state), renderRiskBasisCard(state)];
  if (state.forecastLoading || (!state.forecast && !state.forecastError)) {
    elements.push(loadingOutlookCard(), loadingScenarioHighlights());
  } else if (state.forecast && !state.forecastError) {
    const { card, scenarios } = renderOutlookCard(state, area);
    elements.push(card, renderScenarioHighlights(scenarios));
  }
  content.replaceChildren(...elements);
  if (area) void renderWhatIfModelOutput(content, area.id);
}

async function renderWhatIfModelOutput(content, barangayId) {
  const payload = await fetchBarangayModelPrediction(barangayId).catch(() => null);
  if (!payload) return;
  if (content.querySelector(".whatif-model-output")) {
    void auditModelOutputView();
    return;
  }
  const stale = approvedModelIsStale(payload.approved_at);
  const card = document.createElement("section");
  card.className = "surface-card whatif-model-output";
  card.setAttribute("aria-label", "Model output, experimental");
  const value = payload.relative_score != null && Number.isFinite(Number(payload.relative_score))
    ? String(payload.relative_score)
    : payload.rank != null && Number.isFinite(Number(payload.rank))
      ? `Rank ${payload.rank}`
      : "—";
  card.innerHTML = `<header class="chart-card-heading whatif-card-heading whatif-model-output-heading"><h2>Model output</h2></header>
    <p class="ranking-subtext whatif-model-output-window">${escapeHtml(payload.window || "Next 30 days")}</p>
    <aside class="ui-notice whatif-model-notice" role="note"><span class="ui-notice__icon" aria-hidden="true">${iconSvg("info", 16)}</span><div class="ui-notice__content"><b>Experimental</b><p>${escapeHtml(payload.notice || "Model output is for planning support and should not replace operational judgment.")}</p></div></aside>
    <dl class="whatif-model-output-list">
      <div><dt>Rank</dt><dd>${escapeHtml(value)}</dd></div>
      <div><dt>Model version</dt><dd>${escapeHtml(payload.model_version || "Unknown version")}</dd></div>
    </dl>
    ${payload.baseline_comparison ? `<p class="ranking-subtext">${escapeHtml(payload.baseline_comparison)}</p>` : ""}
    ${stale ? '<p class="ml-stale-warning" role="status">Approved model version is older than 90 days.</p>' : ""}
    <small class="ml-output-label">${escapeHtml(payload.label)}</small>
    <button type="button" class="button button-secondary ml-model-card-button">Model card</button>`;
  content.append(card);
  card.querySelector(".ml-model-card-button").addEventListener("click", () => openWhatIfModelCard(payload.model_card_summary));
  void auditModelOutputView();
}

function approvedModelIsStale(approvedAt) {
  if (!approvedAt) return false;
  const timestamp = Date.parse(approvedAt);
  return Number.isFinite(timestamp)
    && Date.now() - timestamp > APPROVED_MODEL_STALE_DAYS * 24 * 60 * 60 * 1000;
}

function openWhatIfModelCard(card) {
  const content = document.createElement("div");
  content.className = "ml-model-card";
  content.innerHTML = `<dl>
    <dt>Purpose</dt><dd>${escapeHtml(card?.purpose || "Experimental model evaluation")}</dd>
    <dt>Data used</dt><dd>${escapeHtml(JSON.stringify(card?.row_counts || {}))}</dd>
    <dt>Features used</dt><dd>${escapeHtml((card?.features_used || []).join(", ") || "—")}</dd>
    <dt>Features excluded</dt><dd>${escapeHtml((card?.features_excluded || []).join(", ") || "None")}</dd>
    <dt>Split</dt><dd>${escapeHtml(card?.split || "—")}</dd>
    <dt>Metrics versus baseline</dt><dd>${escapeHtml(JSON.stringify(card?.metrics || {}))}<br>${escapeHtml(JSON.stringify(card?.baseline_metrics || {}))}</dd>
    <dt>Limitations</dt><dd>${escapeHtml((card?.known_limitations || []).join("; ") || "—")}</dd>
    <dt>Evaluation date</dt><dd>${escapeHtml(card?.evaluation_date || "—")}</dd>
  </dl>`;
  openModal({ title: "Model card", content, initialFocus: ".modal-panel" });
}

function renderContent(main, state) {
  const content = main.querySelector("#scenario-content");
  content.replaceChildren();
  if (state.loading) {
    const loading = document.createElement("p");
    loading.className = "ranking-subtext";
    loading.textContent = "Loading barangay data...";
    content.append(loading);
    return;
  }
  if (state.error) {
    const error = document.createElement("div");
    error.className = "query-error";
    error.setAttribute("role", "alert");
    error.innerHTML = '<b>Barangay data could not be loaded.</b><button type="button" class="button button-secondary">Retry</button>';
    error.querySelector("button").addEventListener("click", () => load(main, state));
    content.append(error);
    return;
  }
  if (state.areas.length === 0) {
    const empty = document.createElement("section");
    empty.className = "surface-card whatif-selection-empty";
    empty.setAttribute("aria-label", "Scenario data unavailable");
    empty.append(createEmptyState("Scenario data unavailable", "No barangay weather data is available right now.", "cloud"));
    if (state.invalidArea) {
      const invalid = document.createElement("p");
      invalid.className = "ranking-subtext";
      invalid.textContent = "This barangay has no boundary data, so weather scenarios are unavailable.";
      empty.append(invalid);
    }
    content.append(empty);
    return;
  }
  if (state.selectedId && !state.invalidArea) {
    renderScenarioCards(main, state);
    return;
  }
  const title = state.invalidArea ? "Scenarios unavailable" : "No barangay selected";
  const message = state.invalidArea
    ? "This barangay has no boundary data, so weather scenarios are unavailable."
    : "Select a barangay to see its scenarios.";
  const empty = document.createElement("section");
  empty.className = "surface-card whatif-selection-empty";
  empty.setAttribute("aria-label", title);
  empty.append(createEmptyState(title, message, state.invalidArea ? "info" : "map"));
  content.append(empty);
}

async function loadRiskFallback(main, state, area, requestId) {
  try {
    const areas = await fetchRiskAreas();
    if (!main.isConnected || requestId !== state.detailRequestId) return;
    const riskArea = areas.find((item) => item.id === areaId(area));
    if (!riskArea) {
      throw new Error(`No historical risk data was returned for ${area.name}.`);
    }
    state.riskBasis = riskBasisFromArea(riskArea);
    state.riskError = false;
  } catch (error) {
    console.error("What-If historical risk basis could not be loaded.", error);
    if (!main.isConnected || requestId !== state.detailRequestId) return;
    state.riskBasis = null;
    state.riskError = true;
  }
  state.riskLoading = false;
  renderContent(main, state);
}

function loadSelected(main, state, { retry = false } = {}) {
  const area = state.areas.find((item) => areaId(item) === state.selectedId);
  if (!area) return;
  const requestId = (state.detailRequestId ?? 0) + 1;
  state.detailRequestId = requestId;
  state.invalidArea = false;
  state.forecast = null;
  state.forecastLoading = true;
  state.forecastError = false;
  if (!retry) {
    state.riskBasis = null;
    state.riskLoading = true;
    state.riskError = false;
  } else {
    state.riskLoading = !state.riskBasis && !state.riskError;
  }
  renderContent(main, state);

  fetchForecast(areaId(area)).then((payload) => {
    if (!main.isConnected || requestId !== state.detailRequestId) return;
    state.forecast = payload;
    state.forecastLoading = false;
    state.forecastError = false;
    if (payload.risk_basis) {
      state.riskBasis = payload.risk_basis;
      state.riskLoading = false;
      state.riskError = false;
    } else {
      state.riskLoading = true;
      state.riskError = false;
    }
    renderContent(main, state);
    if (!payload.risk_basis) {
      loadRiskFallback(main, state, area, requestId);
    }
  }).catch((error) => {
    if (!main.isConnected || requestId !== state.detailRequestId) return;
    const code = error?.payload?.error?.code;
    if (code === "BARANGAY_NOT_FOUND"
      || code === "BARANGAY_BOUNDARY_UNAVAILABLE"
      || code === "NOT_FOUND"
      || error?.status === 404) {
      state.invalidArea = true;
      state.forecastLoading = false;
      state.forecastError = false;
      state.riskLoading = false;
      renderContent(main, state);
      return;
    }
    state.forecastLoading = false;
    state.forecastError = true;
    if (error?.payload?.risk_basis) {
      state.riskBasis = error.payload.risk_basis;
      state.riskLoading = false;
      state.riskError = false;
    } else if (!state.riskBasis) {
      state.riskLoading = true;
      state.riskError = false;
    }
    renderContent(main, state);
    if (!error?.payload?.risk_basis && !state.riskBasis) {
      loadRiskFallback(main, state, area, requestId);
    }
  });
}

function paintSavedScenarios(main, state) {
  const list = main.querySelector(".whatif-saved-list");
  if (!list) return;
  if (state.savedLoading) {
    list.innerHTML = '<div class="whatif-saved-loading"><span class="skeleton"></span><span class="skeleton"></span></div>';
    return;
  }
  if (state.savedError) {
    list.innerHTML = '<div class="whatif-saved-empty"><b>Saved scenarios could not be loaded.</b><button type="button" class="button button-secondary button-sm whatif-saved-retry">Retry</button></div>';
    list.querySelector(".whatif-saved-retry").addEventListener("click", () => loadSavedScenarios(main, state));
    return;
  }
  if (!state.savedScenarios.length) {
    const empty = createEmptyState(
      "No saved planning scenarios",
      "Select a barangay and save it for reuse.",
      "file",
    );
    empty.classList.add("whatif-saved-empty-state");
    list.replaceChildren(empty);
    return;
  }
  list.innerHTML = state.savedScenarios.map((scenario) => `
    <article class="whatif-saved-row${String(state.activeScenarioId) === String(scenario.id) ? " is-active" : ""}" data-scenario-id="${escapeHtml(scenario.id)}">
      <div><b title="${escapeHtml(scenario.name)}">${escapeHtml(scenario.name)}</b><small>${escapeHtml(scenario.barangay || "Barangay unavailable")}${scenario.score == null ? "" : ` · Planning score ${escapeHtml(Number(scenario.score).toFixed(1))}/100`}</small></div>
      <div class="whatif-saved-actions">
        <button type="button" class="button button-secondary button-sm" data-scenario-action="load">Load</button>
        <button type="button" class="button button-secondary button-sm" data-scenario-action="rename">Rename</button>
        <button type="button" class="button button-danger button-sm" data-scenario-action="delete">Delete</button>
      </div>
    </article>`).join("");

  list.querySelectorAll("[data-scenario-action]").forEach((button) => {
    button.addEventListener("click", () => {
      const row = button.closest("[data-scenario-id]");
      const scenario = state.savedScenarios.find((item) => String(item.id) === row.dataset.scenarioId);
      if (!scenario) return;
      const action = button.dataset.scenarioAction;
      if (action === "load") loadSavedScenario(main, state, scenario);
      if (action === "rename") renameSavedScenario(main, state, scenario);
      if (action === "delete") deleteSavedScenario(main, state, scenario);
    });
  });
}

async function loadSavedScenarios(main, state) {
  state.savedLoading = true;
  state.savedError = false;
  paintSavedScenarios(main, state);
  try {
    state.savedScenarios = await listWhatIfScenarios();
  } catch (error) {
    state.savedError = true;
    console.error("Saved What-If planning scenarios could not be loaded.", error);
  } finally {
    state.savedLoading = false;
    paintSavedScenarios(main, state);
  }
}

function setUnsavedIndicator(main, state) {
  const indicator = main.querySelector(".whatif-unsaved-indicator");
  if (indicator) indicator.textContent = state.savedDirty ? "Unsaved changes" : (state.activeScenarioId ? "Saved" : "No saved changes");
}

function loadSavedScenario(main, state, scenario) {
  const barangayId = String(scenario.barangay_id);
  const area = state.areas.find((item) => areaId(item) === barangayId);
  if (!area) {
    main.dispatchEvent(new CustomEvent("app:toast", {
      bubbles: true,
      detail: { message: "The saved barangay is not available.", type: "error" },
    }));
    return;
  }
  state.selectedId = barangayId;
  state.invalidArea = false;
  state.saveName = scenario.name;
  state.activeScenarioId = scenario.id;
  state.savedDirty = false;
  updateAreaParam(barangayId);
  const select = main.querySelector("#whatif-area-select");
  if (select) select.value = barangayId;
  const nameInput = main.querySelector("#whatif-save-name");
  if (nameInput) nameInput.value = scenario.name;
  const saveButton = main.querySelector(".whatif-save-button");
  if (saveButton) saveButton.disabled = !state.selectedId || !state.saveName.trim();
  setUnsavedIndicator(main, state);
  paintSavedScenarios(main, state);
  updateSelection(main, state, { announce: true });
  main.dispatchEvent(new CustomEvent("app:toast", {
    bubbles: true,
    detail: { message: "Planning scenario loaded.", type: "success" },
  }));
}

function renameSavedScenario(main, state, scenario) {
  const content = document.createElement("div");
  content.className = "whatif-rename-content";
  content.innerHTML = '<label class="ui-form-label" for="whatif-rename-name"><span>Scenario name</span><input id="whatif-rename-name" class="ui-form-control" type="text" maxlength="160"></label><small class="whatif-rename-error" role="alert" hidden></small>';
  const footer = document.createElement("footer");
  footer.className = "dialog-actions modal-fixed-footer";
  footer.innerHTML = '<button type="button" class="button button-secondary overlay-cancel">Cancel</button><button type="button" class="button button-primary whatif-rename-submit">Rename</button>';
  openModal({
    title: "Rename planning scenario",
    subtitle: "Update the name for this saved scenario.",
    content,
    footer,
  });
  const modal = document.querySelector(".modal-panel:last-child");
  modal?.classList.add("whatif-scenario-modal");
  const input = content.querySelector("#whatif-rename-name");
  input.value = scenario.name;
  const error = content.querySelector(".whatif-rename-error");
  const submit = footer.querySelector(".whatif-rename-submit");
  submit.addEventListener("click", async () => {
    const name = input.value.trim();
    if (!name) {
      error.textContent = "Scenario name is required.";
      error.hidden = false;
      input.setAttribute("aria-invalid", "true");
      input.focus();
      return;
    }
    submit.disabled = true;
    submit.textContent = "Saving…";
    try {
      const updated = await renameWhatIfScenario(scenario.id, name);
      state.savedScenarios = state.savedScenarios.map((item) => String(item.id) === String(updated.id) ? updated : item);
      if (String(state.activeScenarioId) === String(updated.id)) state.saveName = updated.name;
      paintSavedScenarios(main, state);
      modal?.querySelector(".icon-button")?.click();
      main.dispatchEvent(new CustomEvent("app:toast", {
        bubbles: true,
        detail: { message: "Planning scenario renamed.", type: "success" },
      }));
    } catch (renameError) {
      error.textContent = renameError.message || "The scenario could not be renamed.";
      error.hidden = false;
      submit.disabled = false;
      submit.textContent = "Rename";
    }
  });
  input.addEventListener("input", () => {
    error.hidden = true;
    input.setAttribute("aria-invalid", "false");
  });
  requestAnimationFrame(() => input.focus());
}

function deleteSavedScenario(main, state, scenario) {
  const content = document.createElement("p");
  content.className = "whatif-delete-message";
  const warning = document.createElement("span");
  warning.className = "whatif-delete-warning";
  warning.setAttribute("aria-hidden", "true");
  warning.innerHTML = iconSvg("alert", 16);
  const name = document.createElement("b");
  name.textContent = String(scenario.name);
  content.append(
    warning,
    document.createTextNode("Delete "),
    name,
    document.createTextNode("?"),
  );
  openConfirm({
    title: "Delete planning scenario?",
    subtitle: "This removes the saved planning scenario.",
    content,
    confirmLabel: "Delete",
    onConfirm: async () => {
      try {
        await deleteWhatIfScenario(scenario.id);
        state.savedScenarios = state.savedScenarios.filter((item) => String(item.id) !== String(scenario.id));
        if (String(state.activeScenarioId) === String(scenario.id)) {
          state.activeScenarioId = null;
          state.savedDirty = true;
        }
        setUnsavedIndicator(main, state);
        paintSavedScenarios(main, state);
        main.dispatchEvent(new CustomEvent("app:toast", {
          bubbles: true,
          detail: { message: "Planning scenario deleted.", type: "success" },
        }));
      } catch (error) {
        main.dispatchEvent(new CustomEvent("app:toast", {
          bubbles: true,
          detail: { message: error.message || "The planning scenario could not be deleted.", type: "error" },
        }));
      }
    },
  });
  const modal = document.querySelector(".modal-panel:last-child");
  modal?.classList.add("whatif-delete-scenario-modal");
  modal?.querySelector(".dialog-actions .button-primary")?.classList.add("whatif-delete-confirm");
}

function updateSelection(main, state, { announce = false } = {}) {
  const selected = state.areas.find((area) => areaId(area) === state.selectedId) ?? null;
  main.querySelector("#whatif-selected-name").textContent = selected?.name ?? "Select a barangay";
  renderRiskPill(main.querySelector("#whatif-risk-index"), selected);
  if (announce && selected) {
    main.querySelector("#whatif-announcement").textContent = `Showing scenarios for ${selected.name}`;
  } else if (announce) {
    main.querySelector("#whatif-announcement").textContent = "";
  }
  if (selected) {
    loadSelected(main, state);
  } else {
    state.detailRequestId += 1;
    state.forecast = null;
    state.forecastLoading = false;
    state.forecastError = false;
    state.riskBasis = null;
    state.riskLoading = false;
    state.riskError = false;
    renderContent(main, state);
  }
}

function render(main, state) {
  const selected = state.areas.find((area) => areaId(area) === state.selectedId) ?? null;
  main.innerHTML = `
    <div class="phase3-page whatif-page">
      <header class="phase3-heading">
        <div>
          <span class="eyebrow">SCENARIO PLANNING</span>
          <h1>What-If simulation</h1>
          <p>Explore 7-day planning scenarios for a selected barangay.</p>
        </div>
      </header>
      <div class="whatif-top-row">
        <section class="surface-card whatif-picker" aria-labelledby="whatif-selected-name">
          <header class="whatif-picker-header">
            <div class="whatif-picker-title">
              <span class="eyebrow">BARANGAY</span>
              <h2 id="whatif-selected-name">${escapeHtml(selected?.name ?? "Select a barangay")}</h2>
              <div class="whatif-risk-meta">
                <span class="ranking-subtext">Historical risk index</span>
                <div id="whatif-risk-index" aria-label="Historical risk index"></div>
              </div>
            </div>
          </header>
          <div class="whatif-picker-controls">
            <label class="ui-form-label whatif-picker-field" for="whatif-search">
              <span>Search</span>
              <span class="ui-search-control">
                <span aria-hidden="true">${iconSvg("search", 16)}</span>
                <input id="whatif-search" type="search" placeholder="Search barangays" aria-label="Search barangays" autocomplete="off">
              </span>
            </label>
            <label class="ui-form-label whatif-picker-field whatif-select-field" for="whatif-area-select">
              <span>Barangay</span>
              <select id="whatif-area-select" class="ui-form-control" aria-describedby="whatif-excluded">
                <option value="">Select a barangay</option>
              </select>
            </label>
          </div>
          <p id="whatif-excluded" class="ranking-subtext whatif-picker-meta"></p>
        </section>
        <section class="surface-card whatif-saved-card" aria-labelledby="whatif-saved-title">
          <div class="whatif-saved-section">
            <header class="whatif-saved-heading">
              <div><span class="eyebrow">SAVED PLANNING SCENARIOS</span><h2 id="whatif-saved-title">My scenarios</h2></div>
              <span class="whatif-unsaved-indicator">${state.savedDirty ? "Unsaved changes" : (state.activeScenarioId ? "Saved" : "No saved changes")}</span>
            </header>
            <div class="whatif-save-row">
              <label class="ui-form-label whatif-save-name" for="whatif-save-name"><span>Scenario name</span><input id="whatif-save-name" class="ui-form-control" type="text" maxlength="160" placeholder="Enter a scenario name" value="${escapeHtml(state.saveName || "")}"></label>
              <button type="button" class="button button-primary whatif-save-button" title="Select a barangay and enter a scenario name to save" ${state.selectedId && state.saveName.trim() ? "" : "disabled"}>${iconSvg("file", 14)}Save scenario</button>
            </div>
            <div class="whatif-saved-error" role="alert" hidden></div>
            <div class="whatif-saved-list" aria-live="polite"></div>
          </div>
        </section>
      </div>
      <section id="scenario-content" aria-live="polite"></section>
      <p id="whatif-announcement" class="visually-hidden" aria-live="polite" aria-atomic="true"></p>
    </div>`;
  const select = main.querySelector("#whatif-area-select");
  select.disabled = state.areas.length === 0;
  optionsMarkup(select, state);
  const search = main.querySelector("#whatif-search");
  search.disabled = state.areas.length === 0;
  search.value = state.query;
  const saveName = main.querySelector("#whatif-save-name");
  const saveButton = main.querySelector(".whatif-save-button");
  search.addEventListener("input", () => {
    state.query = search.value;
    optionsMarkup(select, state);
  });
  select.addEventListener("change", () => {
    state.selectedId = select.value || null;
    state.invalidArea = false;
    state.activeScenarioId = null;
    state.savedDirty = true;
    saveButton.disabled = !state.selectedId || !state.saveName.trim();
    setUnsavedIndicator(main, state);
    paintSavedScenarios(main, state);
    updateAreaParam(state.selectedId);
    updateSelection(main, state, { announce: true });
  });
  const excluded = Number(state.excludedCount) || 0;
  const excludedLine = main.querySelector("#whatif-excluded");
  excludedLine.hidden = excluded === 0;
  excludedLine.textContent = excluded
    ? `${excluded} ${excluded === 1 ? "barangay" : "barangays"} excluded: no boundary data.`
    : "";
  saveName.addEventListener("input", () => {
    state.saveName = saveName.value;
    state.savedDirty = true;
    saveButton.disabled = !state.selectedId || !state.saveName.trim();
    setUnsavedIndicator(main, state);
  });
  saveButton.addEventListener("click", async () => {
    const name = saveName.value.trim();
    const error = main.querySelector(".whatif-saved-error");
    error.hidden = true;
    error.textContent = "";
    if (!name) {
      error.textContent = "Scenario name is required.";
      error.hidden = false;
      saveName.setAttribute("aria-invalid", "true");
      saveName.focus();
      return;
    }
    if (!state.selectedId) {
      error.textContent = "Select a barangay before saving.";
      error.hidden = false;
      return;
    }
    saveButton.disabled = true;
    saveButton.textContent = "Saving…";
    try {
      const area = state.areas.find((item) => areaId(item) === state.selectedId);
      const saved = await createWhatIfScenario(
        buildWhatIfScenarioPayload(
          name,
          state.selectedId,
          planningConditions(),
          scenarioScore(area),
        ),
      );
      state.savedScenarios = [saved, ...state.savedScenarios.filter((item) => String(item.id) !== String(saved.id))];
      state.saveName = saved.name;
      saveName.value = saved.name;
      state.activeScenarioId = saved.id;
      state.savedDirty = false;
      setUnsavedIndicator(main, state);
      paintSavedScenarios(main, state);
      main.dispatchEvent(new CustomEvent("app:toast", {
        bubbles: true,
        detail: { message: "Planning scenario saved.", type: "success" },
      }));
    } catch (saveError) {
      error.textContent = saveError.message || "The planning scenario could not be saved.";
      error.hidden = false;
    } finally {
      saveButton.disabled = !state.selectedId || !state.saveName.trim();
      saveButton.innerHTML = `${iconSvg("file", 14)}Save scenario`;
    }
  });
  paintSavedScenarios(main, state);
  renderRiskPill(main.querySelector("#whatif-risk-index"), selected);
  renderContent(main, state);
}

async function load(main, state) {
  state.loading = true;
  state.error = false;
  render(main, state);
  try {
    const payload = await fetchBarangayWeather();
    if (!main.isConnected) return;
    const areas = Array.isArray(payload.items) ? payload.items : [];
    state.areas = sortBarangays(areas.filter((area) => area && area.id != null && typeof area.name === "string"));
    state.excludedCount = payload.excluded_count;
    state.loading = false;
    const requestedId = readAreaParam();
    state.invalidArea = Boolean(requestedId && !state.areas.some((area) => areaId(area) === requestedId));
    state.selectedId = state.invalidArea ? null : requestedId;
    render(main, state);
    if (state.selectedId) {
      main.querySelector("#whatif-announcement").textContent =
        `Showing scenarios for ${state.areas.find((area) => areaId(area) === state.selectedId).name}`;
      loadSelected(main, state);
    }
  } catch (error) {
    console.error("What-If barangay data could not be loaded.", error);
    if (!main.isConnected) return;
    state.loading = false;
    state.error = true;
    render(main, state);
  }
}

export async function mount(main) {
  ensureStyles();
  const state = {
    areas: [],
    excludedCount: 0,
    selectedId: null,
    invalidArea: false,
    query: "",
    loading: true,
    error: false,
    detailRequestId: 0,
    forecast: null,
    forecastLoading: false,
    forecastError: false,
    riskBasis: null,
    riskLoading: false,
    riskError: false,
    savedScenarios: [],
    savedLoading: true,
    savedError: false,
    saveName: "",
    activeScenarioId: null,
    savedDirty: false,
  };
  render(main, state);
  void loadSavedScenarios(main, state);
  await load(main, state);
}
