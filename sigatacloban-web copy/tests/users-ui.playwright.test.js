import assert from "node:assert/strict";
import { createReadStream } from "node:fs";
import { readFile } from "node:fs/promises";
import { createServer } from "node:http";
import { extname, resolve, sep } from "node:path";
import test from "node:test";
import { chromium } from "playwright";

const webRoot = resolve(process.cwd());
const contentTypes = {
  ".css": "text/css",
  ".html": "text/html",
  ".js": "text/javascript",
  ".json": "application/json",
  ".svg": "image/svg+xml",
  ".webmanifest": "application/manifest+json",
  ".woff2": "font/woff2",
};

function startStaticServer() {
  const server = createServer(async (request, response) => {
    const pathname = new URL(request.url, "http://127.0.0.1").pathname;
    const relativePath = pathname === "/" ? "index.html" : decodeURIComponent(pathname.slice(1));
    const filePath = resolve(webRoot, relativePath);
    if (filePath !== webRoot && !filePath.startsWith(`${webRoot}${sep}`)) {
      response.writeHead(403).end();
      return;
    }
    try {
      const content = await readFile(filePath);
      response.writeHead(200, { "Content-Type": contentTypes[extname(filePath)] || "application/octet-stream" });
      response.end(content);
    } catch {
      response.writeHead(404).end();
    }
  });
  return new Promise((resolveServer, reject) => {
    server.once("error", reject);
    server.listen(0, "127.0.0.1", () => resolveServer(server));
  });
}

