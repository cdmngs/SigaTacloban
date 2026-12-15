import { listUsers, addUser, updateUser, resetUserPassword } from "../api/users.js?v=2026-12-15-10-40";
import { roleLabels, rolePermissions } from "../core/permissions.js?v=2026-12-15-10-40";
import { openOverlay } from "../ui/overlays.js?v=2026-12-15-10-40";
import { escapeHtml } from "../utils/dom.js?v=2026-12-15-10-40";
import { iconSvg } from "../ui/icons.js?v=2026-12-15-10-40";

const styles = ["phase4-pages.css", "users.css"];
const roles = Object.keys(rolePermissions);
const capabilityDefinitions = [
  { group: "Overview", key: "dashboardMap", label: "Dashboard & map" },
  { group: "Analysis", key: "modelEvaluation", label: "Model evaluation" },
  { group: "Analysis", key: "runWhatIf", label: "Run What-If" },
  { group: "Operations", key: "manageIncidents", label: "Manage incidents" },
  { group: "Operations", key: "generateReports", label: "Generate reports" },
  { group: "Operations", key: "stationPlanning", label: "Station planning" },
  { group: "Admin", key: "userManagement", label: "User management" },
  { group: "Admin", key: "alertRules", label: "Alert rules" },
];
const capabilities = capabilityDefinitions.filter(({ key }) =>
  Object.values(rolePermissions).some(({ capabilities: values }) => Object.hasOwn(values, key)),
);
const capabilityGroups = [...new Set(capabilities.map(({ group }) => group))]
  .map((group) => ({ group, items: capabilities.filter((item) => item.group === group) }));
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

function initials(name) {
  const parts = String(name).trim().split(/\s+/).filter(Boolean);
  return parts.length > 1
    ? `${parts[0][0]}${parts[1][0]}`.toUpperCase()
    : (parts[0] || "").slice(0, 2).toUpperCase();
}

function lastActiveDisplay(user) {
  const rawTimestamp = user.lastActiveAt;
  const date = rawTimestamp ? new Date(rawTimestamp) : null;
  if (!date || !Number.isFinite(date.getTime())) return { text: "Not recorded", title: "" };

  const parts = Object.fromEntries(new Intl.DateTimeFormat("en-GB", {
    timeZone: "Asia/Manila",
    day: "2-digit",
    month: "2-digit",
    year: "numeric",
    hour: "2-digit",
    minute: "2-digit",
    hourCycle: "h23",
  }).formatToParts(date).map(({ type, value }) => [type, value]));
  const full = `${parts.day}/${parts.month}/${parts.year} · ${parts.hour}:${parts.minute}`;
  const dayValue = (value) => Date.UTC(Number(value.year), Number(value.month) - 1, Number(value.day));
  const difference = Math.floor((dayValue(Object.fromEntries(
    new Intl.DateTimeFormat("en-GB", {
      timeZone: "Asia/Manila",
      day: "2-digit",
      month: "2-digit",
      year: "numeric",
    }).formatToParts(new Date()).map(({ type, value }) => [type, value]),
  )) - dayValue(parts)) / 86400000);

  if (difference === 0) return { text: `Today, ${parts.hour}:${parts.minute}`, title: full };
  if (difference === 1) return { text: `Yesterday, ${parts.hour}:${parts.minute}`, title: full };
  return { text: `${parts.day}/${parts.month}/${parts.year}`, title: full };
}

export async function mount(main, user) {
  ensureStyles();
  main.innerHTML = `<div class="phase4-page phase4-loading">
    <div class="skeleton phase4-title-skeleton"></div>
    <div class="user-stats">${Array.from({ length: 4 }, () => '<div class="skeleton"></div>').join("")}</div>
    <div class="card surface-card users-skeleton">
      <div class="skeleton"></div>
      <div class="skeleton"></div>
    </div>
  </div>`;
  try {
    const users = await listUsers();
    render(main, user, users);
  } catch (error) {
    main.innerHTML = `<div class="phase4-page">
      <div class="query-error users-load-error" role="alert">
        <div><b>User directory could not be loaded.</b><p>${esc(error.message || "Check the connection, then try again.")}</p></div>
        <button type="button" class="button button-primary">Retry</button>
      </div>
    </div>`;
    main.querySelector("button").addEventListener("click", () => mount(main, user));
  }
}

