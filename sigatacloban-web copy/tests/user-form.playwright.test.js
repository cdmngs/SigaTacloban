import assert from "node:assert/strict";
import test from "node:test";
import { chromium } from "playwright";

const baseUrl = (process.env.SIGATACLOBAN_E2E_BASE_URL || "http://127.0.0.1:8000").replace(/\/$/, "");
const email = process.env.SIGATACLOBAN_E2E_ADMIN_EMAIL;
const password = process.env.SEED_USER_PASSWORD;

test("Add User validates inline, closes, restores focus, and resets on reopen", async () => {
  if (!email || !password) {
    throw new Error("User form browser test requires SIGATACLOBAN_E2E_ADMIN_EMAIL and SEED_USER_PASSWORD.");
  }
  const browser = await chromium.launch();
  const page = await browser.newPage();
  const createRequests = [];
  page.on("request", (request) => {
    if (request.method() === "POST" && request.url().endsWith("/api/users")) createRequests.push(request.url());
  });
  try {
    await page.goto(`${baseUrl}/login.html`);
    await page.getByLabel("Email address").fill(email);
    await page.locator("#password").fill(password);
    await page.getByRole("button", { name: "Sign in securely" }).click();
    await page.waitForURL("**/dashboard.html");
    await page.goto(`${baseUrl}/users.html`);

    const trigger = page.locator(".add-user");
    await trigger.waitFor();
    await trigger.click();
    const form = page.locator(".user-form-modal .user-form");
    await form.waitFor();
    const submit = page.locator(".user-form-actions button[type=submit]");
    await submit.click();
    for (const selector of [
      "#user-name-error",
      "#user-email-error",
      '[name="password"] + .field-error',
      "#user-unit-error",
    ]) {
      await form.locator(selector).waitFor({ state: "visible" });
    }
    assert.equal(createRequests.length, 0, "Invalid form submission must not call the API");

    await form.locator('[name="name"]').fill("Temporary");
    await form.locator('[name="email"]').fill("not-an-official-email");
    await form.locator('[name="password"]').fill("short");
    await form.locator('[name="stationUnit"]').fill("X");
    await submit.click();
    assert.equal(await form.locator("#user-email-error").isVisible(), true);
    assert.equal(await form.locator("#user-unit-error").isVisible(), true);
    assert.equal(await form.locator('[name="password"] + .field-error').isVisible(), true);
    assert.equal(createRequests.length, 0, "Invalid fields still must not call the API");

    const closeButton = page.locator(".user-form-modal button[aria-label='Close dialog']");
    await closeButton.click();
    await form.waitFor({ state: "detached" });
    assert.equal(await page.evaluate(() => document.activeElement?.classList.contains("add-user")), true);

    await trigger.click();
    await form.waitFor();
    assert.equal(await form.locator('[name="name"]').inputValue(), "");
    assert.equal(await form.locator('[name="email"]').inputValue(), "");
    assert.equal(await form.locator('[name="password"]').inputValue(), "");
    await page.keyboard.press("Escape");
    await form.waitFor({ state: "detached" });
    assert.equal(await page.evaluate(() => document.activeElement?.classList.contains("add-user")), true);

    await trigger.click();
    await form.waitFor();
    await page.locator(".user-form-actions .overlay-cancel").click();
    await form.waitFor({ state: "detached" });
    assert.equal(createRequests.length, 0, "The validation test leaves user data unchanged");
  } finally {
    await browser.close();
  }
});
