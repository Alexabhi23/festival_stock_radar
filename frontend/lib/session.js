/**
 * Session + local state.
 *
 * The app has to survive a demo where Supabase is not configured, or a judge
 * opens it on a phone with no account. So a session is either:
 *
 *   mode: "supabase" — a real access token, RLS applies, orders are saved
 *   mode: "demo"     — no token, everything still works, orders are not saved
 *
 * The UI says which one you are in. It never pretends a demo order was saved.
 */

import { getFreshAccessToken, getSupabase } from "./supabase";

const SESSION_KEY = "fsr.session.v1";
const SHOP_KEY = "fsr.shop.v1";
const SCAN_KEY = "fsr.scan.v1";
const PLAN_KEY = "fsr.plan.v1";
const ORDER_HISTORY_KEY = "fsr.orderHistory.v1";
const SCAN_HISTORY_KEY = "fsr.scanHistory.v1";

const MAX_ORDER_HISTORY = 30;
const MAX_SCAN_HISTORY = 20;

export const DEMO_SESSION = {
  mode: "demo",
  email: "demo@shop.local",
  userId: null,
  token: null,
};

function read(key) {
  if (typeof window === "undefined") return null;
  try {
    const raw = window.localStorage.getItem(key);
    return raw ? JSON.parse(raw) : null;
  } catch {
    return null;
  }
}

function write(key, value) {
  if (typeof window === "undefined") return;
  try {
    if (value === null || value === undefined) {
      window.localStorage.removeItem(key);
    } else {
      window.localStorage.setItem(key, JSON.stringify(value));
    }
  } catch {
    // Private mode / full storage. Losing the cache is survivable.
  }
}

export const session = {
  get: () => read(SESSION_KEY),
  set: (value) => write(SESSION_KEY, value),
  clear: () => write(SESSION_KEY, null),
};

export const shopStore = {
  get: () => read(SHOP_KEY),
  set: (value) => write(SHOP_KEY, value),
  clear: () => write(SHOP_KEY, null),
};

/**
 * The last good scan and plan. This is the client half of constraint 8: if the
 * API is unreachable mid-demo, the order table still opens with real data and
 * the PDF and share still work, because those run entirely in the browser.
 */
export const scanStore = {
  get: () => read(SCAN_KEY),
  set: (value) => write(SCAN_KEY, value),
  clear: () => write(SCAN_KEY, null),
};

export const planStore = {
  get: () => read(PLAN_KEY),
  set: (value) => write(PLAN_KEY, value),
  clear: () => write(PLAN_KEY, null),
};

function readArray(key) {
  const value = read(key);
  return Array.isArray(value) ? value : [];
}

export const orderHistoryStore = {
  list: () => readArray(ORDER_HISTORY_KEY),
  upsert: (entry) => {
    if (!entry) return [];
    const current = readArray(ORDER_HISTORY_KEY);
    const id = entry.order_id || `local-${Date.now().toString(36)}`;
    const existing = current.find((item) => item?.order_id === id);
    const merged = {
      ...(existing || {}),
      ...entry,
      order_id: id,
      status: entry.status || existing?.status || "draft",
      created_at: entry.created_at || existing?.created_at || new Date().toISOString(),
      items: Array.isArray(entry.items) ? entry.items : existing?.items || [],
    };
    const next = [merged, ...current.filter((item) => item?.order_id !== id)].slice(
      0,
      MAX_ORDER_HISTORY
    );
    write(ORDER_HISTORY_KEY, next);
    return next;
  },
  updateStatus: (orderId, status) => {
    if (!orderId || !status) return readArray(ORDER_HISTORY_KEY);
    const current = readArray(ORDER_HISTORY_KEY);
    const next = current.map((item) =>
      item?.order_id === orderId ? { ...item, status } : item
    );
    write(ORDER_HISTORY_KEY, next);
    return next;
  },
  clear: () => write(ORDER_HISTORY_KEY, null),
};

export const scanHistoryStore = {
  list: () => readArray(SCAN_HISTORY_KEY),
  add: (entry) => {
    if (!entry) return [];
    const current = readArray(SCAN_HISTORY_KEY);
    const id = entry.scan_id || `local-scan-${Date.now().toString(36)}`;
    const normalized = {
      ...entry,
      scan_id: id,
      created_at: entry.created_at || new Date().toISOString(),
      items: Array.isArray(entry.items) ? entry.items : [],
      unmatched: Array.isArray(entry.unmatched) ? entry.unmatched : [],
    };
    const next = [normalized, ...current.filter((item) => item?.scan_id !== id)].slice(
      0,
      MAX_SCAN_HISTORY
    );
    write(SCAN_HISTORY_KEY, next);
    return next;
  },
  sync: (entries) => {
    const list = Array.isArray(entries) ? entries.slice(0, MAX_SCAN_HISTORY) : [];
    write(SCAN_HISTORY_KEY, list);
    return list;
  },
  clear: () => write(SCAN_HISTORY_KEY, null),
};

export function clearWorkStores() {
  shopStore.clear();
  scanStore.clear();
  planStore.clear();
  orderHistoryStore.clear();
  scanHistoryStore.clear();
}

export function clearAllStores() {
  session.clear();
  clearWorkStores();
}

/**
 * Switch the active session safely: if changing accounts or moving between
 * demo and Supabase login, clear prior shop/scan/plan state so data never leaks.
 */
export function activateSession(nextSession) {
  const prev = session.get();
  const isSameUser =
    prev &&
    nextSession &&
    prev.mode === nextSession.mode &&
    (prev.mode === "demo" || (prev.userId && prev.userId === nextSession.userId));

  if (!isSameUser) {
    clearWorkStores();
  }
  session.set(nextSession);
}

export function authToken() {
  const current = read(SESSION_KEY);
  return current?.mode === "supabase" ? current.token : null;
}

export async function getFreshToken() {
  const current = read(SESSION_KEY);
  if (!current || current.mode !== "supabase") return null;

  const fresh = await getFreshAccessToken();
  if (fresh) {
    if (fresh !== current.token) {
      write(SESSION_KEY, { ...current, token: fresh });
    }
    return fresh;
  }
  return current.token || null;
}

export async function fetchCloudShop(supabase, userId) {
  const client = supabase || getSupabase();
  if (!client || !userId) return null;
  try {
    const { data, error } = await client
      .from("shops")
      .select("*")
      .eq("user_id", userId)
      .maybeSingle();
    if (error || !data || !data.name) return null;

    const profile = {
      name: data.name || "",
      type: data.type || "Kirana",
      city: data.city || "",
      supplier_name: data.supplier_name || "",
      supplier_phone: data.supplier_phone || "",
    };
    shopStore.set(profile);
    return profile;
  } catch {
    return null;
  }
}

export function startDemoSession(router) {
  const supabase = getSupabase();
  if (supabase) {
    supabase.auth.signOut().catch(() => {});
  }
  clearAllStores();
  session.set(DEMO_SESSION);
  if (router) {
    router.push("/shop");
  }
}
