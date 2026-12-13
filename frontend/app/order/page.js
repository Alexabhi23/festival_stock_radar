"use client";

import { useEffect, useMemo, useState } from "react";
import { useRouter } from "next/navigation";

import AppShell from "@/components/AppShell";
import { LowMarginFlag, SourceBadge, StatusChip } from "@/components/Chips";
import { api } from "@/lib/api";
import { clampInt, estimateRupees, percent, rupees, toNumber } from "@/lib/format";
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

  async function saveOrder() {
    setSaving(true);
    setError("");
    try {
      const response = await api.saveOrder(
        {
          shop,
          festival: plan?.festival?.name || null,
          source: plan?.source || "rules",
          items: rows.map((row) => ({
            item: row.item,
            catalog_id: row.catalog_id,
            category: row.category,
            qty: clampInt(row.qty, 0, 99999),
            buy: computeRow(row).buy,
            sell: computeRow(row).sell,
            have: row.have,
            target: row.target,
          })),
        },
        authToken()
      );
      setSaved(response);
    } catch (caught) {
      setError(caught.message || "Could not save the order.");
    } finally {
      setSaving(false);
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
                      {row.estimate ? (
                        <span className="small muted" title="Estimate from your catalog">
                          ~
                        </span>
                      ) : null}
                    </td>

                    <td className="num">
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
                      {row.estimate ? (
                        <span className="small muted" title="Estimate from your catalog">
                          ~
                        </span>
                      ) : null}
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

        <p className="help">
          Prices marked ~ are estimates from your catalog. Change any number and the mark goes away.
        </p>
      </div>

      <div className="dock">
        <div className="inner">
          <button
            type="button"
            className="btn block cta"
            onClick={saveOrder}
            disabled={saving}
          >
            {saving ? "Saving…" : `Save order · ${totals.units} units`}
          </button>
        </div>
      </div>
    </AppShell>
  );
}
