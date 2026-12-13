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

const SESSION_KEY = "fsr.session.v1";
const SHOP_KEY = "fsr.shop.v1";
const SCAN_KEY = "fsr.scan.v1";
const PLAN_KEY = "fsr.plan.v1";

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
  isDemo: () => read(SESSION_KEY)?.mode !== "supabase",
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

export function authToken() {
  const current = read(SESSION_KEY);
  return current?.mode === "supabase" ? current.token : null;
}
