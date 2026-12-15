import { getCurrentUser } from "./core/auth.js?v=2026-12-15-10-40";
import { canAccessRoute } from "./core/permissions.js?v=2026-12-15-10-40";
import { renderLayout } from "./core/layout.js?v=2026-12-15-10-40";
import { titleForPage, goTo } from "./core/router.js?v=2026-12-15-10-40";
import { iconSvg } from "./ui/icons.js?v=2026-12-15-10-40";

const body = document.body;
const shell = document.getElementById("app-shell");
const page = body.dataset.page;
const pageModuleVersion = "2026-12-15-10-40";
const uiConsistencyStyles = document.createElement("link");
uiConsistencyStyles.rel = "stylesheet";
uiConsistencyStyles.href = "assets/css/ui-consistency.css?v=2026-12-15-10-40";
const uiStylesReady = new Promise((resolve, reject) => {
  uiConsistencyStyles.addEventListener("load", resolve, { once: true });
  uiConsistencyStyles.addEventListener("error", reject, { once: true });
});
const skipLink = document.createElement("a");
skipLink.className = "skip-to-content";
skipLink.href = "#page-content";
skipLink.textContent = "Skip to content";
body.prepend(skipLink);
if (!document.getElementById("phase4-notifications-css")) {
  const notificationStyles = document.createElement("link");
  notificationStyles.id = "phase4-notifications-css";
  notificationStyles.rel = "stylesheet";
  notificationStyles.href = "assets/css/phase4-notifications.css?v=2026-12-15-10-40";
  document.head.append(notificationStyles);
}
const standalone = ["login", "404"].includes(page);
const pagePath = `/${page}`;

document.documentElement.lang = "en-PH";
document.title = `${titleForPage(page)} · SigaTacloban`;

document.head.append(uiConsistencyStyles);

document.addEventListener("app:toast", (event) => {
  let stack = document.querySelector(".toast-stack");
  if (!stack) {
    stack = document.createElement("div");
    stack.className = "toast-stack";
    stack.setAttribute("role", "status");
    stack.setAttribute("aria-live", "polite");
    stack.setAttribute("aria-atomic", "false");
    document.body.append(stack);
  }
  const toast = document.createElement("div");
  toast.className = `toast toast-${event.detail?.type || "info"}`;
  const message = document.createElement("span");
  message.textContent = String(event.detail?.message || "");
  toast.append(message);
  if (typeof event.detail?.onAction === "function") {
    const action = document.createElement("button");
    action.type = "button";
    action.className = "toast-action";
    action.textContent = String(event.detail.actionLabel || "Retry");
    action.addEventListener("click", () => {
      action.disabled = true;
      Promise.resolve(event.detail.onAction()).finally(() => toast.remove());
    });
    toast.append(action);
  }
  const dismiss = document.createElement("button");
  dismiss.type = "button";
  dismiss.className = "toast-dismiss";
  dismiss.setAttribute("aria-label", "Dismiss notification");
  dismiss.innerHTML = iconSvg("close", 16);
  dismiss.addEventListener("click", () => toast.remove());
  toast.append(dismiss);
  stack.append(toast);
  window.setTimeout(() => toast.remove(), 5000);
});

function showSessionError() {
  shell.innerHTML = '<main class="page-content"><div class="query-error" role="alert"><b>Your session could not be verified. Check the connection and retry.</b><button type="button" class="button button-primary">Retry</button></div></main>';
  shell.querySelector("button").addEventListener("click", () => window.location.reload());
}

window.addEventListener("pageshow", async (event) => {
  if (!event.persisted || page === "login" || page === "index") return;

  shell.hidden = true;
  try {
    const user = await getCurrentUser({ redirectOnUnauthorized: false });
    if (!standalone && page !== "403" && !canAccessRoute(user.role, pagePath)) {
      window.location.replace("403.html");
      return;
    }
    shell.hidden = false;
  } catch (error) {
    if (error.status === 401) {
      window.location.replace("login.html");
      return;
    }
    console.error("Unable to reverify the session after returning to this page.", error);
    shell.hidden = false;
    showSessionError();
  }
});

async function initialize() {
  let user;
  if (page === "login" || page === "index") {
    try {
      user = await getCurrentUser({ redirectOnUnauthorized: false });
      goTo("dashboard.html");
      return;
    } catch (error) {
      if (error.status !== 401) console.error("Unable to verify an existing session.", error);
    }
    if (page === "index") {
      goTo("login.html");
      return;
    }
    const { mount } = await import("./pages/login.js?v=2026-12-15-10-40");
    mount(document.getElementById("page-content"));
    return;
  }

  try {
    user = await getCurrentUser();
  } catch (error) {
    if (error.status === 401) return;
    console.error("Unable to verify the current user.", error);
    showSessionError();
    return;
  }

  if (page === "404" && !user) {
    window.location.replace("login.html");
    return;
  }
  if (!standalone && page !== "403" && !canAccessRoute(user.role, pagePath)) {
    window.location.replace("403.html");
    return;
  }
  if (page === "404") {
    const { mount } = await import("./pages/errors.js?v=2026-12-15-10-40");
    mount(document.getElementById("page-content"), page);
    return;
  }

  renderLayout(shell, page, user);
  const main = document.getElementById("page-content");
  if (page === "risk-map") main.classList.add("page-map");
  if (page === "403") {
    const { mount } = await import("./pages/errors.js?v=2026-12-15-10-40");
    mount(main, page);
  } else if (["dashboard", "risk-map", "weather", "trends", "what-if", "ml-evaluation", "incidents", "coverage", "alerts", "reports", "users"].includes(page)) {
    const { mount } = await import(`./pages/${page}.js?v=${pageModuleVersion}`);
    await mount(main, user);
  } else {
    window.location.replace("404.html");
  }
}

await uiStylesReady;
await initialize();
