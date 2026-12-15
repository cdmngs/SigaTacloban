import { API_BASE_URL } from "./config.js?v=2026-12-15-10-40";
import { getSession, signOut } from "../core/auth.js?v=2026-12-15-10-40";

export class ApiError extends Error {
  constructor(message, { status = 0, cause, payload } = {}) {
    super(message, { cause });
    this.name = "ApiError";
    this.status = status;
    this.payload = payload;
  }
}

const dispatchToast = (detail) => document.dispatchEvent(new CustomEvent("app:toast", { detail }));

export async function requestJson(path, options = {}) {
  const { timeout = 15000, signal, redirectOnUnauthorized = true, ...fetchOptions } = options;
  const controller = new AbortController();
  const timeoutId = window.setTimeout(() => controller.abort(new DOMException("Request timed out.", "TimeoutError")), timeout);
  const relayAbort = () => controller.abort(signal.reason);
  signal?.addEventListener("abort", relayAbort, { once: true });
  const session = getSession();
  const headers = new Headers(fetchOptions.headers || {});
  headers.set("Accept", "application/json");
  headers.set("X-Requested-With", "SigaTacloban");
  if (fetchOptions.body && !(fetchOptions.body instanceof FormData) && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }
  const url = /^https?:\/\//i.test(path) ? path : `${API_BASE_URL}${path.startsWith("/") ? path : `/${path}`}`;
  const requestOptions = {
    ...fetchOptions,
    headers,
    signal: controller.signal,
    credentials: "include",
  };

  try {
    const response = await fetch(url, requestOptions);
    if (response.status === 401 && redirectOnUnauthorized) {
      await signOut({ notifyServer: false });
      window.location.replace("login.html");
      throw new ApiError("Your session has expired. Sign in again.", { status: 401 });
    }
    if (response.status === 403) {
      const { payload, unexpected } = await readResponse(response, url);
      const message = unexpected
        ? "The server returned an unexpected response"
        : errorMessage(payload) || "You do not have permission to complete this action.";
      dispatchToast({ message, type: "error" });
      throw new ApiError(message, { status: 403, payload });
    }
    if (!response.ok) {
      const { payload, unexpected } = await readResponse(response, url);
      const message = unexpected
        ? "The server returned an unexpected response"
        : errorMessage(payload) || `Request failed (${response.status}).`;
      throw new ApiError(message, { status: response.status, payload });
    }
    if (response.status === 204) return undefined;
    const { payload, unexpected } = await readResponse(response, url);
    if (unexpected) {
      throw new ApiError("The server returned an unexpected response", { status: response.status });
    }
    return payload;
  } catch (error) {
    if (error instanceof ApiError || controller.signal.aborted) {
      if (controller.signal.aborted && !signal?.aborted) {
        throw new ApiError("The request timed out. Please try again.", { cause: error });
      }
      throw error;
    }
    if (error instanceof TypeError) {
      const retry = () => requestJson(path, options).catch((retryError) => {
        dispatchToast({ message: retryError.message || "The request could not be completed.", type: "error" });
      });
      dispatchToast({ message: "Network error. Check your connection and retry.", type: "error", actionLabel: "Retry", onAction: retry });
      throw new ApiError("Network error. Check your connection and retry.", { cause: error });
    }
    throw error;
  } finally {
    window.clearTimeout(timeoutId);
    signal?.removeEventListener("abort", relayAbort);
  }
}

async function readResponse(response, url) {
  const contentType = response.headers.get("content-type") || "";
  const body = await response.text();
  if (!contentType.toLowerCase().includes("application/json")) {
    console.error("API response was not JSON.", {
      url,
      status: response.status,
      contentType,
      body,
    });
    return { payload: null, unexpected: true };
  }
  try {
    return { payload: body ? JSON.parse(body) : null, unexpected: false };
  } catch (error) {
    console.error("API response contained invalid JSON.", {
      url,
      status: response.status,
      contentType,
      body,
      error,
    });
    return { payload: null, unexpected: true };
  }
}

function errorMessage(payload) {
  const detail = payload?.error?.message ?? payload?.detail ?? payload?.message;
  if (Array.isArray(detail)) {
    return detail.map((item) => item?.msg).filter(Boolean).join("; ");
  }
  const message = detail && typeof detail === "object" ? detail.message : detail;
  return typeof message === "string" ? message : "";
}

export const apiRequest = requestJson;
export const api = Object.freeze({
  request: requestJson,
  get: (path, options) => requestJson(path, { ...options, method: "GET" }),
  post: (path, body, options) => requestJson(path, { ...options, method: "POST", body: JSON.stringify(body) }),
  put: (path, body, options) => requestJson(path, { ...options, method: "PUT", body: JSON.stringify(body) }),
  patch: (path, body, options) => requestJson(path, { ...options, method: "PATCH", body: JSON.stringify(body) }),
  delete: (path, options) => requestJson(path, { ...options, method: "DELETE" }),
});