test("Users page filters, sorts, protects admin access, and saves users", async () => {
  const server = await startStaticServer();
  const address = server.address();
  const baseUrl = `http://127.0.0.1:${address.port}`;
  const roles = ["prevention", "operations", "analyst"];
  const users = Array.from({ length: 27 }, (_, index) => ({
    id: String(index + 1),
    full_name: index === 0 ? "Admin User" : `BFP User ${String(index + 1).padStart(2, "0")}`,
    email: index === 0 ? "admin@bfp.gov.ph" : `user${index + 1}@bfp.gov.ph`,
    role: index === 0 ? "admin" : roles[(index - 1) % roles.length],
    station_unit: index % 5 ? "Tacloban Unit" : null,
    is_active: index === 0 || index % 4 !== 0,
    last_login_at_utc: new Date(Date.now() - index * 86400000).toISOString(),
  }));
  const pageErrors = [];
  const consoleErrors = [];
  const browser = await chromium.launch();
  const page = await browser.newPage({ viewport: { width: 1280, height: 900 } });
  page.on("pageerror", (error) => pageErrors.push(error.message));
  page.on("console", (message) => {
    if (message.type() === "error") consoleErrors.push(message.text());
  });

  try {
    await page.addInitScript((seedUsers) => {
      window.__mockUsers = seedUsers;
      window.__mockRequests = [];
      window.__clipboardText = "";
      Object.defineProperty(navigator, "clipboard", {
        configurable: true,
        value: {
          writeText: async (value) => { window.__clipboardText = value; },
          readText: async () => window.__clipboardText,
        },
      });
      const originalFetch = window.fetch.bind(window);
      window.fetch = async (input, options = {}) => {
        const url = new URL(input instanceof Request ? input.url : input, window.location.href);
        if (!url.pathname.startsWith("/api/")) return originalFetch(input, options);
        const method = String(options.method || "GET").toUpperCase();
        window.__mockRequests.push(`${method} ${url.pathname}`);
        const respond = (payload) => new Response(JSON.stringify(payload), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        });
        if (url.pathname.endsWith("/api/auth/me")) return respond(window.__mockUsers[0]);
        if (url.pathname.endsWith("/api/users") && method === "GET") {
          return respond({ items: window.__mockUsers, total: window.__mockUsers.length, page: 1, page_size: 100 });
        }
        if (url.pathname.endsWith("/api/users") && method === "POST") {
          const payload = JSON.parse(options.body);
          const created = {
            id: String(window.__mockUsers.length + 1),
            full_name: payload.full_name,
            email: payload.email,
            role: payload.role,
            station_unit: payload.station_unit,
            is_active: payload.is_active,
            last_login_at_utc: null,
          };
          window.__mockUsers.push(created);
          return respond(created);
        }
        if (url.pathname.includes("/api/users/") && method === "PATCH") {
          const id = url.pathname.split("/").pop();
          const payload = JSON.parse(options.body);
          const user = window.__mockUsers.find((item) => item.id === id);
          Object.assign(user, {
            full_name: payload.full_name ?? user.full_name,
            role: payload.role ?? user.role,
            station_unit: payload.station_unit ?? user.station_unit,
            is_active: payload.is_active ?? user.is_active,
          });
          return respond(user);
        }
        if (url.pathname.includes("/reset-password")) return respond({ status: "password_reset" });
        return respond({ items: [], total: 0, notifications: [], count: 0 });
      };
    }, users);

    await page.goto(`${baseUrl}/users.html`, { waitUntil: "domcontentloaded" });
    await page.locator(".user-search input").waitFor();
    await page.locator(".users-card-title > .eyebrow").waitFor();
    assert.equal(await page.locator(".user-stat").count(), 4);
    assert.deepEqual(await page.locator(".user-stat strong").allTextContents(), ["27", "21", "6", "1"]);
    const statCardStyle = await page.locator(".user-stat").first().evaluate((element) => {
      const style = getComputedStyle(element);
      return {
        height: Number.parseFloat(style.height),
        radius: style.borderRadius,
        expectedRadius: getComputedStyle(document.documentElement).getPropertyValue("--ui-card-radius").trim(),
        background: style.backgroundColor,
      };
    });
    assert.ok(statCardStyle.height > 36, "stat cards should not inherit the shared button control height");
    assert.equal(statCardStyle.radius, statCardStyle.expectedRadius);
    assert.equal(statCardStyle.background, "rgb(255, 255, 255)");
    const userVisualStyle = await page.evaluate(() => {
      const styleOf = (element) => {
        const style = getComputedStyle(element);
        return {
          fontFamily: style.fontFamily,
          fontSize: style.fontSize,
          fontWeight: style.fontWeight,
          color: style.color,
          backgroundColor: style.backgroundColor,
          border: style.border,
          borderRadius: style.borderRadius,
          boxShadow: style.boxShadow,
          padding: style.padding,
          textTransform: style.textTransform,
        };
      };
      const heading = document.querySelector(".users-page .phase3-heading");
      const card = document.querySelector(".user-stat");
      return {
        header: {
          eyebrow: styleOf(heading.querySelector(".eyebrow")),
          title: styleOf(heading.querySelector("h1")),
          subtitle: styleOf(heading.querySelector("p")),
          addButtonAtTopRight: (() => {
            const buttonRect = heading.querySelector(".add-user").getBoundingClientRect();
            const headingRect = heading.getBoundingClientRect();
            const copyRect = heading.querySelector(":scope > div").getBoundingClientRect();
            return buttonRect.right <= headingRect.right && buttonRect.left >= copyRect.right;
          })(),
        },
        stat: {
          card: styleOf(card),
          label: styleOf(card.querySelector("small")),
          value: styleOf(card.querySelector("strong")),
          caption: styleOf(card.querySelector("span")),
        },
        tab: {
          label: styleOf(document.querySelector(".user-tabs button")),
          count: {
            ...styleOf(document.querySelector(".user-tabs button span")),
            expectedRadius: getComputedStyle(document.documentElement).getPropertyValue("--ui-chip-radius").trim(),
          },
          divider: {
            width: getComputedStyle(document.querySelector(".user-tabs")).borderBottomWidth,
            style: getComputedStyle(document.querySelector(".user-tabs")).borderBottomStyle,
            color: getComputedStyle(document.querySelector(".user-tabs")).borderBottomColor,
          },
          underlineColor: getComputedStyle(document.querySelector(".user-tabs button.is-active"), "::after").backgroundColor,
        },
        geometry: [...document.querySelectorAll(".user-stat")].map((element) => {
          const cardRect = element.getBoundingClientRect();
          const styles = getComputedStyle(element);
          const valueRect = element.querySelector("strong").getBoundingClientRect();
          const captionRect = element.querySelector("span").getBoundingClientRect();
          const textRects = [...element.querySelectorAll("small,strong,span")].map((child) => child.getBoundingClientRect());
          return {
            valueTop: valueRect.top,
            captionTop: captionRect.top,
            cardHeight: cardRect.height,
            contentInsidePadding: textRects.every((rect) =>
              rect.left >= cardRect.left + parseFloat(styles.borderLeftWidth) + parseFloat(styles.paddingLeft)
              && rect.right <= cardRect.right - parseFloat(styles.borderRightWidth) - parseFloat(styles.paddingRight)
              && rect.top >= cardRect.top + parseFloat(styles.borderTopWidth) + parseFloat(styles.paddingTop)
              && rect.bottom <= cardRect.bottom - parseFloat(styles.borderBottomWidth) - parseFloat(styles.paddingBottom)),
          };
        }),
        statColumns: getComputedStyle(document.querySelector(".user-stats")).gridTemplateColumns.split(" ").length,
      };
    });
    assert.equal(new Set(userVisualStyle.geometry.map((item) => item.valueTop)).size, 1);
    assert.equal(new Set(userVisualStyle.geometry.map((item) => item.captionTop)).size, 1);
    assert.equal(new Set(userVisualStyle.geometry.map((item) => item.cardHeight)).size, 1);
    assert.ok(userVisualStyle.geometry.every((item) => item.contentInsidePadding));
    assert.equal(userVisualStyle.statColumns, 4);
    assert.equal(userVisualStyle.header.addButtonAtTopRight, true);
    assert.equal(await page.locator(".user-stat-icon").count(), 0);
    assert.ok(await page.locator(".user-stat").first().evaluate((element) => element.classList.contains("trend-kpi") && element.classList.contains("trend-neutral")));
    assert.equal(userVisualStyle.stat.caption.color, userVisualStyle.stat.label.color);
    assert.equal(userVisualStyle.tab.label.fontSize, "11px");
    assert.equal(userVisualStyle.tab.count.borderRadius, userVisualStyle.tab.count.expectedRadius);
    assert.equal(userVisualStyle.tab.divider.width, "1px");
    assert.equal(userVisualStyle.tab.divider.style, "solid");
    assert.equal(userVisualStyle.tab.underlineColor, "rgb(188, 57, 8)");
    assert.equal(await page.locator("[data-user]").count(), 10);
    assert.match(await page.locator(".user-pagination").innerText(), /Showing 1–10 of 27/);
    assert.equal(await page.locator(".users-card-title > .eyebrow").innerText(), "USER ACCOUNTS");
    assert.equal(await page.locator('[data-user="1"] .you-badge').innerText(), "You");

    let desktopTableVisual;
    for (const width of [1920, 1440, 1280]) {
      await page.setViewportSize({ width, height: 900 });
      const tableLayout = await page.evaluate(() => {
        const wrapper = document.querySelector(".user-table-scroll");
        const table = wrapper.querySelector(".user-table");
        const headerCells = [...table.querySelectorAll("thead th")];
        const bodyCells = [...table.querySelector("tbody tr").children];
        const statusRects = [...table.querySelectorAll("tbody .user-status-badge")].map((element) => {
          const rect = element.getBoundingClientRect();
          return { left: rect.left, right: rect.right };
        });
        const roleStyles = [...table.querySelectorAll(".role-chip")].map((element) => {
          const style = getComputedStyle(element);
          return [style.fontFamily, style.fontSize, style.fontWeight, style.color, style.backgroundColor, style.borderRadius, style.padding].join("|");
        });
        const fields = [
          document.querySelector(".user-search"),
          document.querySelector(".role-filter"),
          document.querySelector(".status-filter"),
        ].map((element) => element.getBoundingClientRect());
        const rowHeights = [...table.querySelectorAll("tbody tr")].map((row) => row.getBoundingClientRect().height);
        const card = document.querySelector(".users-table-card");
        const cardRect = card.getBoundingClientRect();
        const cardStyle = getComputedStyle(card);
        const firstStatus = statusRects[0];
        const actionRect = table.querySelector("tbody tr .user-row-menu>button").getBoundingClientRect();
        const statusHeaderRect = table.querySelector("thead th:nth-child(5) .sort-button").getBoundingClientRect();
        const rowCenterOffsets = [...table.querySelectorAll("tbody tr")].flatMap((row) => {
          const rowRect = row.getBoundingClientRect();
          const center = rowRect.top + rowRect.height / 2;
          const cells = [
            row.querySelector(".user-cell"),
            row.querySelector(".role-chip"),
            row.querySelector("td:nth-child(3) span") || row.querySelector("td:nth-child(3)"),
            row.querySelector(".last-active"),
            row.querySelector(".user-status-badge"),
            row.querySelector(".user-row-menu>button"),
          ];
          return cells.map((element) => {
            const rect = element.getBoundingClientRect();
            return Math.abs(rect.top + rect.height / 2 - center);
          });
        });
        const typographyOf = (element) => {
          const style = getComputedStyle(element);
          return {
            fontFamily: style.fontFamily,
            fontSize: style.fontSize,
            fontWeight: style.fontWeight,
            lineHeight: style.lineHeight,
            color: style.color,
            textTransform: style.textTransform,
          };
        };
        const sharedStyleOf = (element) => {
          const style = getComputedStyle(element);
          return {
            fontFamily: style.fontFamily,
            fontSize: style.fontSize,
            fontWeight: style.fontWeight,
            lineHeight: style.lineHeight,
            color: style.color,
            backgroundColor: style.backgroundColor,
            border: style.border,
            borderRadius: style.borderRadius,
            boxShadow: style.boxShadow,
            padding: style.padding,
            width: style.width,
            textTransform: style.textTransform,
          };
        };
        return {
          pageHasHorizontalOverflow: document.documentElement.scrollWidth > window.innerWidth,
          wrapperHasHorizontalOverflow: wrapper.scrollWidth > wrapper.clientWidth + 1,
          wrapperHasVerticalOverflow: wrapper.scrollHeight > wrapper.clientHeight + 1,
          statusRects,
          statusPillX: firstStatus.left,
          statusPillWidth: firstStatus.right - firstStatus.left,
          statusHeaderCenterDifference: Math.abs(
            statusHeaderRect.left + statusHeaderRect.width / 2
            - (firstStatus.left + firstStatus.right) / 2,
          ),
          rowCenterOffsets,
          actionRightPaddingDifference: Math.abs(actionRect.right - (cardRect.right - parseFloat(cardStyle.borderRightWidth) - parseFloat(cardStyle.paddingRight))),
          roleStyleCount: new Set(roleStyles).size,
          roleStyle: roleStyles[0],
          headerCellAlignment: headerCells.map((cell, index) => {
            const header = cell.getBoundingClientRect();
            const body = bodyCells[index].getBoundingClientRect();
            return Math.abs(header.left - body.left) <= 1 && Math.abs(header.right - body.right) <= 1;
          }),
          filterTopDifference: Math.max(...fields.map((rect) => rect.top)) - Math.min(...fields.map((rect) => rect.top)),
          filterHeights: fields.map((rect) => rect.height),
          rowHeightCount: new Set(rowHeights).size,
          rowHeights,
          typography: {
            name: typographyOf(table.querySelector(".ranking-name")),
            caption: typographyOf(table.querySelector(".ranking-subtext")),
            header: typographyOf(table.querySelector(".sort-button")),
            station: typographyOf(table.querySelector("tbody tr td:nth-child(3)")),
            lastActive: typographyOf(table.querySelector(".last-active")),
          },
          rolePill: sharedStyleOf(table.querySelector(".role-chip")),
          statusPill: sharedStyleOf(table.querySelector(".user-status-badge")),
          card: {
            x: cardRect.x,
            width: cardRect.width,
            height: cardRect.height,
            background: cardStyle.backgroundColor,
            border: cardStyle.border,
            radius: cardStyle.borderRadius,
            shadow: cardStyle.boxShadow,
            padding: cardStyle.padding,
          },
        };
      });
      assert.equal(tableLayout.pageHasHorizontalOverflow, false, `${width}px page should not scroll horizontally`);
      assert.equal(tableLayout.wrapperHasHorizontalOverflow, false, `${width}px table should not scroll horizontally`);
      assert.equal(tableLayout.wrapperHasVerticalOverflow, false, `${width}px table should not scroll vertically`);
      assert.equal(tableLayout.roleStyleCount, 1, `${width}px role pills should share one style`);
      assert.ok(tableLayout.headerCellAlignment.every(Boolean), `${width}px headers should align with their cells`);
      assert.ok(tableLayout.statusRects.every((rect) =>
        Math.abs(rect.left - tableLayout.statusRects[0].left) <= 1
        && Math.abs(rect.right - tableLayout.statusRects[0].right) <= 1), `${width}px status pills should align`);
      assert.ok(tableLayout.statusHeaderCenterDifference <= 1, `${width}px STATUS label should center above its pills`);
      assert.ok(tableLayout.rowCenterOffsets.every((offset) => offset <= 1), `${width}px row contents should center vertically`);
      assert.equal(tableLayout.statusPillWidth, 120, `${width}px status pills should use the fixed width`);
      assert.ok(tableLayout.actionRightPaddingDifference <= 1, `${width}px row actions should align with card right padding`);
      assert.equal(tableLayout.filterTopDifference, 0, `${width}px filters should share one row`);
      assert.equal(new Set(tableLayout.filterHeights).size, 1, `${width}px search and selects should have one height`);
      assert.equal(tableLayout.rowHeightCount, 1, `${width}px rows should have identical heights: ${tableLayout.rowHeights.join(", ")}`);
      assert.equal(tableLayout.rowHeights[0], 48, `${width}px user rows should match the Incidents row height`);
      assert.equal(tableLayout.typography.header.textTransform, "uppercase");
      if (width === 1280) desktopTableVisual = tableLayout;
    }
    await page.setViewportSize({ width: 1280, height: 900 });
    await page.setViewportSize({ width: 850, height: 900 });
    assert.equal(await page.locator(".user-table-scroll").evaluate((element) => getComputedStyle(element).overflowX), "auto");
    const narrowTableLayout = await page.evaluate(() => {
      const wrapper = document.querySelector(".user-table-scroll");
      const header = document.querySelector(".users-table-card>header").getBoundingClientRect();
      const controls = document.querySelector(".user-controls").getBoundingClientRect();
      return {
        pageHasHorizontalOverflow: document.documentElement.scrollWidth > window.innerWidth,
        wrapperHasOverflow: wrapper.scrollWidth > wrapper.clientWidth + 1,
        controlsFillHeader: Math.abs(controls.left - header.left) <= 1 && Math.abs(controls.right - header.right) <= 1,
      };
    });
    assert.equal(narrowTableLayout.pageHasHorizontalOverflow, false);
    assert.equal(narrowTableLayout.wrapperHasOverflow, false);
    assert.equal(narrowTableLayout.controlsFillHeader, true);
    await page.setViewportSize({ width: 900, height: 900 });
    assert.equal(await page.locator(".user-table-scroll").evaluate((element) => getComputedStyle(element).overflowX), "visible");
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth), true);
    await page.setViewportSize({ width: 1280, height: 900 });
    await page.locator(".role-filter").selectOption("admin");
    assert.equal(await page.locator(".user-table tbody tr").count(), 1);
    assert.equal(await page.locator('.user-table tbody tr[data-user="1"]').count(), 1);
    await page.locator(".role-filter").selectOption("all");
    assert.equal(await page.locator(".user-table tbody tr").count(), 10);

    await page.getByRole("button", { name: /Roles & permissions/ }).click();
    assert.match(page.url(), /#roles$/);
    assert.equal(await page.locator(".permissions-table thead th").count(), 5);
    assert.equal(await page.locator(".permissions-table .permission-group").count(), 4);
    let desktopMatrixVisual;
    for (const width of [1920, 1440, 1280, 900]) {
      await page.setViewportSize({ width, height: 900 });
      const matrixLayout = await page.evaluate(() => {
        const wrapper = document.querySelector(".permissions-table-wrap");
        const table = document.querySelector(".permissions-table");
        const headers = [...table.querySelectorAll("thead th:not(:first-child)")];
        const rows = [...table.querySelectorAll("tbody tr:not(.permission-group)")];
        const headerCenters = headers.map((header) => {
          const rect = header.getBoundingClientRect();
          return rect.left + rect.width / 2;
        });
        const cellCenters = rows.flatMap((row) => [...row.cells].slice(1).map((cell) => {
          const pill = cell.querySelector(".permission-yes,.permission-no");
          const rect = pill.getBoundingClientRect();
          return { center: rect.left + rect.width / 2, width: rect.width, height: rect.height };
        }));
        const rowHeights = rows.map((row) => row.getBoundingClientRect().height);
        const card = document.querySelector(".permissions-card");
        const cardStyle = getComputedStyle(card);
        const tableStyle = getComputedStyle(table);
        const headerCell = table.querySelector("thead th:first-child");
        const headerCellStyle = getComputedStyle(headerCell);
        const groupCell = table.querySelector(".permission-group th");
        const groupCellRect = groupCell.getBoundingClientRect();
        const finalCapabilityCell = table.querySelector("tbody:last-of-type tr:last-child th");
        const finalCapabilityStyle = getComputedStyle(finalCapabilityCell);
        const capabilityRuleWidths = [...table.querySelectorAll("tbody tr:not(.permission-group)")].map((row) =>
          getComputedStyle(row.cells[0]).borderBottomWidth);
        const boxes = [...table.querySelectorAll(".permission-yes,.permission-no")].map((element) => {
          const rect = element.getBoundingClientRect();
          return { width: rect.width, height: rect.height };
        });
        const legendBoxes = [...document.querySelectorAll(".permissions-legend i")].map((element) => {
          const rect = element.getBoundingClientRect();
          return { width: rect.width, height: rect.height };
        });
        return {
          pageOverflows: document.documentElement.scrollWidth > window.innerWidth,
          wrapperOverflows: wrapper.scrollWidth > wrapper.clientWidth + 1,
          columnWidths: headers.map((header) => header.getBoundingClientRect().width),
          tableWidth: table.getBoundingClientRect().width,
          headerRule: {
            width: headerCellStyle.borderBottomWidth,
            style: headerCellStyle.borderBottomStyle,
            tableHeaderWidth: table.querySelector("thead").getBoundingClientRect().width,
          },
          groupCell: {
            width: groupCellRect.width,
            borderBottomWidth: getComputedStyle(groupCell).borderBottomWidth,
          },
          finalCapabilityRule: {
            width: finalCapabilityStyle.borderBottomWidth,
            style: finalCapabilityStyle.borderBottomStyle,
          },
          capabilityRuleWidths,
          headerCenters,
          cellCenters,
          rowHeights,
          boxes,
          legendBoxes,
          cardChrome: {
            background: cardStyle.backgroundColor,
            border: cardStyle.border,
            radius: cardStyle.borderRadius,
            shadow: cardStyle.boxShadow,
            padding: cardStyle.padding,
          },
          tableLayout: tableStyle.tableLayout,
          borderCollapse: tableStyle.borderCollapse,
        };
      });
      assert.equal(matrixLayout.pageOverflows, false, `${width}px roles page should not scroll horizontally`);
      assert.equal(matrixLayout.wrapperOverflows, false, `${width}px roles matrix should not scroll horizontally`);
      assert.equal(matrixLayout.tableLayout, "fixed");
      assert.equal(matrixLayout.borderCollapse, "collapse");
      assert.equal(matrixLayout.headerRule.width, "1px");
      assert.equal(matrixLayout.headerRule.style, "solid");
      assert.ok(Math.abs(matrixLayout.headerRule.tableHeaderWidth - matrixLayout.tableWidth) <= 1);
      assert.ok(Math.abs(matrixLayout.groupCell.width - matrixLayout.tableWidth) <= 1);
      assert.equal(matrixLayout.groupCell.borderBottomWidth, "0px");
      assert.equal(matrixLayout.finalCapabilityRule.width, "0px");
      assert.ok(matrixLayout.capabilityRuleWidths.slice(0, -1).every((widthValue) => widthValue === "1px"));
      assert.equal(matrixLayout.capabilityRuleWidths[matrixLayout.capabilityRuleWidths.length - 1], "0px");
      assert.ok(matrixLayout.columnWidths.every((columnWidth) => Math.abs(columnWidth - matrixLayout.columnWidths[0]) <= 1));
      assert.ok(matrixLayout.cellCenters.every((cell, index) =>
        Math.abs(cell.center - matrixLayout.headerCenters[index % 4]) <= 1), `${width}px permission cells should center under their role`);
      assert.equal(new Set(matrixLayout.rowHeights).size, 1, `${width}px capability rows should have identical heights`);
      assert.equal(new Set(matrixLayout.boxes.map(({ width: boxWidth, height }) => `${boxWidth}x${height}`)).size, 1);
      assert.deepEqual(matrixLayout.boxes[0], { width: 32, height: 32 });
      assert.ok(matrixLayout.legendBoxes.every(({ width: boxWidth, height }) =>
        boxWidth === matrixLayout.boxes[0].width && height === matrixLayout.boxes[0].height));
      if (width === 1280) {
        assert.equal(matrixLayout.cardChrome.background, "rgb(255, 255, 255)");
        desktopMatrixVisual = matrixLayout;
      }
    }
    await page.setViewportSize({ width: 1280, height: 900 });
    const stationPlanning = page.locator(".permissions-table tbody tr").filter({ hasText: "Station planning" });
    assert.equal(await stationPlanning.locator(".permission-yes").count(), 2);
    await page.getByRole("button", { name: /^Users/ }).click();
    assert.equal(new URL(page.url()).hash, "");

    await page.locator(".page-size").selectOption("25");
    assert.equal(await page.locator("[data-user]").count(), 25);
    assert.match(await page.locator(".user-pagination").innerText(), /Showing 1–25 of 27/);
    await page.locator(".page-size").selectOption("10");
    await page.locator(".status-filter").selectOption("inactive");
    assert.equal(await page.locator("[data-user]").count(), 6);
    await page.locator(".clear-filters").first().click();
    await page.getByRole("button", { name: /Sort by User/ }).click();
    assert.equal(await page.locator(".user-table tbody tr").first().getAttribute("data-user"), "27");

    await page.locator(".add-user").click();
    const addForm = page.locator(".user-form-modal .user-form");
    await addForm.waitFor();
    const addModalLayout = await page.evaluate(() => {
      const panel = document.querySelector(".user-form-modal");
      const form = panel.querySelector(".user-form");
      const bounds = (selector) => {
        const rect = panel.querySelector(selector).getBoundingClientRect();
        return { top: rect.top, left: rect.left, right: rect.right, width: rect.width, height: rect.height };
      };
      const panelStyle = getComputedStyle(panel);
      const headerTitleStyle = getComputedStyle(panel.querySelector("header h2"));
      const password = panel.querySelector('[name="password"]');
      const passwordRect = password.getBoundingClientRect();
      const eye = panel.querySelector(".password-visibility");
      const eyeRect = eye.getBoundingClientRect();
      const generateLink = panel.querySelector(".generate-password");
      const generateStyle = getComputedStyle(generateLink);
      const fields = {
        name: panel.querySelector(".user-field-name"),
        password: panel.querySelector(".user-field-password"),
        tools: panel.querySelector(".password-tools-row"),
        role: panel.querySelector(".user-field-role"),
        station: panel.querySelector(".user-field-station"),
        active: panel.querySelector(".user-active-field"),
      };
      const gaps = [
        fields.password.getBoundingClientRect().top - fields.name.getBoundingClientRect().bottom,
        fields.tools.getBoundingClientRect().top - fields.password.getBoundingClientRect().bottom,
        fields.role.getBoundingClientRect().top - fields.tools.getBoundingClientRect().bottom,
        fields.active.getBoundingClientRect().top - Math.max(fields.role.getBoundingClientRect().bottom, fields.station.getBoundingClientRect().bottom),
      ];
      const footerButton = panel.parentElement.querySelector(".user-form-actions .button");
      return {
        columns: getComputedStyle(form).gridTemplateColumns.split(" ").length,
        name: bounds('[name="name"]'),
        email: bounds('[name="email"]'),
        role: bounds('[name="role"]'),
        station: bounds('[name="stationUnit"]'),
        password: bounds(".user-field-password"),
        form: bounds(".user-form"),
        panel: {
          border: panelStyle.border,
          radius: panelStyle.borderRadius,
          shadow: panelStyle.boxShadow,
        },
        expectedRadius: getComputedStyle(document.documentElement).getPropertyValue("--ui-card-radius").trim(),
        expectedShadow: getComputedStyle(document.querySelector(".user-stat")).boxShadow,
        footerButtonHeight: getComputedStyle(footerButton).height,
        footerButtonHeights: [...panel.parentElement.querySelectorAll(".user-form-actions .button")].map((button) => getComputedStyle(button).height),
        eyeRightInset: passwordRect.right - eyeRect.right,
        eyeBorder: getComputedStyle(eye).borderWidth,
        eyeRightSpacing: Number.parseFloat(getComputedStyle(document.documentElement).getPropertyValue("--space-1")),
        generateDisplay: generateStyle.display,
        generateGap: generateStyle.gap,
        generateIconWidth: generateLink.querySelector("svg").getBoundingClientRect().width,
        rowGap: getComputedStyle(form).rowGap,
        rowGaps: gaps,
        copyHeight: panel.querySelector(".copy-form-password").getBoundingClientRect().height,
        helperMargin: getComputedStyle(panel.querySelector(".modal-heading-copy p")).marginTop,
        title: {
          fontFamily: headerTitleStyle.fontFamily,
          fontSize: headerTitleStyle.fontSize,
          fontWeight: headerTitleStyle.fontWeight,
        },
      };
    });
    assert.equal(addModalLayout.columns, 2);
    assert.equal(addModalLayout.name.top, addModalLayout.email.top);
    assert.equal(addModalLayout.role.top, addModalLayout.station.top);
    assert.equal(addModalLayout.role.height, addModalLayout.station.height);
    assert.equal(addModalLayout.password.left, addModalLayout.form.left);
    assert.equal(addModalLayout.password.right, addModalLayout.form.right);
    assert.equal(addModalLayout.panel.border, "1px solid rgb(138, 110, 96)");
    assert.equal(addModalLayout.panel.radius, addModalLayout.expectedRadius);
    assert.equal(addModalLayout.panel.shadow, addModalLayout.expectedShadow);
    assert.equal(addModalLayout.title.fontFamily, "Poppins, sans-serif");
    assert.equal(addModalLayout.title.fontSize, "12px");
    assert.equal(addModalLayout.title.fontWeight, "500");
    assert.equal(addModalLayout.footerButtonHeight, "36px");
    assert.ok(addModalLayout.footerButtonHeights.every((height) => height === "36px"));
    assert.equal(addModalLayout.eyeRightInset, addModalLayout.eyeRightSpacing);
    assert.equal(addModalLayout.eyeBorder, "0px");
    assert.equal(addModalLayout.generateDisplay, "flex");
    assert.equal(addModalLayout.generateGap, "4px");
    assert.equal(addModalLayout.generateIconWidth, 14);
    assert.ok(addModalLayout.rowGaps.every((gap) => Math.abs(gap - Number.parseFloat(addModalLayout.rowGap)) <= 1));
    assert.equal(addModalLayout.copyHeight < 36, true);
    assert.equal(addModalLayout.helperMargin, "3px");
    await page.setViewportSize({ width: 550, height: 900 });
    assert.equal(await addForm.evaluate((element) => getComputedStyle(element).gridTemplateColumns.split(" ").length), 1);
    await page.setViewportSize({ width: 1280, height: 900 });
    await page.locator(".user-form-modal [aria-label='Close dialog']").click();
    await addForm.waitFor({ state: "detached" });
    await page.locator(".add-user").click();
    await addForm.waitFor();
    await page.locator(".user-form-actions .overlay-cancel").click();
    await addForm.waitFor({ state: "detached" });
    await page.locator(".add-user").click();
    await addForm.waitFor();
    const activeToggle = addForm.locator('[name="active"]');
    assert.equal(await activeToggle.isChecked(), true);
    await addForm.locator(".user-active-field").click();
    assert.equal(await activeToggle.isChecked(), false);
    await addForm.locator(".user-active-field").click();
    assert.equal(await activeToggle.isChecked(), true);
    assert.equal(await addForm.locator('[name="name"]').evaluate((field) => getComputedStyle(field).height), "36px");
    assert.equal(await addForm.locator('[name="role"]').inputValue(), "");
    assert.equal(await addForm.locator('[name="stationUnit"]').evaluate((field) => field.required), false);
    await addForm.locator(".password-visibility").click();
    assert.equal(await addForm.locator('[name="password"]').getAttribute("type"), "text");
    await addForm.locator(".password-visibility").click();
    assert.equal(await addForm.locator('[name="password"]').getAttribute("type"), "password");
    await page.locator(".user-form-actions [type=submit]").click();
    assert.equal(await addForm.locator("#user-name-error").isVisible(), true);
    assert.equal(await page.evaluate(() => window.__mockUsers.length), 27);

    await addForm.locator('[name="name"]').fill("Temporary Account");
    await addForm.locator('[name="email"]').fill("temporary@bfp.gov.ph");
    await addForm.locator('[name="role"]').selectOption("analyst");
    await addForm.locator(".generate-password").click();
    const generatedPassword = await addForm.locator('[name="password"]').inputValue();
    assert.ok(generatedPassword.length >= 12);
    assert.equal(await addForm.locator(".copy-form-password").isEnabled(), true);
    await addForm.locator(".copy-form-password").click();
    assert.equal(await addForm.locator(".copy-form-password").innerText(), "Copied");
    assert.equal(await page.evaluate(() => navigator.clipboard.readText()), generatedPassword);
    await page.locator(".user-form-actions [type=submit]").click();
    await page.locator(".generated-password-content input").waitFor();
    assert.equal(await page.locator(".generated-password-content input").inputValue(), generatedPassword);
    assert.ok(await page.evaluate(() => window.__mockRequests.includes("POST /api/users")));
    await page.getByRole("button", { name: "Done" }).click();
    await page.locator(".user-search input").fill("temporary@bfp.gov.ph");
    assert.equal(await page.locator("[data-user]").count(), 1);
    assert.equal(await page.evaluate(() => window.__mockUsers.length), 28);

    const newUserRow = page.locator('[data-user="28"]');
    await newUserRow.locator("[data-menu]").click();
    await page.getByRole("menuitem", { name: "Edit user" }).click();
    const newUserForm = page.locator(".user-form-modal .user-form");
    await newUserForm.waitFor();
    assert.equal(await newUserForm.locator('[name="email"]').evaluate((field) => field.readOnly), true);
    await newUserForm.locator('[name="name"]').fill("Temporary Account Updated");
    await page.getByRole("button", { name: "Save changes" }).click();
    await page.locator('[data-user="28"]').getByText("Temporary Account Updated").waitFor();

    await page.locator(".user-search input").fill("user2@bfp.gov.ph");
    const targetRow = page.locator('[data-user="2"]');
    await targetRow.locator("[data-menu]").click();
    const deactivateItem = page.getByRole("menuitem", { name: "Deactivate account" });
    const menuMetrics = await deactivateItem.evaluate((element) => {
      const style = getComputedStyle(element);
      const icon = element.querySelector("svg").getBoundingClientRect();
      const rect = document.querySelector(".user-row-popup").getBoundingClientRect();
      const trigger = document.querySelector('[data-user="2"] [data-menu]').getBoundingClientRect();
      const card = document.querySelector(".users-table-card");
      const cardRect = card.getBoundingClientRect();
      const cardStyle = getComputedStyle(card);
      return {
        fontSize: style.fontSize,
        fontWeight: style.fontWeight,
        lineHeight: style.lineHeight,
        iconWidth: icon.width,
        menuRightDifference: Math.abs(rect.right - (cardRect.right - parseFloat(cardStyle.borderRightWidth) - parseFloat(cardStyle.paddingRight))),
        belowTrigger: rect.top >= trigger.bottom,
      };
    });
    assert.deepEqual(menuMetrics, {
      fontSize: "11px",
      fontWeight: "400",
      lineHeight: "13.2px",
      iconWidth: 16,
      menuRightDifference: 0,
      belowTrigger: true,
    });
    await deactivateItem.click();
    await page.getByRole("button", { name: "Deactivate user", exact: true }).click();
    await targetRow.locator(".user-status-badge.is-inactive").waitFor();
    await targetRow.locator("[data-menu]").click();
    await page.getByRole("menuitem", { name: "Reset password" }).click();
    await page.getByRole("button", { name: "Continue" }).click();
    const resetForm = page.locator(".user-form-modal .reset-password-form");
    await resetForm.waitFor();
    await resetForm.locator('[name="password"]').fill("AnotherValid123!");
    await page.getByRole("button", { name: "Reset password" }).click();
    await page.getByText("Password was reset.", { exact: true }).waitFor();

    await page.locator(".user-search input").fill("admin@bfp.gov.ph");
    const adminRow = page.locator('[data-user="1"]');
    await adminRow.locator("[data-menu]").click();
    assert.equal(await page.getByRole("menuitem", { name: "Deactivate account" }).isDisabled(), true);
    assert.equal(await page.getByRole("menuitem", { name: "Delete user" }).isDisabled(), true);
    const editMenuItem = page.getByRole("menuitem", { name: "Edit user" });
    await editMenuItem.click();
    const editForm = page.locator(".user-form-modal .user-form");
    await editForm.waitFor();
    assert.equal(await editForm.locator('[name="role"] option[value="prevention"]').isDisabled(), true);
    assert.equal(await editForm.locator('[name="active"]').isDisabled(), true);
    await editForm.locator('[name="name"]').fill("Admin User Pending");
    page.once("dialog", (dialog) => dialog.accept());
    await page.keyboard.press("Escape");
    await editForm.waitFor({ state: "detached" });

    await page.setViewportSize({ width: 390, height: 844 });
    await page.waitForTimeout(100);
    assert.equal(await page.locator(".user-mobile-row").count(), 1);
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth), true);

    await page.setViewportSize({ width: 1000, height: 900 });
    await page.waitForFunction(() => getComputedStyle(document.querySelector(".user-stats")).display === "grid");
    const userStatColumns = await page.locator(".user-stats").evaluate((element) => ({
      width: window.innerWidth,
      grid: getComputedStyle(element).gridTemplateColumns,
    }));
    assert.equal(userStatColumns.grid.split(" ").length, 2, JSON.stringify(userStatColumns));
    await page.setViewportSize({ width: 550, height: 900 });
    assert.equal(await page.locator(".user-stats").evaluate((element) => getComputedStyle(element).gridTemplateColumns.split(" ").length), 1);

    await page.setViewportSize({ width: 1280, height: 900 });
    await page.goto(`${baseUrl}/trends.html`, { waitUntil: "domcontentloaded" });
    await page.locator(".trend-kpi").first().waitFor();
    const trendsVisualStyle = await page.evaluate(() => {
      const styleOf = (element) => {
        const style = getComputedStyle(element);
        return {
          fontFamily: style.fontFamily,
          fontSize: style.fontSize,
          fontWeight: style.fontWeight,
          color: style.color,
          backgroundColor: style.backgroundColor,
          border: style.border,
          borderRadius: style.borderRadius,
          boxShadow: style.boxShadow,
          padding: style.padding,
          textTransform: style.textTransform,
        };
      };
      const trendsPage = document.querySelector(".trends-page");
      const rankingNameProbe = document.createElement("b");
      rankingNameProbe.className = "ranking-name";
      rankingNameProbe.textContent = "Ranking name";
      rankingNameProbe.style.cssText = "position:absolute;visibility:hidden";
      const rankingCaptionProbe = document.createElement("small");
      rankingCaptionProbe.className = "ranking-subtext";
      rankingCaptionProbe.textContent = "Ranking caption";
      rankingCaptionProbe.style.cssText = "position:absolute;visibility:hidden";
      const neutralPillProbe = document.createElement("span");
      neutralPillProbe.className = "ui-neutral-pill";
      neutralPillProbe.textContent = "Any role";
      neutralPillProbe.style.cssText = "position:absolute;visibility:hidden";
      trendsPage.append(rankingNameProbe, rankingCaptionProbe, neutralPillProbe);
      const heading = document.querySelector(".trends-page .phase3-heading");
      const card = document.querySelector(".trend-kpi");
      return {
        cardChrome: styleOf(document.querySelector(".trend-line-card")),
        rankingName: styleOf(rankingNameProbe),
        rankingCaption: styleOf(rankingCaptionProbe),
        neutralPill: styleOf(neutralPillProbe),
        header: {
          eyebrow: styleOf(heading.querySelector(".eyebrow")),
          title: styleOf(heading.querySelector("h1")),
          subtitle: styleOf(heading.querySelector("p")),
        },
        stat: {
          card: styleOf(card),
          label: styleOf(card.querySelector("small")),
          value: styleOf(card.querySelector("strong")),
          caption: styleOf(card.querySelector("span")),
        },
      };
    });
    for (const part of ["eyebrow", "title", "subtitle"]) {
      assert.deepEqual(userVisualStyle.header[part], trendsVisualStyle.header[part], `Users ${part} should match Trends`);
    }
    for (const part of ["card", "label", "value"]) {
      assert.deepEqual(userVisualStyle.stat[part], trendsVisualStyle.stat[part], `Users stat ${part} should match Trends`);
    }
    for (const part of ["backgroundColor", "border", "borderRadius", "boxShadow", "padding"]) {
      assert.equal(desktopTableVisual.card[part === "backgroundColor" ? "background" : part === "borderRadius" ? "radius" : part === "boxShadow" ? "shadow" : part], trendsVisualStyle.cardChrome[part], `Users table card ${part} should match Trends`);
      assert.equal(desktopMatrixVisual.cardChrome[part === "backgroundColor" ? "background" : part === "borderRadius" ? "radius" : part === "boxShadow" ? "shadow" : part], trendsVisualStyle.cardChrome[part], `Roles card ${part} should match Trends`);
    }
    for (const key of ["backgroundColor", "color", "borderRadius", "padding"]) {
      assert.equal(desktopTableVisual.rolePill[key], trendsVisualStyle.neutralPill[key], `Users role pill ${key} should match the shared Trends neutral pill`);
    }
    for (const key of ["fontFamily", "fontSize", "fontWeight", "color"]) {
      assert.equal(desktopTableVisual.typography.name[key], trendsVisualStyle.rankingName[key], `Users ranking name ${key} should match Trends`);
      assert.equal(desktopTableVisual.typography.caption[key], trendsVisualStyle.rankingCaption[key], `Users ranking caption ${key} should match Trends`);
    }
    assert.equal(desktopTableVisual.typography.name.lineHeight, "16.2px");
    assert.equal(desktopTableVisual.typography.caption.lineHeight, "16.2px");
    assert.equal(desktopTableVisual.typography.station.fontSize, "11px");
    assert.equal(desktopTableVisual.typography.station.fontWeight, "400");
    assert.equal(desktopTableVisual.typography.station.lineHeight, "13.2px");
    assert.equal(desktopTableVisual.typography.lastActive.fontSize, "11px");
    assert.equal(desktopTableVisual.typography.lastActive.fontWeight, "400");
    assert.equal(desktopTableVisual.typography.lastActive.lineHeight, "13.2px");
    assert.equal(desktopTableVisual.typography.header.fontFamily, trendsVisualStyle.header.eyebrow.fontFamily);
    assert.equal(desktopTableVisual.typography.header.fontSize, "11px");
    assert.equal(desktopTableVisual.typography.header.fontWeight, "700");
    assert.equal(desktopTableVisual.typography.header.lineHeight, "13.2px");
    assert.equal(desktopTableVisual.rolePill.fontSize, "12px");
    assert.equal(desktopTableVisual.rolePill.fontWeight, "600");
    assert.equal(desktopTableVisual.rolePill.lineHeight, "12px");
    assert.equal(desktopTableVisual.statusPill.width, "120px");
    assert.equal(desktopTableVisual.statusPill.fontSize, "12px");
    assert.equal(desktopTableVisual.statusPill.fontWeight, "600");
    assert.equal(desktopTableVisual.statusPill.lineHeight, "12px");
    assert.equal(userVisualStyle.stat.caption.fontFamily, trendsVisualStyle.stat.caption.fontFamily);
    assert.equal(userVisualStyle.stat.caption.fontSize, trendsVisualStyle.stat.caption.fontSize);
    assert.equal(userVisualStyle.stat.caption.fontWeight, trendsVisualStyle.stat.caption.fontWeight);
    assert.equal(userVisualStyle.tab.count.borderRadius, userVisualStyle.tab.count.expectedRadius);
    assert.deepEqual(pageErrors, []);
    assert.deepEqual(consoleErrors, []);
  } finally {
    await browser.close();
    await new Promise((resolveClose, reject) => server.close((error) => error ? reject(error) : resolveClose()));
  }
});