function render(main, currentUser, initialUsers) {
  let users = initialUsers;
  let search = "";
  let filter = "all";
  let statusFilter = "all";
  let page = 1;
  let pageSize = 10;
  let sortKey = "name";
  let sortDirection = "asc";
  let menuId = null;
  let activeTab = window.location.hash === "#roles" ? "roles" : "users";
  const currentEmail = String(currentUser?.email ?? "").toLowerCase();
  const currentId = String(currentUser?.id ?? "");

  if (currentUser?.role !== "admin") {
    main.innerHTML = `<div class="phase4-page forbidden-user-page">
      <div class="forbidden-user-card">
        <span class="eyebrow">ADMINISTRATION</span>
        <h1>User management</h1>
        <p>Only the BFP Administrator can manage users and permissions.</p>
        <a class="button button-secondary" href="dashboard.html">Return to dashboard</a>
      </div>
    </div>`;
    return;
  }

  const filtered = () => {
    const query = search.trim().toLowerCase();
    return users.filter((item) => {
      const haystack = `${item.name} ${item.email} ${item.role} ${roleLabels[item.role] ?? ""} ${item.stationUnit ?? ""}`.toLowerCase();
      const matchesSearch = !query || haystack.includes(query);
      const matchesRole = filter === "all" || item.role === filter;
      const matchesStatus = statusFilter === "all"
        || (statusFilter === "active" ? item.active : !item.active);
      return matchesSearch && matchesRole && matchesStatus;
    });
  };

  const sortedRows = () => {
    const direction = sortDirection === "asc" ? 1 : -1;
    return filtered().sort((left, right) => {
      let comparison = 0;
      if (sortKey === "lastActive") {
        comparison = (Date.parse(left.lastActiveAt ?? "") || 0) - (Date.parse(right.lastActiveAt ?? "") || 0);
      } else if (sortKey === "active") {
        comparison = Number(Boolean(left.active)) - Number(Boolean(right.active));
      } else {
        const values = {
          name: [left.name, right.name],
          role: [roleLabels[left.role] ?? left.role, roleLabels[right.role] ?? right.role],
          stationUnit: [left.stationUnit ?? "", right.stationUnit ?? ""],
        }[sortKey];
        comparison = String(values[0]).localeCompare(String(values[1]), "en", { sensitivity: "base", numeric: true });
      }
      return comparison * direction;
    });
  };

  const closeMenu = (restoreFocus = false) => {
    const trigger = [...main.querySelectorAll("[data-menu]")].find((button) => button.dataset.menu === menuId);
    main.querySelector('[role="menu"]')?.remove();
    document.querySelectorAll(".user-row-popup").forEach((popup) => popup.remove());
    trigger?.closest(".user-row-menu")?.classList.remove("is-menu-open");
    trigger?.setAttribute("aria-expanded", "false");
    menuId = null;
    if (restoreFocus) trigger?.focus();
  };

  const reloadUsers = async (focusUserId = null) => {
    users = await listUsers();
    page = 1;
    menuId = null;
    paint();
    if (focusUserId !== null) {
      [...main.querySelectorAll("[data-menu]")].find((button) => button.dataset.menu === String(focusUserId))?.focus();
    }
  };

  const switchTab = (tab) => {
    activeTab = tab;
    page = 1;
    menuId = null;
    const suffix = tab === "roles" ? "#roles" : "";
    window.history.replaceState(null, "", `${window.location.pathname}${window.location.search}${suffix}`);
    paint();
    main.querySelector(`[data-tab="${tab}"]`)?.focus();
  };

  const permissionMatrix = () => {
    // TODO: Add role descriptions to rolePermissions before rendering role-specific descriptions or tooltips.
    const roleCounts = Object.fromEntries(roles.map((role) => [
      role,
      users.filter((item) => item.role === role).length,
    ]));
    const header = `<thead><tr><th scope="col"><span class="eyebrow">Capability</span></th>${roles.map((role) => {
      const description = rolePermissions[role].description;
      return `<th scope="col"${description ? ` title="${esc(description)}"` : ""}>
        <span class="ranking-name">${esc(roleLabels[role])}</span><small class="ranking-subtext">${roleCounts[role]} ${roleCounts[role] === 1 ? "user" : "users"}</small>
      </th>`;
    }).join("")}</tr></thead>`;
    const body = capabilityGroups.map(({ group, items }) => `
      <tbody>
        <tr class="permission-group"><th colspan="${roles.length + 1}" scope="colgroup"><span class="eyebrow">${esc(group)}</span></th></tr>
        ${items.map(({ key, label }) => `<tr>
          <th scope="row">${esc(label)}</th>
          ${roles.map((role) => rolePermissions[role].capabilities[key] === true
            ? `<td><span class="permission-yes"><span class="sr-only">Allowed</span>${iconSvg("check", 18)}</span></td>`
            : `<td><span class="permission-no"><span class="sr-only">Not allowed</span>${iconSvg("minus", 14)}</span></td>`).join("")}
        </tr>`).join("")}
      </tbody>`).join("");
    return `<section class="card surface-card permissions-card">
      <header class="permissions-heading">
        <div class="ranking-heading"><span class="eyebrow">ACCESS CONTROL</span><h2>Roles &amp; permissions</h2>
        <p>Read-only capabilities from the shared application access configuration.</p></div>
        <span class="ui-neutral-pill account-count">${roles.length} configured roles</span>
      </header>
      <div class="permissions-table-wrap"><table class="permissions-table">${header}${body}</table></div>
      <p class="permissions-legend">
        <span><i class="legend-check">${iconSvg("check", 14)}</i>Allowed</span>
        <span><i class="legend-minus">${iconSvg("minus", 12)}</i>Not allowed</span>
      </p>
    </section>`;
  };

  const sortButton = (key, label) => {
    const active = sortKey === key;
    const arrow = !active ? "↕" : sortDirection === "asc" ? "↑" : "↓";
    return `<button type="button" class="sort-button sort-header${active ? " is-active" : ""}"
      data-sort="${key}" aria-label="Sort by ${esc(label)}${active ? `, ${sortDirection === "asc" ? "ascending" : "descending"}` : ""}"
      aria-pressed="${active}">${esc(label)}<span aria-hidden="true">${arrow}</span></button>`;
  };

  const paint = () => {
    document.querySelectorAll(".user-row-popup").forEach((popup) => popup.remove());
    const rows = sortedRows();
    const pageCount = Math.max(1, Math.ceil(rows.length / pageSize));
    page = Math.min(page, pageCount);
    const visible = rows.slice((page - 1) * pageSize, page * pageSize);
    const active = users.filter((item) => item.active).length;
    const inactive = users.length - active;
    const administrators = users.filter((item) => item.role === "admin").length;
    const noFilters = !search && filter === "all" && statusFilter === "all";
    const hasFilters = !noFilters;
    const cards = [
      [users.length, "Total users", "All accounts", "users", "all", noFilters],
      [active, "Active users", "Can sign in", "users", "active", filter === "all" && statusFilter === "active" && !search],
      [inactive, "Inactive users", "Sign-in disabled", "users", "inactive", filter === "all" && statusFilter === "inactive" && !search],
      [administrators, "Administrators", "BFP Administrator accounts", "shield", "admins", filter === "admin" && statusFilter === "all" && !search],
    ];
    const controls = `<div class="user-controls">
      <label class="user-search ui-search-control">${iconSvg("search", 16)}<span class="sr-only">Search users</span>
        <input type="search" placeholder="Search name, email or station" value="${esc(search)}" autocomplete="off">
      </label>
      <label><span class="sr-only">Filter by role</span><select class="ui-form-control role-filter">
        <option value="all">All roles</option>
        ${roles.map((role) => `<option value="${esc(role)}" ${role === filter ? "selected" : ""}>${esc(roleLabels[role])}</option>`).join("")}
      </select></label>
      <label><span class="sr-only">Filter by status</span><select class="ui-form-control status-filter">
        <option value="all" ${statusFilter === "all" ? "selected" : ""}>All statuses</option>
        <option value="active" ${statusFilter === "active" ? "selected" : ""}>Active</option>
        <option value="inactive" ${statusFilter === "inactive" ? "selected" : ""}>Inactive</option>
      </select></label>
      <label class="user-mobile-sort"><span class="sr-only">Sort users by</span><select class="ui-form-control sort-filter">
        ${[["name", "Name"], ["role", "Role"], ["stationUnit", "Station / unit"], ["lastActive", "Last active"], ["active", "Status"]]
          .map(([value, label]) => `<option value="${value}" ${sortKey === value ? "selected" : ""}>Sort: ${label}</option>`).join("")}
      </select></label>
      <button type="button" class="sort-direction user-mobile-sort" data-sort-direction aria-label="Sort ${sortDirection === "asc" ? "descending" : "ascending"}">
        ${sortDirection === "asc" ? "A–Z ↑" : "Z–A ↓"}
      </button>
      ${hasFilters ? '<button type="button" class="button button-quiet clear-filters">Clear filters</button>' : ""}
    </div>`;
    const userContent = visible.length === 0
      ? `<div class="empty-state users-empty-state">
          <b class="ranking-name">${rows.length === 0 && !hasFilters ? "No user accounts yet" : "No users match these filters"}</b>
          <small class="ranking-subtext">${rows.length === 0 && !hasFilters ? "Add an authorized BFP user to get started." : "Adjust or clear the current search and filters."}</small>
          <div>${hasFilters ? '<button type="button" class="button button-secondary clear-filters">Clear filters</button>' : ""}
          ${rows.length === 0 && !hasFilters ? '<button type="button" class="button button-primary add-empty-user">Add user</button>' : ""}</div>
        </div>`
      : window.matchMedia("(max-width: 767px)").matches
        ? `<div class="user-mobile-list">${visible.map((item) => mobileUser(item, currentEmail, currentId, menuId, users)).join("")}</div>`
        : `<div class="user-table-scroll"><table class="user-table">
          <thead><tr>
            <th>${sortButton("name", "User")}</th>
            <th>${sortButton("role", "Role")}</th>
            <th>${sortButton("stationUnit", "Station / unit")}</th>
            <th>${sortButton("lastActive", "Last active")}</th>
            <th>${sortButton("active", "Status")}</th>
            <th><span class="sr-only">Actions</span></th>
          </tr></thead>
          <tbody>${visible.map((item, index) => tableUser(item, currentEmail, currentId, menuId, index >= visible.length - 2, users)).join("")}</tbody>
        </table></div>`;
    const pagination = rows.length > 0 && users.length > 10
      ? `<footer class="user-pagination">
          <small>Showing ${(page - 1) * pageSize + 1}–${Math.min(page * pageSize, rows.length)} of ${rows.length}</small>
          <div class="user-page-controls">
            <label><span class="sr-only">Rows per page</span><select class="ui-form-control page-size">
              ${[10, 25, 50].map((size) => `<option value="${size}" ${pageSize === size ? "selected" : ""}>${size} per page</option>`).join("")}
            </select></label>
            ${pageCount > 1 ? `<div class="page-nav">
              <button type="button" class="icon-button" aria-label="Previous page" ${page <= 1 ? "disabled" : ""} data-page="${page - 1}">${iconSvg("chevronLeft", 16)}</button>
              <span>Page ${page} of ${pageCount}</span>
              <button type="button" class="icon-button" aria-label="Next page" ${page >= pageCount ? "disabled" : ""} data-page="${page + 1}">${iconSvg("chevronRight", 16)}</button>
            </div>` : ""}
          </div>
        </footer>`
      : pageCount > 1
        ? `<footer class="user-pagination"><small>Showing ${(page - 1) * pageSize + 1}–${Math.min(page * pageSize, rows.length)} of ${rows.length}</small>
          <div class="page-nav"><button type="button" class="icon-button" aria-label="Previous page" ${page <= 1 ? "disabled" : ""} data-page="${page - 1}">${iconSvg("chevronLeft", 16)}</button>
            <span>Page ${page} of ${pageCount}</span><button type="button" class="icon-button" aria-label="Next page" ${page >= pageCount ? "disabled" : ""} data-page="${page + 1}">${iconSvg("chevronRight", 16)}</button>
          </div></footer>`
        : "";

    main.innerHTML = `<div class="phase3-page phase4-page users-page">
      <header class="phase3-heading phase4-heading">
        <div><span class="eyebrow">ADMINISTRATION</span><h1>User management</h1><p>Manage access, roles and account status.</p></div>
        <button type="button" class="button button-primary add-user">${iconSvg("plus", 16)}Add user</button>
      </header>
      <div class="user-stats">${cards.map(([value, label, detail, _icon, key, selected]) => `
        <button type="button" class="card surface-card trend-kpi trend-neutral user-stat user-stat-${key}${selected ? " is-selected" : ""}" data-kpi="${key}" aria-pressed="${selected}">
          <small>${label}</small><strong>${value}</strong><span>${detail}</span>
        </button>`).join("")}
      </div>
      <nav class="user-tabs" aria-label="User administration sections">
        <button type="button" class="${activeTab === "users" ? "is-active" : ""}" data-tab="users" aria-selected="${activeTab === "users"}">Users <span class="ui-neutral-pill">${users.length}</span></button>
        <button type="button" class="${activeTab === "roles" ? "is-active" : ""}" data-tab="roles" aria-selected="${activeTab === "roles"}">Roles &amp; permissions <span class="ui-neutral-pill">${roles.length}</span></button>
      </nav>
      ${activeTab === "users" ? `<section class="card surface-card users-table-card" aria-label="User accounts">
        <header><div class="users-card-title"><span class="eyebrow">USER ACCOUNTS</span>
          <div class="users-card-subtitle"><h2>All users</h2><span class="ui-neutral-pill account-count">${rows.length} ${rows.length === 1 ? "account" : "accounts"}</span></div>
        </div>${controls}</header>
        ${userContent}${pagination}
      </section>` : permissionMatrix()}
    </div>`;

    const menuPopup = main.querySelector(".user-row-menu [role='menu']");
    if (menuPopup && menuId !== null) {
      const trigger = [...main.querySelectorAll("[data-menu]")].find((button) => button.dataset.menu === menuId);
      if (trigger) {
        trigger.closest(".user-row-menu")?.classList.add("is-menu-open");
        menuPopup.classList.add("user-row-popup");
        document.body.append(menuPopup);
        positionOpenMenu();
        menuPopup.querySelector("[data-edit]")?.addEventListener("click", () => {
          const item = users.find((candidate) => candidate.id === menuId);
          if (!item) return;
          closeMenu(true);
          openUserForm(main, item, async (values) => {
            await updateUser(item.id, values);
            await reloadUsers();
          }, currentUser, users);
        });
        menuPopup.querySelectorAll("[data-action]").forEach((button) => button.addEventListener("click", () => {
          const item = users.find((candidate) => candidate.id === menuId);
          if (!item) return;
          const action = button.dataset.action;
          closeMenu(true);
          if (action === "reset") {
            runAction(main, item, action, () => {}, () => {
              confirmUserAction(main, "Reset password?", `Set a new password for ${item.name}?`, "Continue", () => openPasswordReset(main, item));
            });
          } else if (action === "deactivate") {
            confirmUserAction(main, "Deactivate user?", `${item.name} will no longer be able to sign in.`, "Deactivate user", async () => {
              await updateUser(item.id, { active: false });
              await reloadUsers(item.id);
            }, `${item.name} was deactivated.`);
          } else if (action === "activate") {
            void updateUser(item.id, { active: true })
              .then(() => reloadUsers(item.id))
              .then(() => toast(main, `${item.name} is active again.`))
              .catch((error) => toast(main, error.message || "User status could not be updated.", "error"));
          }
        }));
      }
    }

    main.querySelector(".add-user")?.addEventListener("click", openAddForm);
    main.querySelector(".add-empty-user")?.addEventListener("click", openAddForm);
    main.querySelectorAll("[data-tab]").forEach((button) => button.addEventListener("click", () => switchTab(button.dataset.tab)));
    main.querySelectorAll("[data-kpi]").forEach((button) => button.addEventListener("click", () => {
      search = "";
      filter = button.dataset.kpi === "admins" ? "admin" : "all";
      statusFilter = button.dataset.kpi === "active" || button.dataset.kpi === "inactive" ? button.dataset.kpi : "all";
      menuId = null;
      page = 1;
      if (activeTab !== "users") {
        activeTab = "users";
        window.history.replaceState(null, "", `${window.location.pathname}${window.location.search}`);
      }
      paint();
    }));
    main.querySelector(".user-search input")?.addEventListener("input", (event) => {
      search = event.target.value;
      page = 1;
      menuId = null;
      const position = search.length;
      paint();
      const input = main.querySelector(".user-search input");
      input.focus();
      input.setSelectionRange(position, position);
    });
    main.querySelector(".role-filter")?.addEventListener("change", (event) => {
      filter = event.target.value;
      page = 1;
      menuId = null;
      paint();
    });
    main.querySelector(".status-filter")?.addEventListener("change", (event) => {
      statusFilter = event.target.value;
      page = 1;
      menuId = null;
      paint();
    });
    main.querySelector(".sort-filter")?.addEventListener("change", (event) => {
      if (sortKey === event.target.value) return;
      sortKey = event.target.value;
      sortDirection = sortKey === "lastActive" ? "desc" : "asc";
      page = 1;
      paint();
    });
    main.querySelector("[data-sort-direction]")?.addEventListener("click", () => {
      sortDirection = sortDirection === "asc" ? "desc" : "asc";
      page = 1;
      paint();
    });
    main.querySelectorAll("[data-sort]").forEach((button) => button.addEventListener("click", () => {
      if (sortKey === button.dataset.sort) sortDirection = sortDirection === "asc" ? "desc" : "asc";
      else {
        sortKey = button.dataset.sort;
        sortDirection = sortKey === "lastActive" ? "desc" : "asc";
      }
      page = 1;
      paint();
    }));
    main.querySelectorAll(".clear-filters").forEach((button) => button.addEventListener("click", clearFilters));
    main.querySelector(".page-size")?.addEventListener("change", (event) => {
      pageSize = Number(event.target.value);
      page = 1;
      paint();
    });
    main.querySelectorAll("[data-page]").forEach((button) => button.addEventListener("click", () => {
      page = Math.max(1, Math.min(pageCount, Number(button.dataset.page)));
      paint();
    }));
    main.querySelectorAll("[data-menu]").forEach((button) => button.addEventListener("click", () => {
      const id = button.dataset.menu;
      menuId = menuId === id ? null : id;
      paint();
      [...main.querySelectorAll("[data-menu]")].find((trigger) => trigger.dataset.menu === id)?.focus();
    }));
    main.querySelectorAll(".permissions-table tbody th[scope='row']").forEach((cell) => {
      cell.parentElement.addEventListener("pointerenter", () => {
        cell.parentElement.classList.add("is-hovered");
      });
      cell.parentElement.addEventListener("pointerleave", () => {
        cell.parentElement.classList.remove("is-hovered");
      });
    });
  };

  function clearFilters() {
    search = "";
    filter = "all";
    statusFilter = "all";
    page = 1;
    menuId = null;
    paint();
    main.querySelector(".user-search input")?.focus();
  }

  function openAddForm() {
    openUserForm(main, null, async (values) => {
      await addUser(values);
      await reloadUsers();
    }, currentUser, users);
  }

  function positionOpenMenu() {
    if (menuId === null) return;
    const popup = document.querySelector(".user-row-popup");
    const trigger = [...main.querySelectorAll("[data-menu]")].find((button) => button.dataset.menu === menuId);
    if (!popup || !trigger) return;
    const rect = trigger.getBoundingClientRect();
    const popupHeight = popup.offsetHeight;
    const below = rect.bottom + popupHeight + 8 <= window.innerHeight;
    const top = below ? rect.bottom + 4 : Math.max(8, rect.top - popupHeight - 4);
    popup.style.top = `${top}px`;
    popup.style.right = `${Math.max(8, window.innerWidth - rect.right)}px`;
  }

  const closeMenuOnScroll = () => {
    if (menuId !== null) closeMenu();
  };
  const viewport = window.matchMedia("(max-width: 767px)");
  viewport.addEventListener("change", paint);
  document.addEventListener("pointerdown", (event) => {
    if (menuId !== null && !event.target.closest?.(".user-row-menu, .user-row-popup")) closeMenu();
  });
  document.addEventListener("scroll", closeMenuOnScroll, true);
  window.addEventListener("resize", positionOpenMenu);
  document.addEventListener("keydown", (event) => {
    if (menuId !== null && event.key === "Escape") {
      event.preventDefault();
      event.stopPropagation();
      closeMenu(true);
    }
  });
  window.addEventListener("hashchange", () => {
    const tab = window.location.hash === "#roles" ? "roles" : "users";
    if (tab !== activeTab) {
      activeTab = tab;
      menuId = null;
      paint();
    }
  });
  paint();
}

