import { fetchBarangayWeather } from "../api/weatherBarangays.js?v=2026-12-15-10-40";
import { RISK_THRESHOLDS } from "../api/risk.js?v=2026-12-15-10-40";
import { WEATHER_CONDITIONS } from "../weather-conditions.js?v=2026-12-15-10-40";
import { escapeHtml } from "../utils/dom.js?v=2026-12-15-10-40";
import { iconSvg } from "../ui/icons.js?v=2026-12-15-10-40";

const shell = document.getElementById("app-shell");
const riskIndexFormatter = new Intl.NumberFormat("en", {
  minimumFractionDigits: 2,
  maximumFractionDigits: 2,
});
let activeCard = null;
let activeState = null;
let refreshOnNextRender = false;
let refreshTimer;

function dateParts(date) {
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(String(date ?? ""));
  if (!match) return null;
  const [, yearText, monthText, dayText] = match;
  const year = Number(yearText);
  const month = Number(monthText);
  const day = Number(dayText);
  const parsedDate = new Date(Date.UTC(year, month - 1, day));
  if (parsedDate.toISOString().slice(0, 10) !== date) return null;
  const parts = new Intl.DateTimeFormat("en-GB", {
    weekday: "short",
    day: "numeric",
    month: "short",
    timeZone: "UTC",
  }).formatToParts(parsedDate);
  const part = (type) => parts.find((item) => item.type === type)?.value ?? "";
  return { weekday: part("weekday"), dayAndMonth: `${part("day")} ${part("month")}` };
}

function manilaToday() {
  const parts = new Intl.DateTimeFormat("en-CA", {
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    timeZone: "Asia/Manila",
  }).formatToParts(new Date());
  const part = (type) => parts.find((item) => item.type === type)?.value ?? "";
  return `${part("year")}-${part("month")}-${part("day")}`;
}

function dayHeader(date) {
  const parts = dateParts(date);
  if (!parts) return '<span>Date unavailable</span>';
  const weekday = date === manilaToday() ? "Today" : parts.weekday;
  return `<span>${escapeHtml(weekday)}</span><span>${escapeHtml(parts.dayAndMonth)}</span>`;
}

function relativeUpdatedAt(value) {
  const timestamp = Date.parse(value);
  if (!Number.isFinite(timestamp)) return "Forecast data update time unavailable.";
  const minutes = Math.max(0, Math.floor((Date.now() - timestamp) / 60000));
  if (minutes < 1) return "Forecast data updated just now.";
  return `Forecast data updated ${minutes} ${minutes === 1 ? "minute" : "minutes"} ago.`;
}

function formatValue(value, unit, fractionDigits) {
  if (value == null || !Number.isFinite(Number(value))) return "—";
  const formatted = new Intl.NumberFormat("en", {
    minimumFractionDigits: fractionDigits,
    maximumFractionDigits: fractionDigits,
  }).format(Number(value));
  return `${formatted} ${unit}`;
}

function formatRiskIndex(value) {
  return riskIndexFormatter.format(Number(value));
}

function riskClass(score) {
  if (score >= RISK_THRESHOLDS.veryHigh) return "risk-veryhigh";
  if (score >= RISK_THRESHOLDS.high) return "risk-high";
  if (score >= RISK_THRESHOLDS.moderate) return "risk-moderate";
  return "risk-low";
}

function riskBadgeVariant(score) {
  if (score >= RISK_THRESHOLDS.veryHigh) return "very-high";
  if (score >= RISK_THRESHOLDS.high) return "high";
  if (score >= RISK_THRESHOLDS.moderate) return "moderate";
  return "low";
}

function mobileDayLabel(date) {
  const parts = dateParts(date);
  if (!parts) return '<span class="weather-day-mobile-label" aria-hidden="true"><span>—</span><span>—</span></span>';
  const dayNumber = parts.dayAndMonth.split(" ")[0];
  return `<span class="weather-day-mobile-label" aria-hidden="true"><span>${escapeHtml(parts.weekday.slice(0, 1))}</span><span>${escapeHtml(dayNumber)}</span></span>`;
}

function conditionTotal(item) {
  return (item.days || []).reduce(
    (total, day) => total + (Array.isArray(day.conditions) ? day.conditions.length : 0),
    0,
  );
}

