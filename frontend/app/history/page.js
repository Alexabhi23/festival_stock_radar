"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";

import AppShell from "@/components/AppShell";
import { SourceBadge } from "@/components/Chips";
import EmptyStateCard from "@/components/EmptyStateCard";
import KpiStrip from "@/components/KpiStrip";
import SkeletonBlock from "@/components/SkeletonBlock";
import { api } from "@/lib/api";
import { rupees } from "@/lib/format";
import {
  ORDER_STATUSES,
  ORDER_STATUS_LABEL,
  formatHistoryTime,
  mergeOrders,
  mergeScans,
  orderToPlan,
} from "@/lib/history";
import { buildOrderPdf } from "@/lib/pdf";
import { downloadBlob } from "@/lib/share";
import {
  authToken,
  orderHistoryStore,
  planStore,
  scanHistoryStore,
  scanStore,
  session,
  shopStore,
} from "@/lib/session";

export default function HistoryPage() {
  const router = useRouter();
  const [tab, setTab] = useState("orders"); // "orders" | "scans"
  const [statusFilter, setStatusFilter] = useState("all");
  const [mode, setMode] = useState("demo");
  const [orders, setOrders] = useState([]);
  const [scans, setScans] = useState([]);
  const [loadingOrders, setLoadingOrders] = useState(false);
  const [loadingScans, setLoadingScans] = useState(false);
  const [busyId, setBusyId] = useState("");
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

  useEffect(() => {
    const active = session.get();
    if (!active) {
      router.replace("/login");
      return undefined;
    }
    setMode(active.mode || "demo");

    const localOrders = orderHistoryStore.list();
    const localScans = scanHistoryStore.list();
    setOrders(mergeOrders([], localOrders));
    setScans(mergeScans([], localScans));

    if (active.mode !== "supabase") {
      return undefined;
    }

    let alive = true;
    const token = authToken();

    setLoadingOrders(true);
    api
      .listOrders(20, token)
      .then((cloud) => {
        if (alive) setOrders(mergeOrders(cloud, orderHistoryStore.list()));
      })
      .catch(() => {
        if (alive) setOrders(mergeOrders([], orderHistoryStore.list()));
      })
      .finally(() => {
        if (alive) setLoadingOrders(false);
      });

    setLoadingScans(true);
    api
      .listScans(20, token)
      .then((cloud) => {
        if (alive) setScans(mergeScans(cloud, scanHistoryStore.list()));
      })
      .catch(() => {
        if (alive) setScans(mergeScans([], scanHistoryStore.list()));
      })
      .finally(() => {
        if (alive) setLoadingScans(false);
      });

    return () => {
      alive = false;
    };
  }, [router]);

  async function handleStatusChange(order, nextStatus) {
    setError("");
    setNotice("");
    const orderId = order.order_id;
    orderHistoryStore.updateStatus(orderId, nextStatus);
    setOrders((prev) =>
      prev.map((entry) =>
        entry.order_id === orderId ? { ...entry, status: nextStatus } : entry
      )
    );

    const isLocalOnly = String(orderId).startsWith("local-");
    if (mode === "supabase" && !isLocalOnly) {
      setBusyId(`status-${orderId}`);
      try {
        await api.updateOrderStatus(orderId, nextStatus, authToken());
        setNotice(`Order marked as ${nextStatus}.`);
      } catch (caught) {
        setError(
          caught?.message
            ? `Updated on this phone, but cloud sync failed (${caught.message}).`
            : "Updated on this phone, but cloud sync failed."
        );
      } finally {
        setBusyId("");
      }
    }
  }

  function handleOpenOrder(order) {
    const hydrated = orderToPlan(order);
    planStore.set(hydrated);
    if (typeof window !== "undefined") {
      window.dispatchEvent(new CustomEvent("fsr:plan-updated"));
    }
    router.push("/order");
  }

  async function handleDownloadPdf(order) {
    setError("");
    setNotice("");
    setBusyId(`pdf-${order.order_id}`);
    try {
      const shop = order.shop || shopStore.get() || { name: "Shop" };
      const { blob, filename } = await buildOrderPdf({
        shop,
        items: (order.items || []).map((line) => ({
          item: line.item,
          qty: line.qty,
          buy: line.buy,
        })),
        festival: order.festival,
        orderId: order.order_id,
      });
      downloadBlob(blob, filename);
      setNotice(`PDF downloaded (${filename}).`);
    } catch (caught) {
      setError(caught?.message || "Could not create PDF for this order.");
    } finally {
      setBusyId("");
    }
  }

  function handleUseScan(entry) {
    scanStore.set({
      scan_id: entry.scan_id || null,
      source: entry.source || "catalog",
      cached: Boolean(entry.cached),
      image_url: entry.image_url || null,
      items: entry.items || [],
      unmatched: entry.unmatched || [],
      note: entry.note || "Loaded from scan history.",
    });
    router.push("/scan");
  }

  const totalBuySum = orders.reduce((acc, o) => acc + (Number(o.total_buy) || 0), 0);
  const totalProfitSum = orders.reduce((acc, o) => acc + (Number(o.exp_profit) || 0), 0);
  const filteredOrders =
    statusFilter === "all" ? orders : orders.filter((o) => o.status === statusFilter);

  return (
    <AppShell
      title="Order & Scan History"
      hindi="ऑर्डर और स्कैन इतिहास"
      subtitle="Re-open past supplier orders, update status, or reuse an earlier shelf scan."
    >
      <div className="stack">
        <KpiStrip
          items={[
            {
              label: "Saved Orders",
              hindi: "कुल ऑर्डर",
              value: String(orders.length),
              sub: `${scans.length} shelf scans`,
              tone: "haldi",
            },
            {
              label: "Total PO Value",
              hindi: "कुल खरीद",
              value: rupees(totalBuySum),
              sub: "Across saved orders",
              tone: "paper",
            },
            {
              label: "Est. Profit",
              hindi: "अनुमानित मुनाफ़ा",
              value: rupees(totalProfitSum),
              sub: "Retail margin",
              tone: "pista",
            },
          ]}
        />

        <div className="seg-bar" role="tablist" aria-label="History sections">
          <button
            type="button"
            role="tab"
            aria-selected={tab === "orders"}
            className={`seg-btn${tab === "orders" ? " active" : ""}`}
            onClick={() => {
              setTab("orders");
              setError("");
              setNotice("");
            }}
          >
            Orders · ऑर्डर ({orders.length})
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={tab === "scans"}
            className={`seg-btn${tab === "scans" ? " active" : ""}`}
            onClick={() => {
              setTab("scans");
              setError("");
              setNotice("");
            }}
          >
            Shelf Scans · स्कैन ({scans.length})
          </button>
        </div>

        {error ? <div className="banner mirchi shake-err">{error}</div> : null}
        {notice ? <div className="banner pista">{notice}</div> : null}

        {tab === "orders" ? (
          loadingOrders && orders.length === 0 ? (
            <SkeletonBlock variant="cards" count={3} />
          ) : orders.length > 0 ? (
            <div className="stack">
              <div className="row wrap" style={{ gap: 6 }} role="group" aria-label="Filter by status">
                {["all", ...ORDER_STATUSES].map((st) => (
                  <button
                    key={st}
                    type="button"
                    className={statusFilter === st ? "chip low small" : "chip ghost small"}
                    style={{ cursor: "pointer", fontFamily: "inherit" }}
                    onClick={() => setStatusFilter(st)}
                  >
                    {st === "all" ? `All (${orders.length})` : ORDER_STATUS_LABEL[st] || st}
                  </button>
                ))}
              </div>

              {filteredOrders.length > 0 ? (
                <div className="card-grid">
                  {filteredOrders.map((order) => {
                    const items = order.items || [];
                    const preview = items.slice(0, 4);
                    const extraCount = Math.max(0, items.length - preview.length);
                    const isStatusBusy = busyId === `status-${order.order_id}`;
                    const isPdfBusy = busyId === `pdf-${order.order_id}`;

                    return (
                      <article
                        key={order.order_id}
                        className="box lift stack snap-in"
                        style={{ gap: 10 }}
                      >
                        <div className="row between wrap" style={{ gap: 6 }}>
                          <div className="stack" style={{ gap: 2 }}>
                            <strong>{order.festival || "Weekly restock · साप्ताहिक स्टॉक"}</strong>
                            <span className="small muted">
                              {formatHistoryTime(order.created_at)} ·{" "}
                              {order.persisted ? "Cloud" : "This phone"}
                            </span>
                          </div>
                          <span className={`chip ${order.status}`}>
                            {ORDER_STATUS_LABEL[order.status] || order.status}
                          </span>
                        </div>

                        <div className="row between wrap" style={{ gap: 8 }}>
                          <SourceBadge source={order.source} />
                          <div className="row" style={{ gap: 12 }}>
                            <span className="small">
                              Buy: <strong className="mono">{rupees(order.total_buy)}</strong>
                            </span>
                            <span className="small">
                              Profit: <strong className="mono">{rupees(order.exp_profit)}</strong>
                            </span>
                          </div>
                        </div>

                        {preview.length > 0 ? (
                          <div className="row wrap" style={{ gap: 6 }}>
                            {preview.map((item, idx) => (
                              <span
                                key={`${order.order_id}-${item.catalog_id || item.item}-${idx}`}
                                className="chip ghost small"
                              >
                                {item.item} × {item.qty}
                              </span>
                            ))}
                            {extraCount > 0 ? (
                              <span className="chip ghost small">+{extraCount} more</span>
                            ) : null}
                          </div>
                        ) : null}

                        <div className="field">
                          <span className="label small">Order status · स्थिति बदलें</span>
                          <div className="seg-bar">
                            {ORDER_STATUSES.map((st) => (
                              <button
                                key={st}
                                type="button"
                                className={`seg-btn${order.status === st ? " active pista" : ""}`}
                                style={{ fontSize: 12, padding: "7px 4px" }}
                                disabled={isStatusBusy}
                                onClick={() => handleStatusChange(order, st)}
                              >
                                {st}
                              </button>
                            ))}
                          </div>
                        </div>

                        <div className="row wrap" style={{ gap: 8, marginTop: "auto" }}>
                          <button
                            type="button"
                            className="btn sm"
                            style={{ flex: 1 }}
                            onClick={() => handleOpenOrder(order)}
                            disabled={!items.length}
                          >
                            Open in Order · खोलें
                          </button>
                          <button
                            type="button"
                            className="btn sm paper"
                            style={{ flex: 1 }}
                            onClick={() => handleDownloadPdf(order)}
                            disabled={isPdfBusy || !items.length}
                          >
                            {isPdfBusy ? "Making PDF…" : "Download PDF · PDF"}
                          </button>
                        </div>
                      </article>
                    );
                  })}
                </div>
              ) : (
                <div className="box paper">
                  <p className="small muted">No orders match the &ldquo;{statusFilter}&rdquo; filter.</p>
                </div>
              )}
            </div>
          ) : (
            <EmptyStateCard
              badge="Orders"
              title="No orders saved yet"
              hindi="अभी कोई ऑर्डर नहीं सहेजा गया"
              body="Create your first festival purchase order from a shelf photo or pick items manually from the catalog."
              steps={[
                "Scan your shelf or add items manually",
                "Adjust quantities, buy rates, and margins",
                "Save, download PDF, or send on WhatsApp",
              ]}
              primary={{ label: "Scan shelf · स्कैन करें →", href: "/scan" }}
              secondary={{ label: "Manual order · नया ऑर्डर", href: "/order?manual=1" }}
            />
          )
        ) : loadingScans && scans.length === 0 ? (
          <SkeletonBlock variant="cards" count={3} />
        ) : scans.length > 0 ? (
          <div className="card-grid">
            {scans.map((entry) => {
              const items = entry.items || [];
              const preview = items.slice(0, 5);
              const extraCount = Math.max(0, items.length - preview.length);
              const unmatchedCount = Array.isArray(entry.unmatched) ? entry.unmatched.length : 0;

              return (
                <article key={entry.scan_id} className="box lift stack snap-in" style={{ gap: 10 }}>
                  <div className="row between wrap" style={{ gap: 6 }}>
                    <div className="row" style={{ gap: 10 }}>
                      {entry.image_url ? (
                        /* eslint-disable-next-line @next/next/no-img-element */
                        <img
                          src={entry.image_url}
                          alt="Scanned shelf"
                          className="thumb"
                          style={{ width: 54, height: 54 }}
                        />
                      ) : null}
                      <div className="stack" style={{ gap: 2 }}>
                        <strong>{items.length} items detected</strong>
                        <span className="small muted">
                          {formatHistoryTime(entry.created_at)}
                          {entry.cached ? " · demo shelf" : ""}
                          {unmatchedCount ? ` · ${unmatchedCount} unpriced` : ""}
                        </span>
                      </div>
                    </div>
                    <SourceBadge source={entry.source} label="read by" />
                  </div>

                  {preview.length > 0 ? (
                    <div className="row wrap" style={{ gap: 6 }}>
                      {preview.map((item, idx) => (
                        <span
                          key={`${entry.scan_id}-${item.catalog_id || item.item}-${idx}`}
                          className="chip ghost small"
                        >
                          {item.catalog_name || item.item} × {item.qty}
                        </span>
                      ))}
                      {extraCount > 0 ? (
                        <span className="chip ghost small">+{extraCount} more</span>
                      ) : null}
                    </div>
                  ) : null}

                  <div style={{ marginTop: "auto" }}>
                    <button
                      type="button"
                      className="btn sm block"
                      onClick={() => handleUseScan(entry)}
                      disabled={!items.length}
                    >
                      Use this scan · उपयोग करें
                    </button>
                  </div>
                </article>
              );
            })}
          </div>
        ) : (
          <EmptyStateCard
            badge="Shelf Scans"
            title="No shelf scans yet"
            hindi="अभी कोई स्कैन नहीं"
            body="Take a shelf photo or load the demo shelf to detect items and save scans here."
            steps={[
              "Open Shelf Scan and snap a clear rack photo",
              "Review detected quantities or add missed items",
              "Generate your festival-ready order plan",
            ]}
            primary={{ label: "Go to shelf scan · स्कैन पर जाएं →", href: "/scan" }}
            secondary={{ label: "Manual order · नया ऑर्डर", href: "/order?manual=1" }}
          />
        )}
      </div>
    </AppShell>
  );
}
