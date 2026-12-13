"use client";

import Link from "next/link";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useRouter } from "next/navigation";

import AppShell from "@/components/AppShell";
import CatalogPicker from "@/components/CatalogPicker";
import { LowMarginFlag, SourceBadge, StatusChip } from "@/components/Chips";
import EmptyStateCard from "@/components/EmptyStateCard";
import SkeletonBlock from "@/components/SkeletonBlock";
import { api } from "@/lib/api";
import { clampInt, percent, rupees, toNumber } from "@/lib/format";
import { buildOrderPdf, buildOrderText } from "@/lib/pdf";
import {
  buildOrderRow,
  computeRowMetrics,
  ensureManualPlan,
  recomputePlanSummary,
} from "@/lib/plan";
import { downloadBlob, shareOrderPdf } from "@/lib/share";
import {
  authToken,
  orderHistoryStore,
  planStore,
  session,
  shopStore,
} from "@/lib/session";

function sanitizeDecimalDraft(raw) {
  const cleaned = String(raw ?? "").replace(/[^0-9.]/g, "");
  const dot = cleaned.indexOf(".");
  if (dot === -1) return cleaned;
  return cleaned.slice(0, dot + 1) + cleaned.slice(dot + 1).replace(/\./g, "");
}

function sanitizeIntDraft(raw) {
  return String(raw ?? "").replace(/\D/g, "");
}

function toDraftRow(row) {
  const qty = clampInt(row.qty, 0, 99999);
  const buy = Math.max(0, toNumber(row.buy));
  const sell = Math.max(0, toNumber(row.sell));
  return {
    ...row,
    qty,
    buy,
    sell,
    qtyInput: String(qty),
    buyInput: String(buy),
    sellInput: String(sell),
    estimate: row.estimate !== false,
    have: row.have ?? 0,
    target: row.target ?? 0,
  };
}

