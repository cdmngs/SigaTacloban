import {
  acknowledgeAlert,
  getAlertRules,
  listAlerts,
  markAlertRead,
  markAllRead,
  resolveAlert,
  saveAlertRules,
  sendAlertTestEmail,
} from "../api/alertsPartA.js?v=2026-12-15-10-40";
import { openOverlay } from "../ui/overlays.js?v=2026-12-15-10-40";
import { iconSvg } from "../ui/icons.js?v=2026-12-15-10-40";
import { escapeHtml } from "../utils/dom.js?v=2026-12-15-10-40";

const styles = ["phase4-pages.css", "alerts.css"];
const tabs = [
  ["all", "All alerts"],
  ["critical", "Critical"],
  ["warnings", "Warnings"],
  ["system", "System"],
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

export async function mount(main, user) {
  ensureStyles();
  main.innerHTML = '<div class="phase4-page phase4-loading"><div class="skeleton phase4-title-skeleton"></div><div class="skeleton alerts-loading-card"></div><div class="skeleton alerts-loading-card"></div></div>';
  const canManageRules = ["admin", "prevention"].includes(user?.role);
  try {
    const [alerts, rules] = await Promise.all([
      listAlerts({ status: "active", category: "all", page: 1, page_size: 20 }),
      canManageRules ? getAlertRules() : Promise.resolve(null),
    ]);
    render(main, alerts, rules, user);
  } catch (error) {
    showLoadError(main, error, () => mount(main, user));
  }
}

function showLoadError(main, error, retry) {
  main.innerHTML = `<div class="phase4-page alerts-page"><section class="card alerts-error" role="alert"><b>Alerts could not be loaded.</b><p>${esc(error.message || "Check the server and database migration.")}</p><button class="button button-primary" type="button">Retry</button></section></div>`;
  main.querySelector("button").addEventListener("click", retry);
}

function render(main, initialAlerts, initialRules, user) {
  const state = {
    alerts: initialAlerts,
    rules: initialRules ? structuredClone(initialRules) : null,
    category: "all",
    status: "active",
    level: "",
    dateFrom: "",
    dateTo: "",
    search: "",
    page: 1,
    pageSize: 20,
    expanded: new Set(),
    error: "",
    loading: false,
    searchTimer: null,
  };

  main.innerHTML = `<div class="phase4-page alerts-page">
    <header class="phase4-heading">
      <div><span class="eyebrow">OPERATIONS CENTER</span><h1>Alerts &amp; notifications</h1><p>Review current fire-risk alerts and their status.</p></div>
      <div class="alerts-header-actions"><span class="alerts-unread-summary" aria-live="polite"></span><button class="button button-secondary button-sm mark-read" type="button">${iconSvg("check", 13)}Mark all read</button>${state.rules ? `<button class="button button-primary button-sm alert-rules" type="button">${iconSvg("sliders", 13)}Alert rules</button>` : ""}</div>
    </header>
    <div class="alerts-toolbar">
      <div class="alert-tabs" role="tablist" aria-label="Alert category">${tabs.map(([key, label]) => `<button role="tab" aria-selected="${key === "all"}" class="${key === "all" ? "active" : ""}" data-category="${key}">${label}<span data-count="${key}">0</span></button>`).join("")}</div>
      <div class="alert-filters">
        <label class="alert-search"><span class="sr-only">Search alerts</span><input data-filter="search" placeholder="Search alerts..." value="${esc(state.search)}"></label>
        <label><span class="sr-only">Filter alert status</span><select data-filter="status"><option value="active">Active</option><option value="open">Open</option><option value="acknowledged">Acknowledged</option><option value="resolved">Resolved</option><option value="all">All statuses</option></select></label>
        <label><span class="sr-only">Filter alert level</span><select data-filter="level"><option value="">All levels</option><option value="veryhigh">Very high</option><option value="high">High</option><option value="moderate">Moderate</option><option value="low">Low</option></select></label>
        <label><span class="sr-only">Alerts from date</span><input type="date" data-filter="dateFrom" aria-label="Alerts from date"></label>
        <label><span class="sr-only">Alerts through date</span><input type="date" data-filter="dateTo" aria-label="Alerts through date"></label>
      </div>
    </div>
    <div class="alerts-load-error" role="alert" hidden></div>
    <div class="alert-card-list" aria-live="polite"></div>
    <nav class="alerts-pagination" aria-label="Alert pages"></nav>
  </div>`;

  const list = main.querySelector(".alert-card-list");
  const pagination = main.querySelector(".alerts-pagination");

  const requestFilters = () => ({
    status: state.status,
    level: state.level,
    category: state.category,
    date_from: state.dateFrom,
    date_to: state.dateTo,
    search: state.search.trim(),
    page: state.page,
    page_size: state.pageSize,
  });

  const paint = () => {
    const items = state.alerts.items || [];
    const pageInfo = state.alerts.pagination || {
      page: state.page,
      page_size: state.pageSize,
      total: items.length,
      pages: items.length ? 1 : 0,
    };
    const counts = state.alerts.counts || { all: items.length, critical: 0, warnings: items.length, system: 0 };
    const unreadCount = Number(state.alerts.unread_count) || 0;
    for (const [key] of tabs) {
      const count = main.querySelector(`[data-count="${key}"]`);
      if (count) count.textContent = String(counts[key] || 0);
    }
    main.querySelector(".alerts-unread-summary").textContent =
      `${unreadCount} unread alert${unreadCount === 1 ? "" : "s"}`;
    main.querySelector(".mark-read").disabled = unreadCount === 0;
    const loadError = main.querySelector(".alerts-load-error");
    loadError.hidden = !state.error;
    loadError.innerHTML = state.error
      ? `${esc(state.error)} <button class="button button-secondary button-sm" type="button" data-retry-alerts>Retry</button>`
      : "";
    loadError.querySelector("[data-retry-alerts]")?.addEventListener("click", () => void refresh());
    for (const button of main.querySelectorAll("[data-category]")) {
      const selected = button.dataset.category === state.category;
      button.classList.toggle("active", selected);
      button.setAttribute("aria-selected", String(selected));
    }
    list.setAttribute("aria-busy", String(state.loading));
    if (!items.length) {
      const isDefaultActive = state.status === "active"
        && state.category === "all"
        && !state.level
        && !state.dateFrom
        && !state.dateTo
        && !state.search.trim();
      const title = isDefaultActive ? "No active alerts" : "No alerts match these filters";
      const detail = isDefaultActive
        ? "New alerts will appear here when a barangay crosses a saved risk threshold."
        : "Try changing the status, level, date range, or search text.";
      list.innerHTML = `<section class="card alerts-empty"><div class="empty-state"><span class="empty-icon">${iconSvg("bell", 16)}</span><b>${title}</b><small>${detail}</small></div></section>`;
    } else {
      list.innerHTML = items.map((alert) => alertCard(alert, state.expanded.has(alert.id))).join("");
    }
    const lastPage = Number(pageInfo.pages) || 0;
    const total = pageInfo.total || 0;
    const totalLabel = state.status === "active"
      ? `${total} active alerts`
      : state.status === "all"
        ? `${total} alerts across all statuses`
        : `${total} ${state.status} alerts`;
    pagination.innerHTML = `<span>Page ${pageInfo.page || 1} of ${lastPage || 1} · ${totalLabel}</span><div><button class="button button-secondary button-sm" type="button" data-page="${Math.max(1, (pageInfo.page || 1) - 1)}" ${!pageInfo.page || pageInfo.page <= 1 || state.loading ? "disabled" : ""}>Previous</button><button class="button button-secondary button-sm" type="button" data-page="${(pageInfo.page || 1) + 1}" ${!lastPage || pageInfo.page >= lastPage || state.loading ? "disabled" : ""}>Next</button></div>`;
  };

  const refresh = async () => {
    state.loading = true;
    state.error = "";
    paint();
    try {
      state.alerts = await listAlerts(requestFilters());
    } catch (error) {
      state.error = error.message || "Alerts could not be refreshed.";
    } finally {
      state.loading = false;
      paint();
    }
  };

  main.querySelectorAll("[data-category]").forEach((button) => {
    button.addEventListener("click", () => {
      state.category = button.dataset.category;
      state.page = 1;
      void refresh();
    });
  });
  main.querySelectorAll("[data-filter]").forEach((input) => {
    input.addEventListener(input.dataset.filter === "search" ? "input" : "change", () => {
      if (input.dataset.filter === "status") state.status = input.value;
      if (input.dataset.filter === "level") state.level = input.value;
      if (input.dataset.filter === "dateFrom") state.dateFrom = input.value;
      if (input.dataset.filter === "dateTo") state.dateTo = input.value;
      if (input.dataset.filter === "search") state.search = input.value;
      state.page = 1;
      if (state.searchTimer) window.clearTimeout(state.searchTimer);
      if (input.dataset.filter === "search") {
        state.searchTimer = window.setTimeout(() => void refresh(), 250);
      } else {
        void refresh();
      }
    });
  });
  pagination.addEventListener("click", (event) => {
    const button = event.target.closest("[data-page]");
    if (!button || button.disabled) return;
    state.page = Number(button.dataset.page);
    void refresh();
  });
  list.addEventListener("click", async (event) => {
    const button = event.target.closest("[data-action]");
    if (!button) return;
    const id = button.dataset.alertId;
    if (button.dataset.action === "expand") {
      state.expanded.has(id) ? state.expanded.delete(id) : state.expanded.add(id);
      paint();
      return;
    }
    button.disabled = true;
    try {
      if (button.dataset.action === "read") await markAlertRead(id);
      if (button.dataset.action === "acknowledge") await acknowledgeAlert(id);
      if (button.dataset.action === "resolve") await resolveAlert(id);
      notify(
        button.dataset.action === "read"
          ? "Alert marked as read."
          : button.dataset.action === "acknowledge"
            ? "Alert acknowledged."
            : "Alert resolved.",
      );
      document.dispatchEvent(new CustomEvent("app:alerts-updated"));
      await refresh();
    } catch (error) {
      button.disabled = false;
      notify(error.message || "The alert could not be updated.", "error");
    }
  });
  main.querySelector(".mark-read").addEventListener("click", async (event) => {
    const button = event.currentTarget;
    button.disabled = true;
    try {
      await markAllRead();
      notify("All alerts marked as read.");
      document.dispatchEvent(new CustomEvent("app:alerts-updated"));
      await refresh();
    } catch (error) {
      button.disabled = false;
      notify(error.message || "Alerts could not be updated.", "error");
    }
  });
  main.querySelector(".alert-rules")?.addEventListener("click", () => {
    openRules(main, state.rules, user, (next) => {
      state.rules = next;
      document.dispatchEvent(new CustomEvent("app:alerts-updated"));
      void refresh();
    });
  });
  paint();
}

function alertCard(alert, isExpanded) {
  const ageMinutes = Math.max(0, Math.floor((Date.now() - new Date(alert.createdAt).getTime()) / 60000));
  const age = Number.isFinite(ageMinutes)
    ? ageMinutes < 60
      ? `${ageMinutes} min ago`
      : `${Math.floor(ageMinutes / 60)} hrs ago`
    : "Time unavailable";
  const score = Number.isFinite(Number(alert.score)) ? Number(alert.score).toFixed(2) : "—";
  const createdAt = alert.createdAt
    ? new Date(alert.createdAt).toLocaleString("en-PH", { timeZone: "Asia/Manila" })
    : "Time unavailable";
  const actions = [
    !alert.read
      ? `<button class="button button-secondary button-sm" type="button" data-action="read" data-alert-id="${esc(alert.id)}">Mark read</button>`
      : "",
    alert.status === "open"
      ? `<button class="button button-secondary button-sm" type="button" data-action="acknowledge" data-alert-id="${esc(alert.id)}">Acknowledge</button>`
      : "",
    alert.status !== "resolved"
      ? `<button class="button button-danger-secondary button-sm" type="button" data-action="resolve" data-alert-id="${esc(alert.id)}">Resolve</button>`
      : "",
    alert.areaId
      ? `<a class="button button-primary button-sm" href="risk-map.html?area=${encodeURIComponent(alert.areaId)}">View on map</a>`
      : "",
  ].filter(Boolean).join("");
  const details = isExpanded
    ? `<div class="alert-expanded"><p>Risk score at trigger: <b>${score}</b> · Threshold: ${esc(alert.threshold)}</p><p>Subject: ${esc(alert.area || alert.subject?.name || "Barangay")}</p><p>Created: ${esc(createdAt)}</p>${alert.acknowledgedAt ? `<p>Acknowledged by ${esc(alert.acknowledgedBy || "a user")} at ${esc(new Date(alert.acknowledgedAt).toLocaleString("en-PH", { timeZone: "Asia/Manila" }))}</p>${alert.acknowledgmentNote ? `<p>Note: ${esc(alert.acknowledgmentNote)}</p>` : ""}` : ""}${alert.resolvedAt ? `<p>Resolved at ${esc(new Date(alert.resolvedAt).toLocaleString("en-PH", { timeZone: "Asia/Manila" }))}</p>` : ""}</div>`
    : "";
  const statusLabel = alert.status === "acknowledged"
    ? `<span class="alert-status-pill is-acknowledged">Acknowledged${alert.acknowledgedBy ? ` · ${esc(alert.acknowledgedBy)}` : ""}</span>`
    : alert.status === "resolved"
      ? '<span class="alert-status-pill is-resolved">Resolved</span>'
      : '<span class="alert-status-pill is-open">Open</span>';
  return `<article class="card operational-alert ${alert.read ? "" : "is-unread"} level-${esc(alert.level)}">
    <span class="alert-icon-tile">${iconSvg("bell", 16)}</span>
    <div class="alert-body">
      <div class="alert-eyebrow">RISK ALERT · ${esc(age.toUpperCase())}</div>
      <div class="alert-title-line"><h2>${esc(alert.message)}</h2>${alert.read ? "" : '<i class="alert-unread-dot" aria-label="Unread"></i>'}</div>
      <div class="alert-meta-line">${statusLabel}<span>${esc(alert.area || alert.subject?.name || "Barangay")}</span></div>
      ${details}
      <button class="alert-expand-button" type="button" data-action="expand" data-alert-id="${esc(alert.id)}" aria-expanded="${isExpanded}">${isExpanded ? "Hide details" : "Show details"}</button>
    </div>
    <div class="alert-score"><strong>${score}</strong><small>risk score</small></div>
    <div class="alert-actions">${actions}</div>
  </article>`;
}

function notify(message, type = "success") {
  document.dispatchEvent(new CustomEvent("app:toast", {
    bubbles: true,
    detail: { message, type },
  }));
}

function openRules(main, current, user, onUpdate) {
  const rules = structuredClone(current);
  const emailConfigured = rules.emailConfigured !== false;
  const isAdmin = user?.role === "admin";
  const content = document.createElement("div");
  content.className = "alert-rules-content";
  content.innerHTML = `<section class="rule-thresholds" aria-label="Risk score thresholds"><span class="eyebrow">RISK SCORE THRESHOLDS</span>${[["moderateThreshold", "Moderate", 20, 70], ["highThreshold", "High", 40, 85], ["veryHighThreshold", "Very high", 60, 95]].map(([key, label, min, max]) => `<label class="slider-field rule-threshold-row"><b>${label}</b><input type="range" data-rule="${key}" min="${min}" max="${max}" value="${rules[key]}" style="--range-progress:${((rules[key] - min) / (max - min)) * 100}%"><output class="rule-value">${rules[key]}</output></label>`).join("")}</section>
  <section class="rule-section"><span class="eyebrow">NOTIFICATION CHANNELS</span>${[["inApp", "In-app notifications"], ["email", "Email"], ["sms", "SMS"]].map(([key, label]) => `<div class="rule-toggle"><span class="rule-channel-label"><b>${label}</b>${key === "sms" ? '<small class="coming-later">Coming later</small>' : ""}${key === "email" && !emailConfigured ? '<small class="email-config-note">Email is not configured on the server</small>' : ""}</span><button type="button" role="switch" aria-label="${label}" aria-checked="${rules.channels[key]}" class="toggle ${rules.channels[key] ? "is-on" : ""}" data-channel="${key}" ${(key === "inApp" || (key === "email" && emailConfigured)) ? "" : "disabled"}><span></span></button></div>`).join("")}<div class="email-rule-settings" data-email-settings ${rules.channels.email ? "" : "hidden"}><label class="email-rule-field">Minimum severity<select class="ui-form-control" data-email-severity ${emailConfigured ? "" : "disabled"}><option value="high" ${rules.emailMinimumSeverity === "high" ? "selected" : ""}>High</option><option value="critical" ${rules.emailMinimumSeverity === "critical" ? "selected" : ""}>Critical</option></select></label><label class="email-rule-field">Cooldown<select class="ui-form-control" data-email-cooldown ${emailConfigured ? "" : "disabled"}>${[[1, "1h"], [6, "6h"], [12, "12h"], [24, "24h"]].map(([value, label]) => `<option value="${value}" ${Number(rules.emailCooldownHours) === value ? "selected" : ""}>${label}</option>`).join("")}</select></label></div><div class="rule-toggle"><b>Quiet hours</b><button type="button" role="switch" aria-label="Quiet hours" aria-checked="${rules.quietHours}" class="toggle ${rules.quietHours ? "is-on" : ""}" data-quiet><span></span></button></div></section>
  <section class="rule-section"><span class="eyebrow">RECIPIENT ROLES</span><div class="role-recipient-grid">${["admin", "operations", "prevention", "analyst"].map((role) => `<label class="checkbox-label"><input type="checkbox" data-recipient="${role}" ${rules.recipients[role] ? "checked" : ""}>${role[0].toUpperCase() + role.slice(1)}</label>`).join("")}</div></section>`;
  const footer = document.createElement("footer");
  footer.className = "rules-actions modal-fixed-footer";
  footer.innerHTML = `${isAdmin ? `<button type="button" class="button button-secondary test-email" ${emailConfigured ? "" : "disabled"}>Send test email</button>` : ""}<button type="button" class="button button-secondary cancel-rules">Cancel</button><button type="button" class="button button-primary save-rules">Save rules</button>`;
  const close = openOverlay({
    title: "Alert rules",
    subtitle: "Choose risk thresholds and who receives in-app alerts.",
    content,
    footer,
  });
  document.querySelector(".modal-panel")?.classList.add("alert-rules-modal");
  const backdrop = document.querySelector(".modal-panel.alert-rules-modal")?.parentElement;
  backdrop?.addEventListener("mousedown", (event) => {
    if (event.target === backdrop) event.preventDefault();
  });
  footer.querySelector(".cancel-rules").addEventListener("click", close);
  content.querySelectorAll("[data-rule]").forEach((input) => input.addEventListener("input", () => {
    const key = input.dataset.rule;
    const raw = Number(input.value);
    const value = key === "moderateThreshold"
      ? Math.min(raw, rules.highThreshold - 1)
      : key === "highThreshold"
        ? Math.max(rules.moderateThreshold + 1, Math.min(raw, rules.veryHighThreshold - 1))
        : Math.max(rules.highThreshold + 1, raw);
    rules[key] = value;
    input.value = String(value);
    input.parentElement.querySelector(".rule-value").textContent = String(value);
    const min = Number(input.min);
    const max = Number(input.max);
    input.style.setProperty("--range-progress", `${((value - min) / (max - min)) * 100}%`);
  }));
  content.querySelectorAll("[data-channel]").forEach((button) => button.addEventListener("click", () => {
    const next = button.getAttribute("aria-checked") !== "true";
    button.setAttribute("aria-checked", String(next));
    button.classList.toggle("is-on", next);
    rules.channels[button.dataset.channel] = next;
    if (button.dataset.channel === "email") {
      content.querySelector("[data-email-settings]").hidden = !next;
    }
  }));
  content.querySelector("[data-email-severity]").addEventListener("change", (event) => {
    rules.emailMinimumSeverity = event.currentTarget.value;
  });
  content.querySelector("[data-email-cooldown]").addEventListener("change", (event) => {
    rules.emailCooldownHours = Number(event.currentTarget.value);
  });
  content.querySelector("[data-quiet]").addEventListener("click", (event) => {
    const button = event.currentTarget;
    const next = button.getAttribute("aria-checked") !== "true";
    button.setAttribute("aria-checked", String(next));
    button.classList.toggle("is-on", next);
    rules.quietHours = next;
  });
  content.querySelectorAll("[data-recipient]").forEach((input) => input.addEventListener("change", () => {
    rules.recipients[input.dataset.recipient] = input.checked;
  }));
  footer.querySelector(".test-email")?.addEventListener("click", async (event) => {
    const button = event.currentTarget;
    button.disabled = true;
    try {
      const result = await sendAlertTestEmail();
      notify(result.message || "Test email sent.");
    } catch (error) {
      notify(error.message || "Test email could not be sent.", "error");
    } finally {
      button.disabled = !emailConfigured;
    }
  });
  footer.querySelector(".save-rules").addEventListener("click", async (event) => {
    const button = event.currentTarget;
    button.disabled = true;
    try {
      const payload = { ...rules };
      delete payload.emailConfigured;
      await saveAlertRules(payload);
      onUpdate(rules);
      close();
      notify("Alert rules saved.");
    } catch (error) {
      button.disabled = false;
      notify(error.message || "Alert rules could not be saved.", "error");
    }
  });
}