function compareRiskDescending(left, right) {
  if (left.risk_index == null && right.risk_index != null) return 1;
  if (right.risk_index == null && left.risk_index != null) return -1;
  return Number(right.risk_index ?? 0) - Number(left.risk_index ?? 0);
}

function sortItems(items, mode) {
  const sorted = [...items];
  sorted.sort((left, right) => {
    if (mode === "risk") {
      return compareRiskDescending(left, right)
        || left.name.localeCompare(right.name, "en");
    }
    if (mode === "name") return left.name.localeCompare(right.name, "en");
    return conditionTotal(right) - conditionTotal(left)
      || compareRiskDescending(left, right)
      || left.name.localeCompare(right.name, "en");
  });
  return sorted;
}

function thresholdCaption() {
  const icons = {
    high_temp: "thermometer",
    low_humidity: "droplet",
    low_rain: "rain",
    strong_wind: "wind",
  };
  const operators = { ">=": "≥", "<=": "≤" };
  return Object.entries(WEATHER_CONDITIONS).map(([key, condition]) => {
    const unit = condition.unit === "C" ? "°C" : condition.unit;
    const operator = operators[condition.operator] || condition.operator;
    const unitSpacing = condition.unit === "%" ? "" : " ";
    const label = `${condition.label}: ${condition.measure} ${operator} ${condition.threshold}${unitSpacing}${unit}`;
    return `<span class="weather-barangay-threshold-chip chip">${iconSvg(icons[key], 16)}<span>${escapeHtml(label)}</span></span>`;
  }).join("");
}

function detailPanel(item, days, expanded, failed) {
  const itemDays = new Map((item.days || []).map((day) => [day.date, day]));
  const measures = [
    { field: "temp_max", label: "Max temp", unit: "°C", fractionDigits: 1, condition: "high_temp" },
    { field: "humidity_mean", label: "Mean humidity", unit: "%", fractionDigits: 0, condition: "low_humidity" },
    { field: "precipitation_sum", label: "Rain", unit: "mm", fractionDigits: 1, condition: "low_rain" },
    { field: "wind_max", label: "Max wind", unit: "km/h", fractionDigits: 1, condition: "strong_wind" },
  ];
  const measureRows = measures.map((measure) => `
    <div class="weather-barangay-detail-measure-row">
      <span class="weather-barangay-detail-label ranking-subtext">${measure.label}</span>
      ${days.map((forecastDay) => {
        const day = itemDays.get(forecastDay.date);
        if (failed || !day) {
          return '<span class="weather-barangay-detail-value ranking-subtext">—</span>';
        }
        const met = Array.isArray(day.conditions) && day.conditions.includes(measure.condition);
        return `<span class="weather-barangay-detail-value${met ? " is-condition-met" : ""}">${escapeHtml(formatValue(day[measure.field], measure.unit, measure.fractionDigits))}</span>`;
      }).join("")}
    </div>`).join("");
  const conditionsRow = `
    <div class="weather-barangay-detail-measure-row weather-barangay-detail-conditions-row">
      <span class="weather-barangay-detail-label ranking-subtext">Conditions met</span>
      ${days.map((forecastDay) => {
        const day = itemDays.get(forecastDay.date);
        const conditions = !failed && day && Array.isArray(day.conditions)
          ? day.conditions
          : [];
        const pills = conditions.map((key) => {
          const condition = WEATHER_CONDITIONS[key];
          return condition ? `<span class="ui-neutral-pill">${escapeHtml(condition.label)}</span>` : "";
        }).join("");
        return `<span class="weather-barangay-detail-value weather-barangay-condition-list">${pills || '<span class="ranking-subtext">–</span>'}</span>`;
      }).join("")}
    </div>`;
  return `<tr id="weather-barangay-detail-${item.id}" class="weather-barangay-detail-row"${expanded ? "" : " hidden"}><td colspan="9"><div class="weather-barangay-detail-grid">${measureRows}${conditionsRow}</div></td></tr>`;
}