export default function OrderPage() {
  const router = useRouter();

  const [shop, setShop] = useState(null);
  const [plan, setPlan] = useState(null);
  const [rows, setRows] = useState([]);
  const [saving, setSaving] = useState(false);
  const [saved, setSaved] = useState(null);
  const [saveWarning, setSaveWarning] = useState("");
  const [sending, setSending] = useState("");
  const [shareInfo, setShareInfo] = useState(null);
  const [error, setError] = useState("");
  const localDraftIdRef = useRef(`local-draft-${Date.now().toString(36)}`);

  const syncFromStore = useCallback(() => {
    const savedPlan = planStore.get();
    if (!savedPlan) return false;
    setPlan(savedPlan);
    setRows((savedPlan.order || []).map(toDraftRow));
    return true;
  }, []);

  useEffect(() => {
    if (!session.get()) {
      router.replace("/login");
      return;
    }
    const savedShop = shopStore.get();
    if (!savedShop) {
      router.replace("/shop");
      return;
    }
    setShop(savedShop);

    const isManualMode =
      typeof window !== "undefined" &&
      new URLSearchParams(window.location.search).get("manual") === "1";

    let savedPlan = planStore.get();
    if (!savedPlan && isManualMode) {
      savedPlan = ensureManualPlan();
    }
    if (!savedPlan) {
      router.replace("/recommend");
      return;
    }
    if (!savedPlan.order?.length && !isManualMode && savedPlan.source !== "catalog") {
      router.replace("/recommend");
      return;
    }
    setPlan(savedPlan);
    setRows((savedPlan.order || []).map(toDraftRow));

    const onPlanUpdated = () => {
      syncFromStore();
      setSaved(null);
      setSaveWarning("");
    };
    window.addEventListener("fsr:plan-updated", onPlanUpdated);
    return () => window.removeEventListener("fsr:plan-updated", onPlanUpdated);
  }, [router, syncFromStore]);

  const totals = useMemo(() => {
    let totalBuy = 0;
    let revenue = 0;
    let lowMarginCount = 0;

    for (const row of rows) {
      const computed = computeRowMetrics(row.buy, row.sell);
      const qty = clampInt(row.qty, 0, 99999);
      totalBuy += qty * computed.buy;
      revenue += qty * computed.sell;
      if (qty > 0 && computed.lowMargin) lowMarginCount += 1;
    }

    const round = (value) => Math.round(value * 100) / 100;
    return {
      totalBuy: round(totalBuy),
      revenue: round(revenue),
      profit: round(revenue - totalBuy),
      lowMarginCount,
      units: rows.reduce((sum, row) => sum + clampInt(row.qty, 0, 99999), 0),
    };
  }, [rows]);

  const addedIds = useMemo(() => {
    const set = new Set();
    for (const row of rows) {
      if (row.catalog_id) set.add(row.catalog_id);
      if (row.item) set.add(String(row.item).toLowerCase());
    }
    return set;
  }, [rows]);

  function persistPlanDraft(nextRows) {
    if (!plan) return;
    const cleanOrder = nextRows.map(({ qtyInput, buyInput, sellInput, ...rest }) => rest);
    const nextPlan = {
      ...plan,
      order: cleanOrder,
      summary: recomputePlanSummary(cleanOrder),
    };
    setPlan(nextPlan);
    planStore.set(nextPlan);
  }

  function update(index, field, rawValue) {
    const nextRows = rows.map((row, position) => {
      if (position !== index) return row;
      if (field === "qty") {
        const draft = sanitizeIntDraft(rawValue);
        const numeric = draft === "" ? 0 : clampInt(draft, 0, 99999);
        return { ...row, qty: numeric, qtyInput: draft };
      }
      const draft = sanitizeDecimalDraft(rawValue);
      const numeric =
        draft === "" || draft === "." ? 0 : Math.max(0, toNumber(draft, 0));
      // A price the shopkeeper typed is no longer a catalog estimate, so the
      // "~" comes off that row.
      return {
        ...row,
        [field]: numeric,
        [`${field}Input`]: draft,
        estimate: false,
      };
    });

    setRows(nextRows);
    persistPlanDraft(nextRows);
    setSaved(null);
    setSaveWarning("");
  }

  function handleBlur(index, field) {
    const nextRows = rows.map((row, position) => {
      if (position !== index) return row;
      if (field === "qty") {
        const numeric = clampInt(row.qtyInput, 0, 99999);
        return { ...row, qty: numeric, qtyInput: String(numeric) };
      }
      const numeric = Math.max(
        0,
        Math.round(toNumber(row[`${field}Input`], 0) * 100) / 100
      );
      return {
        ...row,
        [field]: numeric,
        [`${field}Input`]: String(numeric),
      };
    });

    setRows(nextRows);
    persistPlanDraft(nextRows);
  }

  function removeRow(index) {
    const nextRows = rows.filter((_, position) => position !== index);
    setRows(nextRows);
    persistPlanDraft(nextRows);
    setSaved(null);
    setSaveWarning("");
    setError("");
  }

  function handleAddCatalogItem(entry) {
    setError("");
    const targetName = entry.item.trim().toLowerCase();
    const existingIndex = rows.findIndex((row) => {
      if (entry.catalog_id && row.catalog_id) {
        return row.catalog_id === entry.catalog_id;
      }
      return String(row.item || "").trim().toLowerCase() === targetName;
    });

    let nextRows;
    if (existingIndex >= 0) {
      nextRows = rows.map((row, idx) => {
        if (idx !== existingIndex) return row;
        const nextQty = clampInt((row.qty || 0) + 1, 1, 99999);
        return { ...row, qty: nextQty, qtyInput: String(nextQty) };
      });
    } else {
      nextRows = [...rows, toDraftRow(buildOrderRow(entry, 1))];
    }

    setRows(nextRows);
    persistPlanDraft(nextRows);
    setSaved(null);
    setSaveWarning("");
  }

  /** Every active row (qty > 0) as the PDF and the backend need it. */
  function orderLines() {
    return rows
      .map((row) => {
        const computed = computeRowMetrics(row.buy, row.sell);
        return {
          item: row.item,
          catalog_id: row.catalog_id,
          category: row.category,
          qty: clampInt(row.qty, 0, 99999),
          buy: computed.buy,
          sell: computed.sell,
          have: row.have,
          target: row.target,
        };
      })
      .filter((line) => line.qty > 0);
  }

  function recordOrderHistory({ orderId, items, status = "draft", response = null }) {
    const id = response?.order_id || orderId || saved?.order_id || localDraftIdRef.current;
    orderHistoryStore.upsert({
      order_id: id,
      created_at: response?.created_at || saved?.created_at || new Date().toISOString(),
      festival: plan?.festival?.name || null,
      source: plan?.source || "rules",
      status,
      items: response?.items || items,
      total_buy: response?.total_buy ?? totals.totalBuy,
      exp_revenue: response?.exp_revenue ?? totals.revenue,
      exp_profit: response?.exp_profit ?? totals.profit,
      persisted: Boolean(response?.persisted ?? saved?.persisted),
      shop,
    });
    return id;
  }

  async function persistOrder() {
    const lines = orderLines();
    if (!lines.length) {
      throw new Error("Add at least 1 unit to order first.");
    }
    const response = await api.saveOrder(
      {
        shop,
        festival: plan?.festival?.name || null,
        source: plan?.source || "rules",
        items: lines,
      },
      authToken()
    );
    setSaved(response);
    setSaveWarning("");
    recordOrderHistory({
      orderId: response?.order_id,
      items: lines,
      status: response?.status || "draft",
      response,
    });
    return response;
  }

  async function saveOrder() {
    if (!orderLines().length) {
      setError("Add at least 1 unit to order first.");
      return;
    }
    setSaving(true);
    setError("");
    setSaveWarning("");
    try {
      await persistOrder();
    } catch (caught) {
      setError(caught.message || "Could not save the order.");
    } finally {
      setSaving(false);
    }
  }

  /**
   * The PDF is built entirely in the browser from the rows on screen. It never
   * waits for the API — so if Render is asleep or the network is gone, the
   * shopkeeper can still print or share the order.
   */
  async function makePdf(orderId = saved?.order_id || "draft") {
    return buildOrderPdf({
      shop,
      items: orderLines().map((line) => ({ item: line.item, qty: line.qty, buy: line.buy })),
      festival: plan?.festival?.name,
      orderId,
    });
  }

  async function handleDownload() {
    const lines = orderLines();
    if (!lines.length) {
      setError("Add at least 1 unit to order first.");
      return;
    }
    setSending("pdf");
    setError("");
    try {
      const { blob, filename } = await makePdf();
      downloadBlob(blob, filename);
      setShareInfo({ method: "downloaded" });
      recordOrderHistory({
        orderId: saved?.order_id || localDraftIdRef.current,
        items: lines,
        status: saved?.status || "draft",
      });
    } catch (caught) {
      setError(caught.message || "Could not make the PDF.");
    } finally {
      setSending("");
    }
  }

  async function handleSend() {
    const lines = orderLines();
    if (!lines.length) {
      setError("Add at least 1 unit to order first.");
      return;
    }

    setSending("share");
    setError("");
    setSaveWarning("");
    setShareInfo(null);

    try {
      // Best effort: save first so the PDF carries the real order_id whenever
      // the backend is reachable, without ever blocking PDF creation or share.
      let orderId = saved?.order_id || localDraftIdRef.current;
      let savedResponse = saved;
      try {
        savedResponse = await persistOrder();
        if (savedResponse?.order_id) {
          orderId = savedResponse.order_id;
        }
      } catch (saveError) {
        setSaveWarning(
          saveError?.message
            ? `Could not save order to cloud (${saveError.message}). Sharing PDF anyway.`
            : "Could not save order to cloud. Sharing PDF anyway."
        );
      }

      const { blob, filename } = await makePdf(orderId);
      const text = buildOrderText({
        shop,
        items: lines.map((line) => ({ item: line.item, qty: line.qty, buy: line.buy })),
        festival: plan?.festival?.name,
      });

      const result = await shareOrderPdf({
        blob,
        filename,
        text,
        phone: shop?.supplier_phone,
      });
      setShareInfo(result);

      if (result?.method !== "cancelled") {
        recordOrderHistory({
          orderId,
          items: lines,
          status: "sent",
          response: savedResponse,
        });
        if (savedResponse?.persisted && !String(orderId).startsWith("local-")) {
          api.updateOrderStatus(orderId, "sent", authToken()).catch(() => {});
        }
      }
    } catch (caught) {
      setError(caught.message || "Could not share the order.");
    } finally {
      setSending("");
    }
  }

  const hasOrderItems = orderLines().length > 0;
  const zeroQtyCount = rows.filter((row) => clampInt(row.qty, 0, 99999) === 0).length;

  function clearZeroQtyRows() {
    const nextRows = rows.filter((row) => clampInt(row.qty, 0, 99999) > 0);
    setRows(nextRows);
    persistPlanDraft(nextRows);
    setSaved(null);
  }

  if (!plan) {
    return (
      <AppShell step="order">
        <SkeletonBlock variant="table" />
      </AppShell>
    );
  }

  return (
    <AppShell
      step="order"
      title="Order table"
      hindi="ऑर्डर की सूची"
      subtitle="Every box can be changed. Type the real number you want."
      hasDock
    >
      <div className="stack">
        <div className="row between wrap">
          <Link href="/recommend" className="small">
            ← Back to plan · योजना देखें
          </Link>
          {plan.festival ? (
            <span className="chip low small">{plan.festival.name}</span>
          ) : (
            <span className="chip ghost small">weekly restock</span>
          )}
        </div>

        <div className="row between wrap">
          <SourceBadge source={plan.source} />
          <span className="small muted">{totals.units} units total</span>
        </div>

        <div className="desktop-split">
          <div className="desktop-main">
            <CatalogPicker
              onAdd={handleAddCatalogItem}
              addedIds={addedIds}
              buttonLabel="+ Add item · सामान जोड़ें"
            />

            <div className="box paper row between wrap" style={{ padding: "8px 12px", gap: 8 }}>
              <span className="small">
                <strong>~</strong> = catalog estimate, tap to edit ·{" "}
                <span className="muted">~ = अनुमानित दाम, बदलने के लिए टैप करें</span>
              </span>
              {zeroQtyCount > 0 ? (
                <button type="button" className="btn sm paper" onClick={clearZeroQtyRows}>
                  Clear {zeroQtyCount} zero-qty
                </button>
              ) : null}
            </div>

            {rows.length > 0 && !hasOrderItems ? (
              <div className="banner">
                All quantities are 0. Set at least 1 item quantity above to build or send an order.
              </div>
            ) : null}

            {error ? <div className="banner mirchi">{error}</div> : null}
            {saveWarning ? <div className="banner">{saveWarning}</div> : null}

            {saved ? (
              <div className="banner pista">
                <span>
                  <strong>Order saved.</strong> {rupees(saved.total_buy)} to pay,{" "}
                  {rupees(saved.exp_profit)} profit.
                  {saved.note ? ` ${saved.note}` : ""}
                </span>
              </div>
            ) : null}

            {shareInfo?.method === "download" ? (
              <div className="box">
                <div className="row between wrap" style={{ gap: 6 }}>
                  <strong>PDF downloaded.</strong>
                  <span className="chip have small">
                    {shareInfo.copied
                      ? "Order text copied for WhatsApp ✓"
                      : "WhatsApp message ready ✓"}
                  </span>
                </div>
                <p className="small muted" style={{ marginTop: 6 }}>
                  {shareInfo.copied
                    ? "WhatsApp cannot take a file from a web page, so the order text is copied and ready. Open WhatsApp and paste it, or attach the PDF yourself."
                    : "WhatsApp cannot take a file from a web page. Tap Open WhatsApp below with your order text pre-filled, or attach the downloaded PDF yourself."}
                </p>
                <a
                  className="btn block pista"
                  style={{ marginTop: 10 }}
                  href={shareInfo.whatsappUrl}
                  target="_blank"
                  rel="noopener noreferrer"
                >
                  Open WhatsApp · WhatsApp खोलें
                </a>
                {!shop?.supplier_phone ? (
                  <p className="help" style={{ marginTop: 8 }}>
                    Add your supplier&apos;s phone in the shop profile to address it automatically.
                  </p>
                ) : null}
              </div>
            ) : null}

            {shareInfo?.method === "downloaded" ? (
              <div className="banner pista">PDF downloaded. You can attach it anywhere.</div>
            ) : null}

            {shareInfo?.method === "share" ? (
              <div className="banner pista">Sent. Your supplier has the order.</div>
            ) : null}

            {shareInfo?.method === "cancelled" ? (
              <div className="banner">
                Share cancelled. Your order is still ready — tap Send to supplier again anytime.
              </div>
            ) : null}

            <p className="help">
              Prices marked ~ are estimates from your catalog. Change any number and the mark goes away.
              The supplier PDF shows your buy price only.
            </p>
          </div>

          <div className="desktop-aside">
            <div className="box lift">
              <div className="row between">
                <span className="small muted">Total to pay</span>
                <strong className="mono">{rupees(totals.totalBuy)}</strong>
              </div>
              <div className="row between">
                <span className="small muted">You will sell for</span>
                <strong className="mono">{rupees(totals.revenue)}</strong>
              </div>
              <hr className="divider" style={{ margin: "8px 0" }} />
              <div className="row between">
                <span className="small muted">Your profit</span>
                <strong className="mono" style={{ fontSize: 20 }}>
                  {rupees(totals.profit)}
                </strong>
              </div>
              {totals.lowMarginCount ? (
                <p className="err" style={{ marginTop: 8 }}>
                  {totals.lowMarginCount} items make under 5%. Fine for footfall, not for profit.
                </p>
              ) : null}
            </div>

            <div className="row wrap">
              <button
                type="button"
                className="btn sm paper"
                style={{ flex: 1 }}
                onClick={saveOrder}
                disabled={saving || Boolean(sending) || !hasOrderItems}
              >
                {saving ? "Saving…" : "Save order · सेव करें"}
              </button>
              <button
                type="button"
                className="btn sm paper"
                style={{ flex: 1 }}
                onClick={handleDownload}
                disabled={Boolean(sending) || saving || !hasOrderItems}
              >
                {sending === "pdf" ? "Making PDF…" : "Download PDF · PDF"}
              </button>
            </div>
          </div>
        </div>

        {rows.length ? (
          <>
            {/* Desktop / tablet table (> 540px) */}
            <div className="tablewrap order-table-view">
              <table className="order">
                <thead>
                  <tr>
                    <th>Item</th>
                    <th className="num">Qty</th>
                    <th className="num">Buy</th>
                    <th className="num">Sell</th>
                    <th className="num">Margin</th>
                    <th>Status</th>
                    <th aria-label="Remove" />
                  </tr>
                </thead>
                <tbody>
                  {rows.map((row, index) => {
                    const computed = computeRowMetrics(row.buy, row.sell);
                    return (
                      <tr
                        key={row.catalog_id || `${row.item}-${index}`}
                        className={row.qty === 0 ? "row-muted" : undefined}
                      >
                        <td className="name">
                          {row.item}
                          <span className="cat">{row.category || "custom"}</span>
                        </td>

                        <td className="num">
                          <input
                            className="cell"
                            type="text"
                            inputMode="numeric"
                            aria-label={`Quantity for ${row.item}`}
                            value={row.qtyInput}
                            onChange={(event) => update(index, "qty", event.target.value)}
                            onBlur={() => handleBlur(index, "qty")}
                          />
                        </td>

                        <td className="num">
                          <span className="cellwrap">
                            {row.estimate ? (
                              <span className="tilde" aria-label="Catalog estimate">
                                ~
                              </span>
                            ) : null}
                            <input
                              className="cell"
                              type="text"
                              inputMode="decimal"
                              aria-label={`Buy price for ${row.item}`}
                              value={row.buyInput}
                              onChange={(event) => update(index, "buy", event.target.value)}
                              onBlur={() => handleBlur(index, "buy")}
                            />
                          </span>
                        </td>

                        <td className="num">
                          <span className="cellwrap">
                            {row.estimate ? (
                              <span className="tilde" aria-label="Catalog estimate">
                                ~
                              </span>
                            ) : null}
                            <input
                              className="cell"
                              type="text"
                              inputMode="decimal"
                              aria-label={`Sell price for ${row.item}`}
                              value={row.sellInput}
                              onChange={(event) => update(index, "sell", event.target.value)}
                              onBlur={() => handleBlur(index, "sell")}
                            />
                          </span>
                        </td>

                        <td className="num mono">
                          {rupees(computed.margin)}
                          <span className="small muted" style={{ display: "block" }}>
                            {percent(computed.marginPct)}
                          </span>
                        </td>

                        <td>
                          <div className="stack" style={{ gap: 4 }}>
                            <StatusChip status={row.status} />
                            <LowMarginFlag show={computed.lowMargin} />
                          </div>
                        </td>

                        <td className="num">
                          <button
                            type="button"
                            className="btn sm paper"
                            onClick={() => removeRow(index)}
                            aria-label={`Remove ${row.item}`}
                            title="Remove item"
                          >
                            ×
                          </button>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>

            {/* Mobile stacked order cards (<= 540px, zero horizontal scroll) */}
            <div className="order-cards-view">
              {rows.map((row, index) => {
                const computed = computeRowMetrics(row.buy, row.sell);
                const rowKey = row.catalog_id || `${row.item}-${index}`;
                return (
                  <div
                    key={rowKey}
                    className={`order-card snap-in${row.qty === 0 ? " row-muted" : ""}`}
                  >
                    <div className="row between" style={{ alignItems: "flex-start" }}>
                      <div className="stack" style={{ gap: 2, flex: 1, minWidth: 0 }}>
                        <strong>{row.item}</strong>
                        <span className="small muted">{row.category || "custom"}</span>
                      </div>
                      <button
                        type="button"
                        className="btn sm paper"
                        onClick={() => removeRow(index)}
                        aria-label={`Remove ${row.item}`}
                      >
                        Remove ×
                      </button>
                    </div>

                    <div className="row wrap" style={{ gap: 6 }}>
                      <StatusChip status={row.status} />
                      <LowMarginFlag show={computed.lowMargin} />
                    </div>

                    <div className="order-card-inputs">
                      <div className="field">
                        <label className="label small" htmlFor={`m-qty-${index}`}>
                          Qty
                        </label>
                        <input
                          id={`m-qty-${index}`}
                          className="cell"
                          type="text"
                          inputMode="numeric"
                          value={row.qtyInput}
                          onChange={(event) => update(index, "qty", event.target.value)}
                          onBlur={() => handleBlur(index, "qty")}
                        />
                      </div>

                      <div className="field">
                        <label className="label small" htmlFor={`m-buy-${index}`}>
                          {row.estimate ? "~Buy ₹" : "Buy ₹"}
                        </label>
                        <input
                          id={`m-buy-${index}`}
                          className="cell"
                          type="text"
                          inputMode="decimal"
                          value={row.buyInput}
                          onChange={(event) => update(index, "buy", event.target.value)}
                          onBlur={() => handleBlur(index, "buy")}
                        />
                      </div>

                      <div className="field">
                        <label className="label small" htmlFor={`m-sell-${index}`}>
                          {row.estimate ? "~Sell ₹" : "Sell ₹"}
                        </label>
                        <input
                          id={`m-sell-${index}`}
                          className="cell"
                          type="text"
                          inputMode="decimal"
                          value={row.sellInput}
                          onChange={(event) => update(index, "sell", event.target.value)}
                          onBlur={() => handleBlur(index, "sell")}
                        />
                      </div>
                    </div>

                    <div className="row between" style={{ borderTop: "2px solid var(--ink-15)", paddingTop: 8 }}>
                      <span className="small muted">Margin per unit</span>
                      <strong className="mono small">
                        {rupees(computed.margin)} ({percent(computed.marginPct)})
                      </strong>
                    </div>
                  </div>
                );
              })}
            </div>
          </>
        ) : (
          <EmptyStateCard
            tone="haldi"
            badge="Empty Order"
            title="Your order list is empty"
            hindi="ऑर्डर की सूची खाली है"
            body="Search the 101-item kirana catalog above to add items, ask StockRadar Helper, or scan a shelf photo."
            steps={[
              "Search an item above (e.g. Atta, Ghee, Sugar)",
              "Edit quantity, buy rate, or sell price",
              "Save or send buy-price-only PDF on WhatsApp",
            ]}
            primary={{ label: "Scan shelf · स्कैन करें →", href: "/scan" }}
            secondary={{ label: "Back to home · होम", href: "/" }}
          />
        )}
      </div>

      <div className="dock">
        <div className="inner">
          <button
            type="button"
            className="btn cta block"
            onClick={handleSend}
            disabled={Boolean(sending) || saving || !hasOrderItems}
          >
            {sending === "share"
              ? "Opening…"
              : "Send to supplier · सप्लायर को भेजें"}
          </button>
        </div>
      </div>
    </AppShell>
  );
}
