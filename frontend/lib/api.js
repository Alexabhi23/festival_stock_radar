/**
 * Thin wrapper over the FastAPI backend.
 *
 * Two things this file is careful about:
 *  - Render's free tier sleeps. The first request can take 30s to wake the
 *    server, so /health gets a long timeout and everything else fails fast
 *    with a message a shopkeeper can act on.
 *  - Every error becomes a plain sentence, never "Request failed: 500".
 */

import { getFreshToken, session } from "./session";

export const API_URL = (process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000").replace(
  /\/$/,
  ""
);

const HEALTH_TIMEOUT_MS = 45000;
const DEFAULT_TIMEOUT_MS = 30000;

export class ApiError extends Error {
  constructor(message, status) {
    super(message);
    this.name = "ApiError";
    this.status = status;
  }
}

async function resolveAuthToken(passedToken) {
  const current = session.get();
  if (current?.mode === "supabase") {
    const fresh = await getFreshToken();
    return fresh || passedToken || null;
  }
  return passedToken || null;
}

async function request(
  path,
  { method = "GET", body, token, auth = false, form, timeout = DEFAULT_TIMEOUT_MS } = {}
) {
  const headers = {};
  const activeToken = auth ? await resolveAuthToken(token) : token;
  if (activeToken) headers.Authorization = `Bearer ${activeToken}`;

  let payload = body;
  if (form) {
    payload = body; // FormData sets its own Content-Type with the boundary
  } else if (body !== undefined) {
    headers["Content-Type"] = "application/json";
    payload = JSON.stringify(body);
  }

  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeout);

  let response;
  try {
    response = await fetch(`${API_URL}${path}`, {
      method,
      headers,
      body: payload,
      signal: controller.signal,
    });
  } catch (error) {
    if (error.name === "AbortError") {
      throw new ApiError("The server is taking too long. Please try again.", 0);
    }
    throw new ApiError("Cannot reach the server. Check your internet.", 0);
  } finally {
    clearTimeout(timer);
  }

  const text = await response.text();
  let data = null;
  try {
    data = text ? JSON.parse(text) : null;
  } catch {
    data = { detail: text.slice(0, 200) };
  }

  if (!response.ok) {
    const detail = data?.detail;
    const message =
      typeof detail === "string"
        ? detail
        : Array.isArray(detail)
          ? "Some details are missing. Please check the form."
          : "Something went wrong. Please try again.";
    throw new ApiError(message, response.status);
  }

  return data;
}

export const api = {
  health: () => request("/health", { timeout: HEALTH_TIMEOUT_MS }),

  scan: (file, token) => {
    const form = new FormData();
    form.append("file", file, "shelf.jpg");
    return request("/scan", { method: "POST", body: form, form: true, token, auth: true });
  },

  demoScan: () => request("/scan/demo"),

  recommend: (payload, token) =>
    request("/recommend", { method: "POST", body: payload, token, auth: true }),

  festivals: (city, limit = 12) =>
    request(
      `/recommend/festivals?city=${encodeURIComponent(city || "")}&limit=${limit}`
    ),

  catalog: (q = "", limit = 50) =>
    request(`/catalog?q=${encodeURIComponent(q || "")}&limit=${limit}`),

  chat: (payload, token) =>
    request("/chat", {
      method: "POST",
      body: payload,
      token,
      auth: true,
      timeout: DEFAULT_TIMEOUT_MS,
    }),

  saveOrder: (payload, token) =>
    request("/order", { method: "POST", body: payload, token, auth: true }),

  listOrders: (limit = 20, token) =>
    request(`/order?limit=${encodeURIComponent(limit)}`, { token, auth: true }),

  updateOrderStatus: (orderId, status, token) =>
    request(`/order/${encodeURIComponent(orderId)}/status`, {
      method: "PATCH",
      body: { status },
      token,
      auth: true,
    }),

  listScans: (limit = 20, token) =>
    request(`/scan?limit=${encodeURIComponent(limit)}`, { token, auth: true }),
};