function status(user) {
  return user.active ? "Active" : "Inactive";
}

function userProtection(user, currentEmail, currentId, users) {
  const own = String(user.id) === currentId || user.email.toLowerCase() === currentEmail;
  const activeAdmins = users.filter((item) => item.role === "admin" && item.active).length;
  const lastActiveAdmin = user.role === "admin" && user.active && activeAdmins <= 1;
  return { own, lastActiveAdmin };
}

function menu(user, id, opensUp = false, protection = { own: false, lastActiveAdmin: false }) {
  const isOpen = id === user.id;
  const statusAction = user.active ? "deactivate" : "activate";
  const statusLabel = user.active ? "Deactivate account" : "Activate account";
  const protectedAccount = protection.own || protection.lastActiveAdmin;
  const protectedReason = protection.own
    ? "You cannot deactivate your own account."
    : "The last active BFP Administrator cannot be deactivated or demoted.";
  const deleteReason = protection.own
    ? "You cannot delete your own account; user deletion is not supported."
    : protection.lastActiveAdmin
      ? "The last active BFP Administrator cannot be deleted."
      : "User deletion is not supported by the available API.";
  return `<div class="user-row-menu${opensUp && isOpen ? " opens-up" : ""}">
    <button type="button" class="icon-button" aria-label="Row actions for ${esc(user.name)}" aria-expanded="${isOpen}" aria-haspopup="menu" title="Row actions" data-menu="${esc(user.id)}">${iconSvg("more", 20)}</button>
    ${isOpen ? `<div role="menu" aria-label="Actions for ${esc(user.name)}">
      <button type="button" role="menuitem" data-edit="${esc(user.id)}">${iconSvg("edit", 16)}Edit user</button>
      <button type="button" role="menuitem" data-action="reset">${iconSvg("refresh", 16)}Reset password</button>
      <button type="button" role="menuitem" class="${statusAction === "deactivate" ? "danger" : ""}" data-action="${statusAction}" ${statusAction === "deactivate" && protectedAccount ? `disabled title="${esc(protectedReason)}"` : ""}>${iconSvg(user.active ? "close" : "check", 16)}${statusLabel}</button>
      <!-- TODO: Enable deletion only after a supported, permission-checked delete-user API is added. -->
      <button type="button" role="menuitem" class="danger" disabled title="${esc(deleteReason)}">${iconSvg("trash", 16)}Delete user</button>
    </div>` : ""}
  </div>`;
}

