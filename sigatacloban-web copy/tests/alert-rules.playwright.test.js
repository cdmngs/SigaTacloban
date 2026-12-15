import assert from "node:assert/strict";
import test from "node:test";
import { chromium } from "playwright";

const baseUrl = (process.env.SIGATACLOBAN_E2E_BASE_URL || "http://127.0.0.1:8000").replace(/\/$/, "");
const email = process.env.SIGATACLOBAN_E2E_ADMIN_EMAIL;
const password = process.env.SEED_USER_PASSWORD;

async function openRules(page) {
  await page.goto(`${baseUrl}/alerts.html`);
  const trigger = page.locator(".alert-rules");
  await trigger.waitFor();
  await trigger.click();
  await page.locator(".alert-rules-modal [data-quiet]").waitFor();
}

async function saveRules(page) {
  const save = page.locator(".alert-rules-modal .save-rules");
  const responsePromise = page.waitForResponse((response) =>
    response.request().method() === "PUT" && response.url().endsWith("/api/alerts/rules"),
  );
  await save.click();
  const response = await responsePromise;
  assert.equal(response.status(), 200);
  await page.locator(".alert-rules-modal").waitFor({ state: "detached" });
}

test("Alert Rules Cancel, Escape, save, and persistence work by mouse and keyboard", async () => {
  if (!email || !password) {
    throw new Error("Alert Rules browser test requires SIGATACLOBAL_E2E_ADMIN_EMAIL and SEED_USER_PASSWORD.");
  }
  const browser = await chromium.launch();
  const page = await browser.newPage();
  try {
    await page.goto(`${baseUrl}/login.html`);
    await page.getByLabel("Email address").fill(email);
    await page.locator("#password").fill(password);
    await page.getByRole("button", { name: "Sign in securely" }).click();
    await page.waitForURL("**/dashboard.html");

    await openRules(page);
    const quiet = page.locator(".alert-rules-modal [data-quiet]");
    const original = await quiet.getAttribute("aria-checked");
    await quiet.click();
    await page.locator(".alert-rules-modal .cancel-rules").click();
    await page.locator(".alert-rules-modal").waitFor({ state: "detached" });
    await openRules(page);
    assert.equal(await page.locator(".alert-rules-modal [data-quiet]").getAttribute("aria-checked"), original);
    await page.keyboard.press("Escape");
    await page.locator(".alert-rules-modal").waitFor({ state: "detached" });
    assert.equal(await page.evaluate(() => document.activeElement?.classList.contains("alert-rules")), true);

    await openRules(page);
    await page.locator(".alert-rules-modal [data-quiet]").click();
    const changed = original === "true" ? "false" : "true";
    await saveRules(page);
    assert.equal(await page.locator(".toast").last().innerText(), "Alert rules saved.");

    await openRules(page);
    assert.equal(await page.locator(".alert-rules-modal [data-quiet]").getAttribute("aria-checked"), changed);
    await page.locator(".modal-panel button[aria-label='Close dialog']").click();
    await page.locator(".alert-rules-modal").waitFor({ state: "detached" });

    await openRules(page);
    await page.locator(".alert-rules-modal [data-quiet]").click();
    await saveRules(page);
    await openRules(page);
    assert.equal(await page.locator(".alert-rules-modal [data-quiet]").getAttribute("aria-checked"), original);
    await page.keyboard.press("Escape");
  } finally {
    await browser.close();
  }
});