function createCard(pageRoot) {
  const card = document.createElement("section");
  card.className = "surface-card card weather-barangay-analysis";
  card.setAttribute("aria-labelledby", "weather-barangay-title");
  card.innerHTML = `
    <header class="card__header weather-barangay-header">
      <div class="weather-barangay-heading">
        <h2 id="weather-barangay-title" class="card__eyebrow">BARANGAY WEATHER ANALYSIS</h2>
        <p class="card__subtitle">7-day conditions by barangay</p>
      </div>
      <div class="weather-barangay-controls card__actions">
        <label class="ui-search-control">
          ${iconSvg("search", 16)}
          <input class="input weather-barangay-search" type="search" aria-label="Search barangays" placeholder="Search barangays">
        </label>
        <select class="select weather-barangay-sort" aria-label="Sort barangays">
          <option value="conditions">Most conditions met</option>
          <option value="risk">Highest risk index</option>
          <option value="name">Name (a–z)</option>
        </select>
      </div>
    </header>
    <div class="weather-barangay-caption">
      <div class="weather-barangay-caption-thresholds">
        <div class="weather-barangay-thresholds ranking-subtext">${thresholdCaption()}</div>
        <div class="weather-barangay-legend ranking-subtext" role="group" aria-label="Conditions met">
          <span class="weather-barangay-legend-label">Conditions met</span>
          ${[0, 1, 2, 3, 4].map((count) => `<span class="weather-barangay-legend-item" aria-label="${count} conditions met"><span class="weather-day-count weather-day-count-${count}" aria-hidden="true">${count}</span></span>`).join("")}
        </div>
      </div>
      <div class="weather-barangay-meta ranking-subtext">
        <p class="weather-barangay-explanation note">${iconSvg("info", 16)}<span>Forecasts come from a weather model grid a few kilometers wide, so nearby barangays can look similar. This is a weather analysis, not a fire-risk prediction. <span class="weather-barangay-updated">Forecast data loading…</span></span></p>
        <p class="weather-barangay-excluded" hidden></p>
      </div>
    </div>
    <div class="weather-barangay-failure ranking-subtext" role="status" hidden></div>
    <div class="weather-barangay-table-area" aria-live="polite"></div>
    `;
  pageRoot.append(card);
  return card;
}

function tableHeader(days, loading = false) {
  const dayHeaders = days.length
    ? days.map((day) => `<th scope="col" class="weather-day-heading">${dayHeader(day.date)}</th>`)
    : Array.from({ length: 7 }, () => `<th scope="col" class="weather-day-heading"><span>${loading ? "Loading" : ""}</span></th>`);
  return `<thead><tr><th scope="col">Barangay</th><th scope="col">Risk index</th>${dayHeaders.join("")}</tr></thead>`;
}

function loadingTable() {
  return `<div class="weather-barangay-table-container"><div class="empty-state" role="status"><strong>Loading barangay weather…</strong></div></div>`;
}

function dataRow(item, days, expandedId, failedIds) {
  const expanded = expandedId === item.id;
  const failed = item.forecast_available === false || failedIds.has(item.id);
  const risk = item.risk_index == null
    ? '<span class="badge badge--neutral weather-barangay-no-data">No data</span>'
    : `<span class="badge badge--${riskBadgeVariant(Number(item.risk_index))} risk-chip ${riskClass(Number(item.risk_index))}" aria-label="Historical risk index ${escapeHtml(formatRiskIndex(item.risk_index))}">${escapeHtml(formatRiskIndex(item.risk_index))}</span>`;
  const itemDays = new Map((item.days || []).map((day) => [day.date, day]));
  const dayCells = days.map((forecastDay) => {
    const day = itemDays.get(forecastDay.date);
    if (failed || !day) {
      return `<td class="weather-barangay-day-cell" aria-label="Forecast unavailable on ${escapeHtml(forecastDay.date)}"><span class="weather-day-count weather-day-count-unavailable" aria-hidden="true">-</span>${mobileDayLabel(forecastDay.date)}</td>`;
    }
    const count = Math.min(4, Array.isArray(day.conditions) ? day.conditions.length : 0);
    return `<td class="weather-barangay-day-cell" aria-label="${count} of 4 conditions met on ${escapeHtml(forecastDay.date)}"><span class="weather-day-count weather-day-count-${count}" aria-hidden="true">${count}</span>${mobileDayLabel(forecastDay.date)}</td>`;
  }).join("");
  return `<tr class="weather-barangay-data-row">
    <td><div class="weather-barangay-name-cell"><button type="button" class="icon-button btn--icon weather-barangay-expand" data-action="expand" data-id="${item.id}" aria-expanded="${expanded}" aria-controls="weather-barangay-detail-${item.id}" aria-label="${expanded ? "Collapse" : "Expand"} ${escapeHtml(item.name)} details">${iconSvg("chevronDown", 16)}</button><span class="ranking-name">${escapeHtml(item.name)}</span></div></td>
    <td class="weather-barangay-risk-cell">${risk}</td>
    ${dayCells}
  </tr>${detailPanel(item, days, expanded, failed)}`;
}