function tableUser(user, currentEmail, currentId, id, opensUp, users) {
  const protection = userProtection(user, currentEmail, currentId, users);
  const lastActive = lastActiveDisplay(user);
  return `<tr data-user="${esc(user.id)}">
    <td><div class="user-cell"><span class="user-avatar">${esc(initials(user.name))}</span>
      <div><b class="ranking-name">${esc(user.name)}${protection.own ? '<span class="ui-neutral-pill you-badge">You</span>' : ""}</b><span class="ranking-subtext">${esc(user.email)}</span></div>
    </div></td>
    <td><span class="ui-neutral-pill role-chip role-${esc(user.role)}">${esc(roleLabels[user.role] ?? user.role)}</span></td>
    <td>${user.stationUnit ? esc(user.stationUnit) : '<span class="muted-value">Not assigned</span>'}</td>
    <td><span class="last-active" title="${esc(lastActive.title)}">${esc(lastActive.text)}</span></td>
    <td><span class="user-status-badge ${user.active ? "risk-chip risk-low is-active" : "ui-neutral-pill is-inactive"}"><i></i>${status(user)}</span></td>
    <td>${menu(user, id, opensUp, protection)}</td>
  </tr>`;
}

function mobileUser(user, currentEmail, currentId, id, users) {
  const protection = userProtection(user, currentEmail, currentId, users);
  const lastActive = lastActiveDisplay(user);
  return `<article class="user-mobile-row" data-user="${esc(user.id)}">
    <div class="user-mobile-primary"><span class="user-avatar">${esc(initials(user.name))}</span>
      <div><b>${esc(user.name)}${protection.own ? '<span class="ui-neutral-pill you-badge">You</span>' : ""}</b><small>${esc(user.email)}</small></div>
      ${menu(user, id, id === user.id, protection)}
    </div>
    <div class="user-mobile-secondary">
      <span class="ui-neutral-pill role-chip role-${esc(user.role)}">${esc(roleLabels[user.role] ?? user.role)}</span>
      <span class="user-status-badge ${user.active ? "risk-chip risk-low is-active" : "ui-neutral-pill is-inactive"}"><i></i>${status(user)}</span>
    </div>
    <small class="user-unit">${user.stationUnit ? esc(user.stationUnit) : "Not assigned"}</small>
    <div class="user-mobile-meta"><span class="last-active" title="${esc(lastActive.title)}">${esc(lastActive.text)}</span><small>Last active</small></div>
  </article>`;
}

