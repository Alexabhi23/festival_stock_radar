"use client";

import { useEffect, useMemo, useState } from "react";
import { useRouter } from "next/navigation";

import AppShell from "@/components/AppShell";
import { LowMarginFlag, SourceBadge, StatusChip } from "@/components/Chips";
import { api } from "@/lib/api";
import { clampInt, percent, rupees, toNumber } from "@/lib/format";
import { buildOrderPdf, buildOrderText } from "@/lib/pdf";
import { downloadBlob, shareOrderPdf } from "@/lib/share";
import { authToken, planStore, session, shopStore } from "@/lib/session";

const LOW_MARGIN_PCT = 5.0;

/**
 * Recompute one row exactly the way the backend does, so what the shopkeeper
 * sees while typing is what gets saved. The server still recomputes on POST —
 * this is for the screen, not for the record.
 */
function computeRow(row) {
  const buy = Math.max(0, toNumber(row.buy));
  const sell = Math.max(0, toNumber(row.sell));
  const margin = Math.round((sell - buy) * 100) / 100;
  const marginPct = sell > 0 ? Math.round((margin / sell) * 1000) / 10 : 0;
  return { buy, sell, margin, marginPct, lowMargin: marginPct < LOW_MARGIN_PCT };
}

export default function OrderPage() {
  const router = useRouter();

  const [shop, setShop] = useState(null);
  const [plan, setPlan] = useState(null);
  const [rows, setRows] = useState([]);
  const [saving, setSaving] = useState(false);
  const [saved, setSaved] = useState(null);
  const [sending, setSending] = useState("");
  const [shareInfo, setShareInfo] = useState(null);
  const [error, setError] = useState("");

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

    const savedPlan = planStore.get();
    if (!savedPlan?.order?.length) {
      router.replace("/recommend");
      return;
    }
    setPlan(savedPlan);
    setRows(
      savedPlan.order.map((row) => ({
        ...row,
        estimate: row.estimate !== false,
        have: row.have ?? 0,
        target: row.target ?? 0,
      }))
    );
  }, [router]);

  const totals = useMemo(() => {
    let totalBuy = 0;
    let revenue = 0;
    let lowMarginCount = 0;

    for (const row of rows) {
      const computed = computeRow(row);
      const qty = clampInt(row.qty, 0, 99999);
      totalBuy += qty * computed.buy;
      revenue += qty * computed.sell;
      if (computed.lowMargin) lowMarginCount += 1;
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

  function update(index, field, value) {
    setRows((current) =>
      current.map((row, position) => {
        if (position !== index) return row;
        if (field === "qty") return { ...row, qty: clampInt(value, 0, 99999) };
        // A price the shopkeeper typed is no longer a catalog estimate, so the
        // "~" comes off that row.
        return { ...row, [field]: toNumber(value), estimate: false };
      })
    );
    setSaved(null);
  }

  /** Every row as the PDF and the backend need it. Buy price only for the PDF. */
  function orderLines() {
    return rows.map((row) => {
      const computed = computeRow(row);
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
    });
  }

  async function persistOrder() {
    const response = await api.saveOrder(
      {
        shop,
        festival: plan?.festival?.name || null,
        source: plan?.source || "rules",
        items: orderLines(),
      },
      authToken()
    );
    setSaved(response);
    return response;
  }

  async function saveOrder() {
    setSaving(true);
    setError("");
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
  async function makePdf() {
    return buildOrderPdf({
      shop,
      items: orderLines().map((line) => ({ item: line.item, qty: line.qty, buy: line.buy })),
      festival: plan?.festival?.name,
      orderId: saved?.order_id || "draft",
    });
  }

  async function handleDownload() {
    setSending("pdf");
    setError("");
    try {
      const { blob, filename } = await makePdf();
      downloadBlob(blob, filename);
      setShareInfo({ method: "downloaded" });
    } catch (caught) {
      setError(caught.message || "Could not make the PDF.");
    } finally {
      setSending("");
    }
  }

  async function handleSend() {
    setSending("share");
    setError("");
    setShareInfo(null);
    try {
      const lines = orderLines();
      const { blob, filename } = await makePdf();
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

      // Saving is best effort and must never block sending.
      if (result.method !== "cancelled") {
        try {
          await persistOrder();
        } catch {
          // The order was shared; a save failure is worth a warning, not a stop.
        }
      }
    } catch (caught) {
      setError(caught.message || "Could not share the order.");
    } finally {
      setSending("");
    }
  }


  if (!plan) {
    return (
      <AppShell step="order">
        <div className="box">
          <p className="muted">Loading your order…</p>
        </div>
      </AppShell>
    );
  }

  return (
    <AppShell
      step="order"
      title="Order table"
      hindi="ऑर्डर की सूची"
      subtitle="Every box can be changed. Type the real number you want."
    >
      <div className="stack">
        <div className="row between wrap">
          <SourceBadge source={plan.source} />
          {plan.festival ? (
            <span className="chip low small">{plan.festival.name}</span>
          ) : (
            <span className="chip ghost small">weekly restock</span>
          )}
        </div>

        <div className="tablewrap">
          <table className="order">
            <thead>
              <tr>
                <th>Item</th>
                <th className="num">Qty</th>
                <th className="num">Buy</th>
                <th className="num">Sell</th>
                <th className="num">Margin</th>
                <th>Status</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((row, index) => {
                const computed = computeRow(row);
                return (
                  <tr key={row.catalog_id || `${row.item}-${index}`}>
                    <td className="name">
                      {row.item}
                      <span className="cat">{row.category || "custom"}</span>
                    </td>

                    <td className="num">
                      <input
                        className="cell"
                        type="number"
                        inputMode="numeric"
                        min={0}
                        aria-label={`Quantity for ${row.item}`}
                        value={row.qty}
                        onChange={(event) => update(index, "qty", event.target.value)}
                      />
                    </td>

                    <td className="num">
                      <span className="cellwrap">
                        {row.estimate ? (
                          <span className="tilde" title="Estimate from your catalog">
                            ~
                          </span>
                        ) : null}
                        <input
                          className="cell"
                          type="number"
                          inputMode="decimal"
                          min={0}
                          step="0.5"
                          aria-label={`Buy price for ${row.item}`}
                          value={row.buy}
                          onChange={(event) => update(index, "buy", event.target.value)}
                        />
                      </span>
                    </td>

                    <td className="num">
                      <span className="cellwrap">
                        {row.estimate ? (
                          <span className="tilde" title="Estimate from your catalog">
                            ~
                          </span>
                        ) : null}
                        <input
                          className="cell"
                          type="number"
                          inputMode="decimal"
                          min={0}
                          step="0.5"
                          aria-label={`Sell price for ${row.item}`}
                          value={row.sell}
                          onChange={(event) => update(index, "sell", event.target.value)}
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
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>

        <div className="box">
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
            <p className="small" style={{ marginTop: 8, color: "var(--mirchi)", fontWeight: 700 }}>
              {totals.lowMarginCount} items make under 5%. Fine for footfall, not for profit.
            </p>
          ) : null}
        </div>

        {error ? <div className="banner mirchi">{error}</div> : null}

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
            <strong>PDF downloaded.</strong>
            <p className="small muted" style={{ marginTop: 4 }}>
              WhatsApp cannot take a file from a web page, so the order text is
              copied and ready. Open WhatsApp and paste it, or attach the PDF
              yourself.
            </p>
            <a
              className="btn block pista"
              style={{ marginTop: 10 }}
              href={shareInfo.whatsappUrl}
              target="_blank"
              rel="noopener noreferrer"
            >
              Open WhatsApp
            </a>
            {!shop?.supplier_phone ? (
              <p className="help" style={{ marginTop: 8 }}>
                Add your supplier&apos;s phone in the shop profile to address it
                automatically.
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

        <div className="row">
          <button
            type="button"
            className="btn sm paper"
            onClick={saveOrder}
            disabled={saving || Boolean(sending)}
          >
            {saving ? "Saving…" : "Save order"}
          </button>
          <button
            type="button"
            className="btn sm paper"
            onClick={handleDownload}
            disabled={Boolean(sending) || saving}
          >
            {sending === "pdf" ? "Making PDF…" : "Download PDF"}
          </button>
        </div>

        <p className="help">
          Prices marked ~ are estimates from your catalog. Change any number and the mark goes away.
          The supplier PDF shows your buy price only.
        </p>
      </div>

      <div className="dock">
        <div className="inner">
          <button
            type="button"
            className="btn cta"
            onClick={handleSend}
            disabled={Boolean(sending) || saving}
          >
            {sending === "share" ? "Opening…" : "Send to supplier"}
          </button>
        </div>
      </div>
    </AppShell>
  );
}