function emptyMessage(message) {
  return `<div class="weather-barangay-empty empty-state"><strong>${escapeHtml(message)}</strong></div>`;
}

function paginationMarkup(page, pageSize, total, pageCount) {
  const first = total ? (page - 1) * pageSize + 1 : 0;
  const last = Math.min(page * pageSize, total);
  return `<footer class="pager weather-barangay-pagination">
    <small>Showing ${first}–${last} of ${total}</small>
    <label>Rows <select class="select weather-barangay-page-size" aria-label="Rows per page">${[10, 25, 50].map((size) => `<option value="${size}"${pageSize === size ? " selected" : ""}>${size}</option>`).join("")}</select></label>
    <div>
      <button type="button" class="btn btn--icon" data-action="page" data-page="${Math.max(1, page - 1)}" aria-label="Previous page" ${page <= 1 ? "disabled" : ""}>${iconSvg("chevronLeft", 16)}</button>
      <span>Page ${page} of ${pageCount}</span>
      <button type="button" class="btn btn--icon" data-action="page" data-page="${Math.min(pageCount, page + 1)}" aria-label="Next page" ${page >= pageCount ? "disabled" : ""}>${iconSvg("chevronRight", 16)}</button>
    </div>
  </footer>`;
}

function renderTable(card, state) {
  const area = card.querySelector(".weather-barangay-table-area");
  const failure = card.querySelector(".weather-barangay-failure");
  if (state.loading) {
    area.innerHTML = loadingTable();
    failure.hidden = true;
    return;
  }
  if (state.error) {
    area.innerHTML = `<div class="weather-barangay-table-container"><div class="weather-barangay-error empty-state" role="alert"><strong>Could not load barangay forecasts.</strong><button type="button" class="btn" data-action="retry">Retry</button></div></div>`;
    failure.hidden = true;
    return;
  }
  const payload = state.payload;
  const days = (payload?.days || []).map((day) => (
    typeof day === "string" ? { date: day } : day
  ));
  const items = payload?.items || [];
  const failedIds = new Set(payload?.failed_barangay_ids || []);
  for (const item of items) {
    if (item.forecast_available === false
      || days.some((day) => !(item.days || []).some((itemDay) => itemDay.date === day.date))) {
      failedIds.add(item.id);
    }
  }
  const failedCount = failedIds.size;
  failure.hidden = !failedCount;
  failure.innerHTML = failedCount
    ? `Forecast unavailable for ${failedCount} ${failedCount === 1 ? "barangay" : "barangays"}. <a href="#" data-action="retry">Retry</a>`
    : "";
  if (!items.length) {
    area.innerHTML = `<div class="weather-barangay-table-container">${emptyMessage("No barangays with boundary data to analyze.")}</div>`;
    return;
  }
  const query = card.querySelector(".weather-barangay-search").value.trim().toLocaleLowerCase();
  const matched = items.filter((item) => item.name.toLocaleLowerCase().includes(query));
  if (!matched.length) {
    area.innerHTML = `<div class="weather-barangay-table-container">${emptyMessage("No barangays match your search.")}</div>`;
    return;
  }
  const sorted = sortItems(matched, state.sort);
  const pageCount = Math.max(1, Math.ceil(sorted.length / state.pageSize));
  state.page = Math.min(state.page, pageCount);
  const start = (state.page - 1) * state.pageSize;
  const pageItems = sorted.slice(start, start + state.pageSize);
  area.innerHTML = `<div class="weather-barangay-table-container"><div class="weather-barangay-table-wrap"><table class="incident-table weather-barangay-table" aria-label="Seven-day weather conditions by barangay">${tableHeader(days)}<tbody>${pageItems.map((item) => dataRow(item, days, state.expandedId, failedIds)).join("")}</tbody></table></div>${paginationMarkup(state.page, state.pageSize, sorted.length, pageCount)}</div>`;
}