function toast(main, message, type = "success") {
  main.dispatchEvent(new CustomEvent("app:toast", { bubbles: true, detail: { message, type } }));
}

function runAction(main, user, action, done, onReset) {
  done();
  if (action === "reset") onReset?.();
}

function generateTemporaryPassword() {
  const sets = ["ABCDEFGHJKLMNPQRSTUVWXYZ", "abcdefghijkmnopqrstuvwxyz", "23456789", "!@#$%&*"];
  const all = sets.join("");
  const randomValues = new Uint32Array(20);
  window.crypto.getRandomValues(randomValues);
  const selected = sets.map((set, index) => set[randomValues[index] % set.length]);
  for (let index = sets.length; index < 16; index += 1) {
    selected.push(all[randomValues[index] % all.length]);
  }
  for (let index = selected.length - 1; index > 0; index -= 1) {
    const swap = randomValues[index + 4] % (index + 1);
    [selected[index], selected[swap]] = [selected[swap], selected[index]];
  }
  return selected.join("");
}

async function copyText(value) {
  if (!navigator.clipboard?.writeText) throw new Error("Clipboard access is unavailable in this browser.");
  await navigator.clipboard.writeText(value);
}

function showGeneratedPassword(main, password) {
  const content = document.createElement("div");
  content.className = "generated-password-content";
  content.innerHTML = `<p>Copy this temporary password and share it securely. It is shown only once; first-sign-in password changes are not enforced yet.</p>
    <label class="ui-form-label">Temporary password<input class="ui-form-control" type="text" readonly value="${esc(password)}" autocomplete="off"></label>
    <button type="button" class="button button-secondary copy-generated-password">${iconSvg("file", 16)}Copy password</button>`;
  const close = openOverlay({
    title: "User added",
    subtitle: "The account was created successfully.",
    content,
    confirmLabel: "Done",
  });
  content.querySelector(".copy-generated-password").addEventListener("click", async (event) => {
    const button = event.currentTarget;
    button.disabled = true;
    try {
      await copyText(password);
      button.textContent = "Copied";
    } catch (error) {
      button.disabled = false;
      toast(main, error.message || "The password could not be copied.", "error");
    }
  });
}

