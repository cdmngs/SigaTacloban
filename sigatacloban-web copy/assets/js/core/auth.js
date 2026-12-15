import { roleLabels } from "./permissions.js?v=2026-12-15-10-40";
import { requestJson } from "../api/client.js?v=2026-12-15-10-40";
import { API_BASE_URL } from "../api/config.js?v=2026-12-15-10-40";

const SESSION_KEY = "sigatacloban-session";
const SIGNED_OUT_KEY = "sigatacloban-signed-out";

function normalizeUser(user) {
  if (!user || !roleLabels[user.role]) throw new Error("The server returned an invalid user session.");
  return {
    id: String(user.id),
    name: user.full_name ?? user.name ?? "",
    email: user.email ?? "",
    role: user.role,
    stationUnit: user.station_unit ?? user.stationUnit ?? "",
  };
}

export function getSession() {
  try {
    const parsed = JSON.parse(localStorage.getItem(SESSION_KEY) || "null");
    const user = parsed?.state?.user;
    return user && roleLabels[user.role] ? { user: normalizeUser(user), token: null } : { user: null, token: null };
  } catch (error) {
    console.error("Unable to read the SigaTacloban session cache.", error);
    return { user: null, token: null };
  }
}

function saveSession(user) {
  localStorage.setItem(SESSION_KEY, JSON.stringify({ state: { user }, version: 3 }));
  return user;
}

export async function getCurrentUser(options = {}) {
  if (localStorage.getItem(SIGNED_OUT_KEY) === "true") {
    if (options.redirectOnUnauthorized !== false) window.location.replace("login.html");
    const error = new Error("You have signed out.");
    error.status = 401;
    throw error;
  }
  const user = normalizeUser(await requestJson("/auth/me", options));
  saveSession(user);
  return user;
}

export async function signIn(email, password) {
  const wasSignedOut = localStorage.getItem(SIGNED_OUT_KEY) === "true";
  try {
    await requestJson("/auth/login", {
      method: "POST",
      body: JSON.stringify({ email: String(email).trim(), password }),
      redirectOnUnauthorized: false,
    });
    localStorage.removeItem(SIGNED_OUT_KEY);
    const user = await getCurrentUser({ redirectOnUnauthorized: false });
    return { ok: true, user };
  } catch (error) {
    if (wasSignedOut) localStorage.setItem(SIGNED_OUT_KEY, "true");
    return { ok: false, message: error.message || "Sign in could not be completed." };
  }
}

export async function signOut({ notifyServer = true } = {}) {
  localStorage.setItem(SIGNED_OUT_KEY, "true");
  localStorage.removeItem(SESSION_KEY);
  localStorage.removeItem("sigatacloban-remembered-email");
  if (!notifyServer) return true;
  const controller = new AbortController();
  const timeoutId = window.setTimeout(() => controller.abort(), 5000);
  try {
    const response = await fetch(`${API_BASE_URL}/auth/logout`, {
      method: "POST",
      headers: { Accept: "application/json", "X-Requested-With": "SigaTacloban" },
      credentials: "include",
      signal: controller.signal,
    });
    if (!response.ok) throw new Error(`Sign-out request failed (${response.status}).`);
    return true;
  } catch (error) {
    console.error("Sign-out request failed.", error);
    return false;
  } finally {
    window.clearTimeout(timeoutId);
  }
}

export function getRoleLabel(role) {
  return roleLabels[role] || "BFP User";
}

export function getUserInitials(name) {
  const parts = String(name || "").trim().split(/\s+/).filter(Boolean);
  return parts.length > 1 ? `${parts[0][0]}${parts.at(-1)[0]}`.toUpperCase() : (parts[0] || "").slice(0, 2).toUpperCase();
}
