import assert from "node:assert/strict";
import { randomUUID } from "node:crypto";
import { execFile } from "node:child_process";
import { promisify } from "node:util";
import { resolve } from "node:path";
import test from "node:test";
import { chromium } from "playwright";

const execFileAsync = promisify(execFile);
const baseUrl = (process.env.SIGATACLOBAN_E2E_BASE_URL || "http://127.0.0.1:8000").replace(/\/$/, "");
const emailAddress = process.env.SIGATACLOBAN_E2E_ADMIN_EMAIL;
const adminPassword = process.env.SEED_USER_PASSWORD;
const databaseCleanup = `
import sys
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from app.db import engine
from app.models import AuditLog, User

email, user_id = sys.argv[1], int(sys.argv[2])
with Session(engine) as session:
    user = session.scalar(select(User).where(User.id == user_id, User.email == email))
    if user is None:
        raise SystemExit("Exact test user was not found; refusing cleanup.")
    audit_rows = session.scalars(select(AuditLog).where(
        AuditLog.action == "user_created",
        AuditLog.entity_type == "user",
        AuditLog.entity_id == str(user_id),
    )).all()
    for row in audit_rows:
        session.delete(row)
    session.delete(user)
    session.commit()
    remaining = session.scalar(select(func.count()).select_from(User).where(
        User.id == user_id,
        User.email == email,
    ))
    if remaining:
        raise SystemExit("Exact test user remains after cleanup.")
`;

test("Add User persists after reload and removes only its generated test record", async () => {
  if (!emailAddress || !adminPassword) {
    throw new Error("User creation browser test requires SIGATACLOBAN_E2E_ADMIN_EMAIL and SEED_USER_PASSWORD.");
  }
  const identifier = randomUUID();
  const testName = `E2E User ${identifier.slice(0, 8)}`;
  const testEmail = `e2e-${identifier}@bfp.gov.ph`;
  const testPassword = `E2E-${randomUUID()}aA1!`;
  let createdUserId = null;
  const browser = await chromium.launch();
  const page = await browser.newPage();

  try {
    await page.goto(`${baseUrl}/login.html`);
    await page.getByLabel("Email address").fill(emailAddress);
    await page.locator("#password").fill(adminPassword);
    await page.getByRole("button", { name: "Sign in securely" }).click();
    await page.waitForURL("**/dashboard.html");
    await page.goto(`${baseUrl}/users.html`);
    await page.locator(".user-search input").waitFor();

    await page.locator(".add-user").click();
    const form = page.locator(".user-form-modal .user-form");
    await form.waitFor();
    await form.locator('[name="name"]').fill(testName);
    await form.locator('[name="email"]').fill(testEmail);
    await form.locator('[name="password"]').fill(testPassword);
    await form.locator('[name="role"]').selectOption("analyst");
    await form.locator('[name="stationUnit"]').fill("E2E audit");

    const creation = page.waitForResponse((response) =>
      response.request().method() === "POST" && response.url().endsWith("/api/users"),
    );
    await page.locator(".user-form-actions button[type=submit]").click();
    const response = await creation;
    const createdUser = await response.json();
    createdUserId = Number(createdUser.id);
    assert.ok([200, 201].includes(response.status()), `User creation failed with ${response.status()}`);
    assert.ok(Number.isInteger(createdUserId) && createdUserId > 0);
    assert.equal(createdUser.email, testEmail);
    await page.locator(".user-form-modal").waitFor({ state: "detached" });

    await page.reload();
    const search = page.locator(".user-search input");
    await search.waitFor();
    await search.fill(testEmail);
    await page.locator("[data-user]").filter({ hasText: testEmail }).waitFor();
    assert.match(await page.locator("[data-user]").filter({ hasText: testEmail }).innerText(), new RegExp(testName));
  } finally {
    try {
      if (createdUserId !== null) {
        await execFileAsync("python", ["-c", databaseCleanup, testEmail, String(createdUserId)], {
          cwd: resolve(process.cwd(), ".."),
          windowsHide: true,
        });
        await page.reload();
        await page.locator(".user-search input").waitFor();
        await page.locator(".user-search input").fill(testEmail);
        await page.locator("[data-user]").filter({ hasText: testEmail }).waitFor({ state: "detached" });
      }
    } finally {
      await browser.close();
    }
  }
});