function openPasswordReset(main, user) {
  const form = document.createElement("form");
  form.className = "user-form reset-password-form";
  form.noValidate = true;
  form.id = `reset-password-form-${Date.now()}`;
  form.innerHTML = `<p class="user-required-note"><span class="required-indicator">*</span> required</p>
    <label class="user-field ui-form-label user-field-password"><span class="required-label">New password <span class="required-indicator">*</span></span>
      <span class="user-password-control"><input class="ui-form-control" name="password" type="password" autocomplete="new-password" minlength="12" maxlength="128" required aria-describedby="reset-password-error">
      <button type="button" class="icon-button password-visibility" aria-label="Show password" aria-pressed="false">${iconSvg("eye", 17)}</button></span>
      <small class="field-help">Minimum 12 characters.</small><small class="field-error" id="reset-password-error" hidden>Use a password with at least 12 characters.</small>
    </label>`;
  const footer = document.createElement("footer");
  footer.className = "modal-fixed-footer user-form-actions";
  footer.innerHTML = `<button class="button button-secondary overlay-cancel" type="button">Cancel</button>
    <button class="button button-primary" type="submit" form="${form.id}">Reset password</button>`;
  const close = openOverlay({
    title: "Reset password",
    subtitle: `Set a new password for ${user.name}.`,
    content: form,
    footer,
    initialFocus: form.elements.password,
  });
  document.querySelector(".modal-backdrop:last-child .modal-panel")?.classList.add("user-form-modal", "surface-card");
  form.querySelector(".password-visibility").addEventListener("click", (event) => {
    const button = event.currentTarget;
    const input = form.elements.password;
    input.type = input.type === "password" ? "text" : "password";
    button.setAttribute("aria-pressed", String(input.type === "text"));
    button.setAttribute("aria-label", input.type === "text" ? "Hide password" : "Show password");
  });
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const password = form.elements.password;
    const error = form.querySelector(".field-error");
    const invalid = password.value.length < 12;
    error.hidden = !invalid;
    password.setAttribute("aria-invalid", String(invalid));
    if (invalid) {
      password.focus();
      return;
    }
    const button = footer.querySelector('[type="submit"]');
    button.disabled = true;
    button.textContent = "Resetting…";
    try {
      await resetUserPassword(user.id, password.value);
      close();
      toast(main, "Password was reset.");
    } catch (reason) {
      button.disabled = false;
      button.textContent = "Reset password";
      error.textContent = reason.message || "Password could not be reset. Try again.";
      error.hidden = false;
      password.setAttribute("aria-invalid", "true");
      password.focus();
    }
  });
}

