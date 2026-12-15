import assert from "node:assert/strict";
import test from "node:test";
import { chromium } from "playwright";

const baseUrl = (process.env.SIGATACLOBAN_E2E_BASE_URL || "http://127.0.0.1:8000").replace(/\/$/, "");
const storageState = process.env.SIGATACLOBAN_E2E_STORAGE_STATE;
const adminEmail = process.env.SIGATACLOBAN_E2E_ADMIN_EMAIL;
const adminPassword = process.env.SEED_USER_PASSWORD;

test("incident import modal validates files and exposes history", { skip: !storageState && (!adminEmail || !adminPassword) }, async () => {
  const browser = await chromium.launch();
  const context = await browser.newContext(storageState ? { storageState } : {});
  const page = await context.newPage();
  try {
    if (!storageState) {
      await page.goto(`${baseUrl}/login.html`);
      await page.getByLabel("Email address").fill(adminEmail);
      await page.locator("#password").fill(adminPassword);
      await page.getByRole("button", { name: "Sign in securely" }).click();
      await page.waitForURL("**/dashboard.html");
    }
    await page.goto(`${baseUrl}/incidents.html`);
    await page.locator(".import-incidents-action").waitFor();
    await page.locator(".import-incidents-action").click();
    await page.locator(".incident-import-modal").waitFor();
    await page.locator('input[type="file"]').setInputFiles({
      name: "wrong.txt",
      mimeType: "text/plain",
      buffer: Buffer.from("not csv"),
    });
    await page.locator(".incident-import-error").waitFor({ state: "visible" });
    assert.equal(await page.locator(".incident-import-error").innerText(), "Choose a CSV file.");
    await page.keyboard.press("Escape");
    await page.locator(".incident-import-modal").waitFor({ state: "detached" });

    await page.locator(".import-history-action").click();
    await page.locator(".incident-import-modal").waitFor();
  } finally {
    await context.close();
    await browser.close();
  }
});
