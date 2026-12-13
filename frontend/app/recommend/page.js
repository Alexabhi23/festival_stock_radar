"use client";

import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";

import AppShell from "@/components/AppShell";
import { LowMarginFlag, SourceBadge, StatusChip } from "@/components/Chips";
import { api } from "@/lib/api";
import { daysLabel, estimateRupees, percent, rupees } from "@/lib/format";
import { authToken, planStore, scanStore, session, shopStore } from "@/lib/session";

export default function RecommendPage() {
  const router = useRouter();
  const [shop, setShop] = useState(null);
  const [plan, setPlan] = useState(null);
  const [festivals, setFestivals] = useState([]);
  const [festival, setFestival] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [showSkip, setShowSkip] = useState(false);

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

    const saved = planStore.get();
    if (!saved) {
      router.replace("/scan");
      return;
    }
    setPlan(saved);
    setFestival(saved.festival?.name || "");

    api
      .festivals(savedShop.city)
      .then((list) => setFestivals(list))
      .catch(() => setFestivals([]));
  }, [router]);

  async function replan(nextFestival) {
    const scan = scanStore.get();
    if (!scan?.items?.length) {
      setError("Scan your shelf again first.");
      return;
    }

    setBusy(true);
    setError("");
    try {
      const next = await api.recommend(
        {
          shop,
          scan: scan.items.map((line) => ({
            item: line.item,
            qty: line.qty,
            catalog_id: line.catalog_id,
            catalog_name: line.catalog_name,
            category: line.category,
            confidence: line.confidence,
          })),
          festival: nextFestival || null,
        },
        authToken()
      );
      planStore.set(next);
      setPlan(next);
      setFestival(next.festival?.name || "");
    } catch (caught) {
      setError(caught.message || "Could not rebuild the plan.");
    } finally {
      setBusy(false);
    }
  }

  if (!plan) {
    return (
      <AppShell step="scan">
        <div className="box">
          <p className="muted">Loading your plan…</p>
        </div>
      </AppShell>
    );
  }

  const order = plan.order || [];
  const skip = plan.skip || [];
  const summary = plan.summary || {};

  return (
    <AppShell step="scan" title="Your festival plan" hindi="त्योहार की योजना">
      <div className="stack">
        {/* Which brain answered — constraint 3 */}
        <div className="row between wrap">
          <SourceBadge source={plan.source} />
          <span className="small muted">{order.length} items to order</span>
        </div>

        {plan.festival ? (
          <div className="box haldi">
            <div className="row between">
              <div>
                <h2>{plan.festival.name}</h2>
                <span className="small">
                  {daysLabel(plan.festival.days_away)} · {plan.festival.region}
                </span>
              </div>
              <div style={{ textAlign: "right" }}>
                <div className="big-num">{plan.festival.demand_multiplier}×</div>
                <span className="small">demand</span>
              </div>
            </div>
            <p className="small" style={{ marginTop: 8 }}>
              Lifts: {plan.festival.categories.join(", ")}
            </p>
          </div>
        ) : (
          <div className="box">
            <strong>No festival nearby</strong>
            <p className="small muted">This is a normal weekly restock.</p>
          </div>
        )}

        <div className="box ink">
          <div className="row between">
            <div>
              <span className="small">Buy this</span>
              <div className="big-num">{rupees(summary.total_buy)}</div>
            </div>
            <div style={{ textAlign: "right" }}>
              <span className="small">You will earn</span>
              <div className="big-num">{rupees(summary.exp_profit)}</div>
            </div>
          </div>
          <p className="small" style={{ marginTop: 8, opacity: 0.75 }}>
            Sell for {rupees(summary.exp_revenue)} in total.
            {summary.low_margin_count
              ? ` ${summary.low_margin_count} items make under 5%.`
              : ""}
          </p>
        </div>

        {festivals.length ? (
          <div className="field">
            <label className="label" htmlFor="festival">
              Planning for <span className="hi">किस त्योहार के लिए</span>
            </label>
            <select
              id="festival"
              className="select"
              value={festival}
              disabled={busy}
              onChange={(event) => {
                setFestival(event.target.value);
                replan(event.target.value);
              }}
            >
              {festivals.map((entry) => (
                <option key={`${entry.name}-${entry.date}`} value={entry.name}>
                  {entry.name} — {daysLabel(entry.days_away)}
                </option>
              ))}
            </select>
          </div>
        ) : null}

        {error ? <div className="banner mirchi">{error}</div> : null}

        <h2>Order these</h2>
        <div className="list">
          {order.map((row) => (
            <div key={row.catalog_id || row.item} className="box">
              <div className="row between" style={{ alignItems: "flex-start" }}>
                <div className="stack" style={{ gap: 2, flex: 1 }}>
                  <strong>{row.item}</strong>
                  <span className="small muted">{row.reason}</span>
                </div>
                <div style={{ textAlign: "right" }}>
                  <div className="big-num" style={{ fontSize: 20 }}>
                    {row.qty}
                  </div>
                  <span className="small muted">units</span>
                </div>
              </div>

              <div className="row wrap" style={{ marginTop: 8, gap: 6 }}>
                <StatusChip status={row.status} />
                <LowMarginFlag show={row.low_margin} />
                <span className="chip ghost small">
                  {estimateRupees(row.buy)} buy · {estimateRupees(row.sell)} sell
                </span>
                <span className="chip ghost small">{percent(row.margin_pct)}</span>
              </div>
            </div>
          ))}
        </div>

        {skip.length ? (
          <div className="box paper">
            <button
              type="button"
              className="btn block paper sm"
              onClick={() => setShowSkip((value) => !value)}
            >
              {showSkip ? "Hide" : "Show"} {skip.length} items you do not need
            </button>

            {showSkip ? (
              <div className="list" style={{ marginTop: 10 }}>
                {skip.map((row) => (
                  <div key={row.catalog_id || row.item} className="row between">
                    <span className="small">
                      <strong>{row.item}</strong>
                      <br />
                      <span className="muted">{row.reason}</span>
                    </span>
                    <StatusChip status={row.status} />
                  </div>
                ))}
              </div>
            ) : null}
          </div>
        ) : null}

        {plan.notes?.length ? (
          <div className="box paper">
            {plan.notes.map((note) => (
              <p key={note} className="small muted">
                · {note}
              </p>
            ))}
          </div>
        ) : null}
      </div>

      {order.length ? (
        <div className="dock">
          <div className="inner">
            <button
              type="button"
              className="btn block cta"
              onClick={() => router.push("/order")}
            >
              Open order table →
            </button>
          </div>
        </div>
      ) : null}
    </AppShell>
  );
}