function confirmUserAction(main, title, message, label, action, successMessage = null) {
  const content = document.createElement("p");
  content.textContent = message;
  openOverlay({
    kind: "confirm",
    title,
    message,
    content,
    confirmLabel: label,
    onConfirm: async () => {
      try {
        await action();
        if (successMessage) toast(main, successMessage);
      } catch (error) {
        toast(main, error.message || "The user change could not be completed.", "error");
      }
    },
  });
}

function openUserForm(main, user, save, currentUser, users) {
  const form = document.createElement("form");
  form.className = "user-form";
  form.noValidate = true;
  form.id = `user-form-${Date.now()}`;
  const currentEmail = String(currentUser?.email ?? "").toLowerCase();
  const currentId = String(currentUser?.id ?? "");
  const isSelf = Boolean(user) && (String(user.id) === currentId || user.email.toLowerCase() === currentEmail);
  const activeAdmins = users.filter((item) => item.role === "admin" && item.active).length;
  const isLastActiveAdmin = Boolean(user?.role === "admin" && user.active && activeAdmins <= 1);
  const protectRoleAndStatus = isSelf || isLastActiveAdmin;
  const protectionHint = isSelf
    ? "You cannot change your own administrator role or account status."
    : "The last active BFP Administrator cannot be demoted or deactivated.";
  const passwordError = '<small class="field-error" id="user-password-error" hidden>Use a password with at least 12 characters.</small>';
  form.innerHTML = `<p class="user-required-note"><span class="required-indicator">*</span> required</p>
    <label class="user-field ui-form-label user-field-name"><span class="required-label">Full name <span class="required-indicator">*</span></span>
      <input class="ui-form-control" name="name" placeholder="Full name" value="${esc(user?.name ?? "")}" aria-describedby="user-name-error" required minlength="2" maxlength="160">
      <small class="field-error" id="user-name-error" hidden>Enter a name with at least two characters.</small>
    </label>
    <label class="user-field ui-form-label user-field-email"><span class="required-label">Official email <span class="required-indicator">*</span></span>
      <input class="ui-form-control" name="email" type="email" placeholder="name@bfp.gov.ph" value="${esc(user?.email ?? "")}" ${user ? "readonly" : ""}
        aria-describedby="user-email-error" required>
      <small class="field-error" id="user-email-error" hidden>Use an @bfp.gov.ph email address.</small>
    </label>
    ${user ? "" : `<label class="user-field ui-form-label user-field-password"><span class="required-label">Initial password <span class="required-indicator">*</span></span>
      <span class="user-password-control"><input class="ui-form-control" name="password" type="password" autocomplete="new-password" minlength="12" maxlength="128" required aria-describedby="user-password-help user-password-error">
      <button type="button" class="icon-button password-visibility" aria-label="Show password" aria-pressed="false">${iconSvg("eye", 17)}</button></span>
      ${passwordError}
    </label>
    <div class="password-tools-row">
      <span class="password-tools"><button type="button" class="ui-text-link generate-password">${iconSvg("sparkle", 14)}Generate temporary password</button>
      <button type="button" class="ui-text-link copy-form-password" disabled>${iconSvg("file", 14)}Copy</button></span>
      <small class="field-help" id="user-password-help">Minimum 12 characters.</small>
      <small class="generated-password-hint" hidden></small>
      <!-- TODO: Enforce a password change at first sign-in after the backend supports it. -->
    </div>`}
    <label class="user-field ui-form-label user-field-role"><span class="required-label">Role <span class="required-indicator">*</span></span>
      <select class="ui-form-control" name="role" required aria-describedby="user-role-help user-role-error">
        <option value="" disabled ${user ? "" : "selected"}>Select a role</option>
        ${roles.map((role) => `<option value="${esc(role)}" ${user?.role === role ? "selected" : ""}
          ${protectRoleAndStatus && user?.role !== role ? "disabled" : ""}>${esc(roleLabels[role])}</option>`).join("")}
      </select>
      <small class="field-help user-role-help" id="user-role-help"></small>
      <small class="field-error" id="user-role-error" hidden>Select a role.</small>
    </label>
    <label class="user-field ui-form-label user-field-station"><span>Station / unit</span>
      <input class="ui-form-control" name="stationUnit" placeholder="e.g. Tacloban Central Fire Station" value="${esc(user?.stationUnit ?? "")}" maxlength="160">
      <small class="field-help">Optional. Leave blank if no station or unit is assigned.</small>
    </label>
    <label class="user-active-field surface-card${protectRoleAndStatus ? " is-protected" : ""}" title="${protectRoleAndStatus ? esc(protectionHint) : ""}">
      <span class="toggle-control"><input name="active" type="checkbox" role="switch" aria-label="Account active" ${user?.active !== false ? "checked" : ""}
        ${protectRoleAndStatus ? "disabled" : ""}><i aria-hidden="true"></i></span>
      <span><b class="ranking-name">Account active</b><small class="ranking-subtext">Inactive accounts cannot sign in.</small>
      ${protectRoleAndStatus ? `<small class="protection-hint">${esc(protectionHint)}</small>` : ""}</span>
    </label>
    <label class="user-active-field surface-card">
      <span class="toggle-control"><input name="emailAlertsEnabled" type="checkbox" role="switch" aria-label="Email alerts" ${user?.emailAlertsEnabled !== false ? "checked" : ""}><i aria-hidden="true"></i></span>
      <span><b class="ranking-name">Email alerts</b><small class="ranking-subtext">Receive fire-risk alert emails.</small></span>
    </label>
    <p class="user-save-error" role="alert" hidden></p>`;

  const footer = document.createElement("footer");
  footer.className = "modal-fixed-footer user-form-actions";
  footer.innerHTML = `<button class="button button-secondary overlay-cancel" type="button">Cancel</button>
    <button class="button button-primary" type="submit" form="${form.id}">${user ? "Save changes" : "Add user"}</button>`;
  let dirty = false;
  let generatedPassword = "";
  const close = openOverlay({
    title: user ? "Edit user" : "Add user",
    subtitle: user ? "Update account details and access." : "Create an account for an authorized BFP user.",
    content: form,
    footer,
    initialFocus: 'input[name="name"]',
    canClose: () => {
      if (!dirty) return true;
      return window.confirm("Discard your unsaved changes?");
    },
  });
  document.querySelector(".modal-backdrop:last-child .modal-panel")?.classList.add("user-form-modal", "surface-card");

  const roleDescription = form.querySelector(".user-role-help");
  const updateRoleDescription = () => {
    const description = rolePermissions[form.elements.role.value]?.description;
    roleDescription.textContent = typeof description === "string" ? description : "";
    roleDescription.hidden = !roleDescription.textContent;
  };
  updateRoleDescription();
  form.elements.role.addEventListener("change", updateRoleDescription);
  form.addEventListener("input", () => {
    dirty = true;
  });
  form.addEventListener("change", () => {
    dirty = true;
  });

  form.querySelector(".password-visibility")?.addEventListener("click", (event) => {
    const button = event.currentTarget;
    const input = form.elements.password;
    input.type = input.type === "password" ? "text" : "password";
    button.setAttribute("aria-pressed", String(input.type === "text"));
    button.setAttribute("aria-label", input.type === "text" ? "Hide password" : "Show password");
  });
  form.querySelector(".generate-password")?.addEventListener("click", () => {
    const password = form.elements.password;
    generatedPassword = generateTemporaryPassword();
    password.value = generatedPassword;
    password.type = "text";
    form.querySelector(".password-visibility").setAttribute("aria-pressed", "true");
    form.querySelector(".password-visibility").setAttribute("aria-label", "Hide password");
    form.querySelector(".copy-form-password").disabled = false;
    const hint = form.querySelector(".generated-password-hint");
    hint.textContent = "Generated password ready. It is not forced to change at first sign-in; copy it before saving.";
    hint.hidden = false;
    dirty = true;
    password.focus();
  });
  form.querySelector(".copy-form-password")?.addEventListener("click", async (event) => {
    const button = event.currentTarget;
    try {
      await copyText(generatedPassword);
      button.textContent = "Copied";
    } catch (error) {
      toast(main, error.message || "The password could not be copied.", "error");
    }
  });
  form.elements.password?.addEventListener("input", () => {
    if (form.elements.password.value === generatedPassword) return;
    generatedPassword = "";
    const copyButton = form.querySelector(".copy-form-password");
    if (copyButton) {
      copyButton.disabled = true;
      copyButton.innerHTML = `${iconSvg("file", 14)}Copy`;
    }
    const hint = form.querySelector(".generated-password-hint");
    if (hint) hint.hidden = true;
  });

  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const values = Object.fromEntries(new FormData(form));
    const email = String(values.email ?? user?.email ?? "").trim().toLowerCase();
    const nameField = form.elements.name;
    const emailField = form.elements.email;
    const roleField = form.elements.role;
    const passwordField = form.elements.password;
    const nameInvalid = nameField.value.trim().length < 2;
    const emailInvalid = !/^[^\s@]+@bfp\.gov\.ph$/i.test(email);
    const duplicateEmail = !user && users.some((item) => item.email.toLowerCase() === email);
    const roleInvalid = !roles.includes(roleField.value);
    const passwordInvalid = Boolean(passwordField) && (passwordField.value.length < 12 || passwordField.value.length > 128);
    const emailError = form.querySelector("#user-email-error");
    emailError.textContent = duplicateEmail ? "A user with this email already exists." : "Use an @bfp.gov.ph email address.";
    form.querySelector("#user-name-error").hidden = !nameInvalid;
    emailError.hidden = !emailInvalid && !duplicateEmail;
    form.querySelector("#user-role-error").hidden = !roleInvalid;
    form.querySelector("#user-password-error")?.toggleAttribute("hidden", !passwordInvalid);
    nameField.setAttribute("aria-invalid", String(nameInvalid));
    emailField.setAttribute("aria-invalid", String(emailInvalid || duplicateEmail));
    roleField.setAttribute("aria-invalid", String(roleInvalid));
    passwordField?.setAttribute("aria-invalid", String(passwordInvalid));
    if (nameInvalid || emailInvalid || duplicateEmail || roleInvalid || passwordInvalid) {
      (nameInvalid ? nameField : emailInvalid || duplicateEmail ? emailField : roleInvalid ? roleField : passwordField).focus();
      return;
    }

    const submit = footer.querySelector('[type="submit"]');
    const saveError = form.querySelector(".user-save-error");
    saveError.hidden = true;
    submit.disabled = true;
    submit.textContent = user ? "Saving…" : "Adding…";
    try {
      await save({
        name: nameField.value.trim(),
        email,
        role: roleField.value,
        stationUnit: String(values.stationUnit ?? "").trim() || null,
        active: form.elements.active.checked,
        emailAlertsEnabled: form.elements.emailAlertsEnabled.checked,
        ...(passwordField ? { password: passwordField.value } : {}),
      });
      const oneTimePassword = !user && generatedPassword && passwordField.value === generatedPassword
        ? generatedPassword
        : "";
      dirty = false;
      close();
      if (oneTimePassword) showGeneratedPassword(main, oneTimePassword);
      else toast(main, user ? "User details updated." : "User added.");
      const restoreTarget = user
        ? [...main.querySelectorAll("[data-menu]")].find((button) => button.dataset.menu === String(user.id))
        : main.querySelector(".add-user");
      restoreTarget?.focus();
    } catch (error) {
      submit.disabled = false;
      submit.textContent = user ? "Save changes" : "Add user";
      if (error.payload?.error?.code === "EMAIL_EXISTS") {
        emailError.textContent = error.message;
        emailError.hidden = false;
        emailField.setAttribute("aria-invalid", "true");
        emailField.focus();
      } else {
        saveError.textContent = error.message || "User changes could not be saved. Try again.";
        saveError.hidden = false;
      }
    }
  });
}
