/**
 * Shared order, margin, and catalog helpers.
 *
 * Keeps /scan, /order, and ChatDrawer consistent so every screen computes
 * margins and updates planStore the exact same way.
 */

import { clampInt, toNumber } from "./format";
import { planStore } from "./session";

export const LOW_MARGIN_PCT = 5.0;

/** Compute margin & low-margin flag from buy/sell prices. */
export function computeRowMetrics(buyValue, sellValue) {
  const buy = Math.max(0, toNumber(buyValue));
  const sell = Math.max(0, toNumber(sellValue));
  const margin = Math.round((sell - buy) * 100) / 100;
  const marginPct = sell > 0 ? Math.round((margin / sell) * 1000) / 10 : 0;
  return {
    buy,
    sell,
    margin,
    marginPct,
    lowMargin: marginPct < LOW_MARGIN_PCT,
  };
}

/** Normalize catalog or chat item payloads into a consistent shape. */
export function normalizeCatalogEntry(raw) {
  const item = raw?.catalog_name || raw?.name || raw?.item || "";
  const catalogId = raw?.catalog_id || raw?.id || null;
  const category = raw?.category || "Kirana";
  const buy = Math.max(0, toNumber(raw?.buy ?? raw?.est_buy ?? 0));
  const sell = Math.max(0, toNumber(raw?.sell ?? raw?.mrp ?? buy));
  const metrics = computeRowMetrics(buy, sell);
  const marginPct =
    raw?.margin_pct != null && Number.isFinite(Number(raw.margin_pct))
      ? Math.round(Number(raw.margin_pct) * 10) / 10
      : metrics.marginPct;

  return {
    catalog_id: catalogId,
    item,
    category,
    mrp: raw?.mrp != null ? toNumber(raw.mrp) : sell,
    buy: metrics.buy,
    sell: metrics.sell,
    margin: raw?.margin != null ? toNumber(raw.margin) : metrics.margin,
    margin_pct: marginPct,
    low_margin:
      raw?.low_margin != null ? Boolean(raw.low_margin) : marginPct < LOW_MARGIN_PCT,
    status: raw?.status || null,
    reason: raw?.reason || "",
    have: raw?.have ?? 0,
    target: raw?.target ?? 0,
    qty: raw?.qty != null ? clampInt(raw.qty, 0, 99999) : null,
    estimate: raw?.estimate !== false,
  };
}

/** Recompute summary totals across an order row array. */
export function recomputePlanSummary(orderRows) {
  let totalBuy = 0;
  let expRevenue = 0;
  let lowMarginCount = 0;

  for (const row of orderRows || []) {
    const qty = clampInt(row.qty, 0, 99999);
    const metrics = computeRowMetrics(row.buy, row.sell);
    totalBuy += qty * metrics.buy;
    expRevenue += qty * metrics.sell;
    if (qty > 0 && metrics.lowMargin) lowMarginCount += 1;
  }

  const round = (value) => Math.round(value * 100) / 100;
  const totalBuyRounded = round(totalBuy);
  const revenueRounded = round(expRevenue);
  return {
    total_buy: totalBuyRounded,
    exp_revenue: revenueRounded,
    exp_profit: round(revenueRounded - totalBuyRounded),
    low_margin_count: lowMarginCount,
  };
}

/** Build an order row ready for planStore / /order table. */
export function buildOrderRow(raw, defaultQty = 1) {
  const norm = normalizeCatalogEntry(raw);
  const qty = clampInt(norm.qty && norm.qty > 0 ? norm.qty : defaultQty, 1, 99999);
  return {
    item: norm.item,
    catalog_id: norm.catalog_id,
    category: norm.category,
    qty,
    buy: norm.buy,
    sell: norm.sell,
    margin: norm.margin,
    margin_pct: norm.margin_pct,
    status: norm.status || "Low",
    reason: norm.reason || "Added to order",
    have: norm.have ?? 0,
    target: norm.target && norm.target > 0 ? norm.target : qty,
    estimate: norm.estimate !== false,
    low_margin: norm.low_margin,
  };
}

/**
 * Add or increment an item in planStore (creating a manual plan if none exists)
 * and notify active screens via `fsr:plan-updated`.
 */
export function addItemToPlanStore(rawItem, incrementBy = 1) {
  const current = planStore.get();
  const baseOrder = Array.isArray(current?.order) ? [...current.order] : [];
  const candidate = buildOrderRow(rawItem, incrementBy);
  const targetName = candidate.item.trim().toLowerCase();

  const matchIndex = baseOrder.findIndex((row) => {
    if (candidate.catalog_id && row.catalog_id) {
      return row.catalog_id === candidate.catalog_id;
    }
    return String(row.item || "").trim().toLowerCase() === targetName;
  });

  let updatedQty = candidate.qty;
  if (matchIndex >= 0) {
    const existing = baseOrder[matchIndex];
    const step = Math.max(1, clampInt(incrementBy, 1, 9999));
    updatedQty = clampInt((existing.qty || 0) + step, 1, 99999);
    baseOrder[matchIndex] = {
      ...existing,
      qty: updatedQty,
      buy: existing.buy > 0 ? existing.buy : candidate.buy,
      sell: existing.sell > 0 ? existing.sell : candidate.sell,
    };
  } else {
    baseOrder.push(candidate);
  }

  const nextPlan = current
    ? {
        ...current,
        order: baseOrder,
        summary: recomputePlanSummary(baseOrder),
      }
    : {
        source: "catalog",
        festival: null,
        order: baseOrder,
        skip: [],
        summary: recomputePlanSummary(baseOrder),
        notes: ["Manual order started."],
      };

  planStore.set(nextPlan);
  if (typeof window !== "undefined") {
    window.dispatchEvent(new CustomEvent("fsr:plan-updated", { detail: { action: "add-item" } }));
  }
  return { plan: nextPlan, qty: updatedQty };
}

/** Normalize matched shelf scan lines for /recommend and /chat payloads. */
export function toScanPayload(lines) {
  if (!Array.isArray(lines)) return [];
  return lines
    .filter((line) => line && line.matched !== false && line.item)
    .map((line) => ({
      item: String(line.item),
      qty: clampInt(line.qty, 0, 9999),
      catalog_id: line.catalog_id || null,
      catalog_name: line.catalog_name || null,
      category: line.category || null,
      confidence: Math.max(0, Math.min(1, Number(line.confidence) || 0)),
    }));
}

/** Strip sell prices and margins before passing rows to supplier PDF/text builders. */
export function orderToPdfItems(rows) {
  if (!Array.isArray(rows)) return [];
  return rows.map((line) => ({
    item: line.item,
    qty: clampInt(line.qty, 0, 99999),
    buy: Math.max(0, toNumber(line.buy, 0)),
  }));
}

/**
 * Ensure an editable manual draft plan exists when jumping directly to /order?manual=1.
 */
export function ensureManualPlan() {
  const existing = planStore.get();
  if (existing) return existing;

  const manual = {
    source: "catalog",
    festival: null,
    order: [],
    skip: [],
    summary: {
      total_buy: 0,
      exp_revenue: 0,
      exp_profit: 0,
      low_margin_count: 0,
    },
    notes: ["Manual order mode. Search the catalog above to add items."],
  };
  planStore.set(manual);
  return manual;
}
