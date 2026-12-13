/**
 * Shared order and scan history helpers.
 *
 * Normalizes records from both cloud endpoints (GET /order, GET /scan) and
 * local stores (orderHistoryStore, scanHistoryStore), and hydrates planStore /
 * scanStore cleanly when re-opening past work.
 */

import { buildOrderRow, recomputePlanSummary } from "./plan";

export const ORDER_STATUSES = ["draft", "sent", "received", "cancelled"];

export const ORDER_STATUS_LABEL = {
  draft: "draft · ड्राफ्ट",
  sent: "sent · भेजा गया",
  received: "received · मिला",
  cancelled: "cancelled · रद्द",
};

export function formatHistoryTime(iso) {
  if (!iso) return "Just now";
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return String(iso);
  return date.toLocaleString("en-IN", {
    day: "2-digit",
    month: "short",
    hour: "2-digit",
    minute: "2-digit",
  });
}

function timestampOf(entry) {
  const time = Date.parse(entry?.created_at || "");
  return Number.isFinite(time) ? time : 0;
}

export function normalizeOrderEntry(raw, { fromCloud = false } = {}) {
  if (!raw || typeof raw !== "object") return null;
  const orderId = String(raw.order_id || raw.id || "").trim();
  if (!orderId) return null;

  const items = Array.isArray(raw.items) ? raw.items : [];
  const computed = recomputePlanSummary(items);
  const totalBuy = raw.total_buy != null ? Number(raw.total_buy) : computed.total_buy;
  const expRevenue = raw.exp_revenue != null ? Number(raw.exp_revenue) : computed.exp_revenue;
  const expProfit =
    raw.exp_profit != null
      ? Number(raw.exp_profit)
      : Math.round((expRevenue - totalBuy) * 100) / 100;

  const rawStatus = String(raw.status || "draft").toLowerCase();
  const status = ORDER_STATUSES.includes(rawStatus) ? rawStatus : "draft";

  return {
    order_id: orderId,
    created_at: raw.created_at || null,
    festival: raw.festival || null,
    source: raw.source || "rules",
    status,
    items,
    total_buy: Number.isFinite(totalBuy) ? totalBuy : 0,
    exp_revenue: Number.isFinite(expRevenue) ? expRevenue : 0,
    exp_profit: Number.isFinite(expProfit) ? expProfit : 0,
    persisted: fromCloud ? true : Boolean(raw.persisted),
    shop: raw.shop || null,
  };
}

export function mergeOrders(cloudRaw, localRaw) {
  const cloudList = Array.isArray(cloudRaw)
    ? cloudRaw
    : cloudRaw?.orders || cloudRaw?.items || [];
  const localList = Array.isArray(localRaw) ? localRaw : [];

  const byId = new Map();

  for (const raw of localList) {
    const entry = normalizeOrderEntry(raw, { fromCloud: false });
    if (entry) byId.set(entry.order_id, entry);
  }

  for (const raw of cloudList) {
    const entry = normalizeOrderEntry(raw, { fromCloud: true });
    if (!entry) continue;
    const prev = byId.get(entry.order_id);
    byId.set(entry.order_id, {
      ...(prev || {}),
      ...entry,
      shop: entry.shop || prev?.shop || null,
    });
  }

  return Array.from(byId.values()).sort((a, b) => timestampOf(b) - timestampOf(a));
}

export function normalizeScanEntry(raw, { fromCloud = false } = {}) {
  if (!raw || typeof raw !== "object") return null;
  const scanId = String(raw.scan_id || raw.id || "").trim();
  const items = Array.isArray(raw.items)
    ? raw.items
    : Array.isArray(raw.detected)
      ? raw.detected
      : [];

  return {
    scan_id: scanId || `local-scan-${timestampOf(raw) || Date.now()}`,
    created_at: raw.created_at || null,
    source: raw.source || "gemini",
    cached: Boolean(raw.cached),
    image_url: raw.image_url || null,
    items: items.map((line) => ({
      ...line,
      matched: line?.matched !== false,
    })),
    unmatched: Array.isArray(raw.unmatched) ? raw.unmatched : [],
    note: raw.note || null,
    persisted: fromCloud ? true : Boolean(raw.persisted),
  };
}

export function mergeScans(cloudRaw, localRaw) {
  const cloudList = Array.isArray(cloudRaw)
    ? cloudRaw
    : cloudRaw?.scans || cloudRaw?.items || [];
  const localList = Array.isArray(localRaw) ? localRaw : [];

  const byId = new Map();

  for (const raw of localList) {
    const entry = normalizeScanEntry(raw, { fromCloud: false });
    if (entry) byId.set(entry.scan_id, entry);
  }

  for (const raw of cloudList) {
    const entry = normalizeScanEntry(raw, { fromCloud: true });
    if (!entry) continue;
    const prev = byId.get(entry.scan_id);
    byId.set(entry.scan_id, {
      ...(prev || {}),
      ...entry,
      unmatched: entry.unmatched.length ? entry.unmatched : prev?.unmatched || [],
    });
  }

  return Array.from(byId.values()).sort((a, b) => timestampOf(b) - timestampOf(a));
}

export function orderToPlan(order) {
  const rows = (order?.items || []).map((row) =>
    buildOrderRow(
      {
        ...row,
        estimate: row?.estimate === true,
      },
      row?.qty || 1
    )
  );

  return {
    order_id: order?.order_id || null,
    status: order?.status || "draft",
    persisted: Boolean(order?.persisted),
    source: order?.source || "rules",
    festival: order?.festival ? { name: order.festival } : null,
    order: rows,
    skip: [],
    summary: recomputePlanSummary(rows),
    notes: ["Re-opened from order history."],
  };
}