function updateMetadata(card, payload) {
  const excluded = Number(payload.excluded_count) || 0;
  const excludedLine = card.querySelector(".weather-barangay-excluded");
  excludedLine.hidden = excluded === 0;
  excludedLine.textContent = excluded
    ? `${excluded} barangays excluded: no boundary data.`
    : "";
  card.querySelector(".weather-barangay-updated").textContent = relativeUpdatedAt(payload.fetched_at);
}

async function loadData(card, state, { refresh = false } = {}) {
  const requestId = (state.requestId || 0) + 1;
  state.requestId = requestId;
  state.loading = true;
  state.error = false;
  renderTable(card, state);
  try {
    const payload = await fetchBarangayWeather({ refresh });
    if (!card.isConnected || state.requestId !== requestId) return;
    state.payload = payload;
    state.loading = false;
    state.error = false;
    updateMetadata(card, payload);
  } catch (error) {
    console.error("Barangay weather forecasts could not be loaded.", error);
    if (!card.isConnected || state.requestId !== requestId) return;
    state.loading = false;
    state.error = true;
  }
  renderTable(card, state);
}

function attachCardEvents(card, state) {
  card.querySelector(".weather-barangay-search").addEventListener("input", (event) => {
    state.page = 1;
    renderTable(card, state);
  });
  card.querySelector(".weather-barangay-sort").addEventListener("change", (event) => {
    state.sort = event.currentTarget.value;
    state.page = 1;
    renderTable(card, state);
  });
  card.addEventListener("change", (event) => {
    if (!event.target.matches(".weather-barangay-page-size")) return;
    state.pageSize = Number(event.target.value);
    state.page = 1;
    renderTable(card, state);
  });
  card.addEventListener("click", (event) => {
    const action = event.target.closest("[data-action]");
    if (!action) return;
    const actionName = action.dataset.action;
    if (actionName === "page") {
      state.page = Number(action.dataset.page) || 1;
      renderTable(card, state);
    } else if (actionName === "expand") {
      const itemId = Number(action.dataset.id);
      state.expandedId = state.expandedId === itemId ? null : itemId;
      renderTable(card, state);
    } else if (actionName === "retry") {
      event.preventDefault();
      void loadData(card, state, { refresh: true });
    }
  });
}

function mountCard(card, refresh) {
  const state = {
    error: false,
    expandedId: null,
    loading: true,
    page: 1,
    pageSize: 10,
    payload: null,
    requestId: 0,
    sort: "conditions",
  };
  activeState = state;
  attachCardEvents(card, state);
  void loadData(card, state, { refresh });
  if (!refreshTimer) {
    refreshTimer = window.setInterval(() => {
      if (activeState?.payload?.fetched_at && activeCard?.isConnected) {
        activeCard.querySelector(".weather-barangay-updated").textContent = relativeUpdatedAt(activeState.payload.fetched_at);
      }
    }, 60_000);
  }
}

function ensureCard() {
  const main = shell?.querySelector("#page-content");
  const pageRoot = main?.querySelector(".weather-page");
  if (!pageRoot) {
    activeCard = null;
    return;
  }
  let card = pageRoot.querySelector(".weather-barangay-analysis");
  if (card && activeCard === card) return;
  if (!card) card = createCard(pageRoot);
  activeCard = card;
  const refresh = refreshOnNextRender;
  refreshOnNextRender = false;
  mountCard(card, refresh);
}

if (shell) {
  document.addEventListener("click", (event) => {
    if (event.target.closest(".weather-refresh")) refreshOnNextRender = true;
  }, true);
  const observer = new MutationObserver(ensureCard);
  observer.observe(shell, { childList: true, subtree: true });
  ensureCard();
}
