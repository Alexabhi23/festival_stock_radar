"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";

import AppShell from "@/components/AppShell";
import KpiStrip from "@/components/KpiStrip";
import SkeletonBlock from "@/components/SkeletonBlock";
import { api } from "@/lib/api";
import { daysLabel, rupees } from "@/lib/format";
import { ORDER_STATUS_LABEL, formatHistoryTime, mergeOrders } from "@/lib/history";
import {
  DEMO_SESSION,
  authToken,
  clearAllStores,
  orderHistoryStore,
  planStore,
  scanHistoryStore,
  session,
  shopStore,
} from "@/lib/session";
import { getSupabase } from "@/lib/supabase";

const FLOW_STEPS = [
  {
    num: "1",
    title: "Photo shelf",
    hi: "अलमारी की फोटो लें",
    desc: "Snap a rack photo or pick items manually from the store catalog.",
  },
  {
    num: "2",
    title: "Festival demand plan",
    hi: "त्योहार की मांग योजना",
    desc: "See what sells more for your city's next festival, with buy and sell margins.",
  },
  {
    num: "3",
    title: "Supplier PDF & WhatsApp",
    hi: "सप्लायर PDF और WhatsApp",
    desc: "Send a clean purchase order with buy prices only — never your retail margin.",
  },
];

export default function HomePage() {
  const router = useRouter();
  const [ready, setReady] = useState(false);
  const [currentSession, setCurrentSession] = useState(null);
  const [shop, setShop] = useState(null);
  const [draftPlan, setDraftPlan] = useState(null);
  const [festivals, setFestivals] = useState([]);
  const [festLoading, setFestLoading] = useState(false);
  const [recentOrders, setRecentOrders] = useState([]);
  const [ordersLoading, setOrdersLoading] = useState(false);
  const [scanCount, setScanCount] = useState(0);

  useEffect(() => {
    const active = session.get();
    setCurrentSession(active);

    if (!active) {
      setReady(true);
      return undefined;
    }

    const savedShop = shopStore.get();
    setShop(savedShop);
    setDraftPlan(planStore.get());
    setScanCount(scanHistoryStore.list().length);
    setRecentOrders(mergeOrders([], orderHistoryStore.list()).slice(0, 3));
    setReady(true);

    let alive = true;

    async function loadDashboardData(cityName) {
      setFestLoading(true);
      api
        .festivals(cityName || "", 3)
        .then((list) => {
          if (alive) setFestivals(Array.isArray(list) ? list : []);
        })
        .catch(() => {
          if (alive) setFestivals([]);
        })
        .finally(() => {
          if (alive) setFestLoading(false);
        });

      const localOrders = orderHistoryStore.list();
      if (active.mode === "supabase") {
        setOrdersLoading(true);
        api
          .listOrders(5, authToken())
          .then((cloud) => {
            if (!alive) return;
            setRecentOrders(mergeOrders(cloud, localOrders).slice(0, 3));
          })
          .catch(() => {
            if (!alive) return;
            setRecentOrders(mergeOrders([], localOrders).slice(0, 3));
          })
          .finally(() => {
            if (alive) setOrdersLoading(false);
          });
      }
    }

    if (!savedShop && active.mode === "supabase") {
      const supabase = getSupabase();
      if (supabase) {
        supabase
          .from("shops")
          .select("*")
          .maybeSingle()
          .then(({ data }) => {
            if (!alive) return;
            if (data && data.name) {
              const profile = {
                name: data.name || "",
                type: data.type || "Kirana",
                city: data.city || "",
                supplier_name: data.supplier_name || "",
                supplier_phone: data.supplier_phone || "",
              };
              shopStore.set(profile);
              setShop(profile);
              loadDashboardData(profile.city);
            } else {
              loadDashboardData("");
            }
          })
          .catch(() => {
            if (alive) loadDashboardData("");
          });
      } else {
        loadDashboardData("");
      }
    } else {
      loadDashboardData(savedShop?.city || "");
    }

    const onPlanUpdated = () => {
      if (alive) setDraftPlan(planStore.get());
    };
    window.addEventListener("fsr:plan-updated", onPlanUpdated);

    return () => {
      alive = false;
      window.removeEventListener("fsr:plan-updated", onPlanUpdated);
    };
  }, []);

  function startDemoShop() {
    const supabase = getSupabase();
    if (supabase) {
      supabase.auth.signOut().catch(() => {});
    }
    clearAllStores();
    session.set(DEMO_SESSION);
    router.push("/shop");
  }

  function openChatHelper() {
    if (typeof window !== "undefined") {
      window.dispatchEvent(new CustomEvent("fsr:open-chat"));
    }
  }

  if (!ready) {
    return (
      <AppShell>
        <SkeletonBlock variant="split" />
      </AppShell>
    );
  }

  if (!currentSession) {
    return (
      <AppShell>
        <div className="stack" style={{ gap: 20 }}>
          <section className="hero-split">
            <div className="hero-main box haldi lift stack" style={{ gap: 10 }}>
              <div className="row between wrap">
                <span className="chip">Kirana &amp; Retail · किराना रडार</span>
                <span className="chip ghost">Free Demo Ready</span>
              </div>
              <div>
                <h1>Festival Stock Radar</h1>
                <span className="hindi" style={{ fontSize: 16, marginTop: 4 }}>
                  त्योहार स्टॉक रडार — सही समय पर सही माल भरें
                </span>
              </div>
              <p style={{ maxWidth: "56ch", fontWeight: 500 }}>
                Photo your shelf. Know which items will sell faster for upcoming Indian festivals.
                Send a clean supplier purchase order in one tap.
              </p>
              <div className="row wrap" style={{ marginTop: "auto", paddingTop: 6 }}>
                <Link href="/login" className="btn cta">
                  Login / Sign up · लॉगिन
                </Link>
                <button type="button" className="btn pista" onClick={startDemoShop}>
                  Try Demo Shop · डेमो दुकान
                </button>
              </div>
            </div>

            <aside className="specimen-card snap-in" aria-label="Sample festival purchase order">
              <div className="row between wrap" style={{ gap: 6 }}>
                <span className="label">Sample Festival PO · उदाहरण</span>
                <span className="chip low small">Diwali · 2.2×</span>
              </div>
              <div className="stack" style={{ gap: 8 }}>
                <div className="box" style={{ padding: "10px 12px" }}>
                  <div className="row between">
                    <strong>Kaju Katli 250g</strong>
                    <span className="chip missing small">Missing</span>
                  </div>
                  <div className="row between small muted" style={{ marginTop: 4 }}>
                    <span>Order 8 pcs · Buy ₹300</span>
                    <strong className="mono" style={{ color: "var(--ink)" }}>
                      14.3% margin
                    </strong>
                  </div>
                </div>
                <div className="box" style={{ padding: "10px 12px" }}>
                  <div className="row between">
                    <strong>Sugar 1kg</strong>
                    <span className="chip flag small">Low margin · 3.8%</span>
                  </div>
                  <div className="row between small muted" style={{ marginTop: 4 }}>
                    <span>Order 5 pcs · Buy ₹50</span>
                    <strong className="mono" style={{ color: "var(--ink)" }}>
                      Footfall item
                    </strong>
                  </div>
                </div>
              </div>
              <div className="row between wrap" style={{ borderTop: "2px solid var(--ink)", paddingTop: 8 }}>
                <span className="small muted">Supplier PDF hides retail margin</span>
                <span className="chip have small">Buy-only PO ✓</span>
              </div>
            </aside>
          </section>

          <div className="kpi-strip">
            <div className="kpi-tile paper">
              <div className="small" style={{ fontWeight: 800 }}>Buy-Price-Only PDF</div>
              <div className="small muted">Retail sell price &amp; margin never shared</div>
            </div>
            <div className="kpi-tile haldi">
              <div className="small" style={{ fontWeight: 800 }}>City-Aware Festivals</div>
              <div className="small muted">28 Indian festivals mapped by city</div>
            </div>
            <div className="kpi-tile pista">
              <div className="small" style={{ fontWeight: 800 }}>Offline Demo Ready</div>
              <div className="small muted">Works even without network or keys</div>
            </div>
          </div>

          <section className="stack" style={{ gap: 10 }}>
            <div className="row between wrap">
              <h2>How it works · यह कैसे काम करता है</h2>
              <span className="small muted">3 quick steps</span>
            </div>
            <div className="card-grid">
              {FLOW_STEPS.map((item) => (
                <div key={item.num} className="box card-link snap-in">
                  <div className="row" style={{ gap: 10, marginBottom: 6 }}>
                    <span className="step-num">{item.num}</span>
                    <strong>{item.title}</strong>
                  </div>
                  <span className="hindi" style={{ marginBottom: 6 }}>
                    {item.hi}
                  </span>
                  <p className="small muted">{item.desc}</p>
                </div>
              ))}
            </div>
          </section>
        </div>
      </AppShell>
    );
  }

  const nearestFestival = festivals[0] || null;
  const otherFestivals = festivals.slice(1, 3);
  const draftCount = Array.isArray(draftPlan?.order) ? draftPlan.order.length : 0;
  const draftBuy = draftPlan?.summary?.total_buy ?? 0;

  return (
    <AppShell
      title={shop?.name ? `Namaste, ${shop.name}` : "Shop Dashboard"}
      hindi="त्योहार स्टॉक रडार · आपका डैशबोर्ड"
      subtitle="Scan shelves, plan for upcoming festivals, and send supplier orders."
    >
      <div className="desktop-split">
        <div className="desktop-main">
          <KpiStrip
            items={[
              {
                label: "Next Peak",
                hindi: "अगला त्योहार",
                value: nearestFestival ? `${nearestFestival.demand_multiplier}×` : "1.0×",
                sub: nearestFestival
                  ? `${nearestFestival.name} (${daysLabel(nearestFestival.days_away)})`
                  : "Weekly restock",
                tone: "haldi",
              },
              {
                label: "Active Draft",
                hindi: "चालू ऑर्डर",
                value: String(draftCount),
                sub: draftCount > 0 ? `${rupees(draftBuy)} buy total` : "No active draft",
                tone: draftCount > 0 ? "pista" : "paper",
              },
              {
                label: "Saved History",
                hindi: "सहेजा इतिहास",
                value: String(recentOrders.length + scanCount),
                sub: `${recentOrders.length} orders · ${scanCount} scans`,
                tone: "paper",
              },
            ]}
          />

          {shop?.name ? (
            <section className="box lift">
              <div className="row between wrap" style={{ alignItems: "flex-start" }}>
                <div className="stack" style={{ gap: 4, minWidth: 0 }}>
                  <div className="row wrap" style={{ gap: 6 }}>
                    <span className="chip have">{shop.type || "Kirana"}</span>
                    <span className="chip ghost small">
                      {currentSession.mode === "supabase" ? "Cloud saved" : "Demo shop"}
                    </span>
                  </div>
                  <h2 style={{ marginTop: 4 }}>{shop.name}</h2>
                  <p className="small muted">
                    {shop.city ? `City: ${shop.city}` : "City not set"}
                    {shop.supplier_name ? ` · Supplier: ${shop.supplier_name}` : ""}
                    {shop.supplier_phone ? ` (${shop.supplier_phone})` : ""}
                  </p>
                </div>
                <Link href="/shop" className="btn sm paper">
                  Edit shop · बदलें
                </Link>
              </div>
            </section>
          ) : (
            <section className="box haldi lift">
              <h2>Set up your shop · अपनी दुकान जोड़ें</h2>
              <p className="small" style={{ marginTop: 6 }}>
                Add your shop name, city, and supplier WhatsApp number so festival plans match your
                area.
              </p>
              <div style={{ marginTop: 12 }}>
                <Link href="/shop" className="btn sm">
                  Set up shop · दुकान जोड़ें →
                </Link>
              </div>
            </section>
          )}

          <div className="stack" style={{ gap: 8 }}>
            <div className="row between wrap">
              <h3>Quick actions · तुरंत काम</h3>
              <span className="small muted">Tap to open</span>
            </div>

            <div className="card-grid">
              <Link href="/scan" className="box haldi card-link" style={{ textDecoration: "none" }}>
                <div className="stack" style={{ gap: 6 }}>
                  <div className="row between">
                    <strong>Scan Shelf</strong>
                    <span aria-hidden="true">→</span>
                  </div>
                  <span className="hindi">अलमारी स्कैन</span>
                  <p className="small muted">
                    Take a photo or use the demo shelf to detect stock.
                  </p>
                </div>
              </Link>

              <Link
                href="/order?manual=1"
                className="box card-link"
                style={{ textDecoration: "none" }}
              >
                <div className="stack" style={{ gap: 6 }}>
                  <div className="row between">
                    <strong>Manual Order</strong>
                    <span aria-hidden="true">→</span>
                  </div>
                  <span className="hindi">नया ऑर्डर</span>
                  <p className="small muted">
                    Jump straight to the order ledger and add items from catalog.
                  </p>
                </div>
              </Link>

              {draftCount > 0 ? (
                <Link
                  href="/order"
                  className="box pista card-link"
                  style={{ textDecoration: "none" }}
                >
                  <div className="stack" style={{ gap: 6 }}>
                    <div className="row between">
                      <strong>Resume Draft</strong>
                      <span className="chip small">{draftCount} items</span>
                    </div>
                    <span className="hindi">अधूरा ऑर्डर</span>
                    <p className="small">
                      Continue your active order ({rupees(draftBuy)} buy total).
                    </p>
                  </div>
                </Link>
              ) : null}

              <button
                type="button"
                className="box card-link"
                onClick={openChatHelper}
                style={{
                  textAlign: "left",
                  cursor: "pointer",
                  fontFamily: "inherit",
                  color: "var(--ink)",
                }}
              >
                <div className="stack" style={{ gap: 6 }}>
                  <div className="row between">
                    <strong>Ask Radar Helper</strong>
                    <span className="chip low small">Chat</span>
                  </div>
                  <span className="hindi">पूछें · स्टॉक सलाह</span>
                  <p className="small muted">
                    Check festival demand, wholesale rates, or low-margin flags.
                  </p>
                </div>
              </button>

              <Link href="/history" className="box paper card-link" style={{ textDecoration: "none" }}>
                <div className="stack" style={{ gap: 6 }}>
                  <div className="row between">
                    <strong>History</strong>
                    <span className="chip ghost small">
                      {recentOrders.length + scanCount} saved
                    </span>
                  </div>
                  <span className="hindi">इतिहास</span>
                  <p className="small muted">
                    Re-open past orders, download PDFs, or reuse shelf scans.
                  </p>
                </div>
              </Link>
            </div>
          </div>
        </div>

        <aside className="desktop-aside">
          <section className="box haldi">
            <div className="row between wrap" style={{ marginBottom: 8 }}>
              <span className="label">Festival Radar · त्योहार रडार</span>
              {shop?.city ? <span className="chip small">{shop.city}</span> : null}
            </div>

            {festLoading ? (
              <SkeletonBlock variant="line" />
            ) : nearestFestival ? (
              <div className="stack" style={{ gap: 8 }}>
                <div className="row between" style={{ alignItems: "flex-start" }}>
                  <div>
                    <h2>{nearestFestival.name}</h2>
                    <span className="small">
                      {daysLabel(nearestFestival.days_away)} · {nearestFestival.region}
                    </span>
                  </div>
                  <div style={{ textAlign: "right" }}>
                    <div className="big-num">{nearestFestival.demand_multiplier}×</div>
                    <span className="small">demand</span>
                  </div>
                </div>

                {Array.isArray(nearestFestival.categories) &&
                nearestFestival.categories.length > 0 ? (
                  <div className="row wrap" style={{ gap: 6 }}>
                    {nearestFestival.categories.map((cat) => (
                      <span key={cat} className="chip small">
                        {cat}
                      </span>
                    ))}
                  </div>
                ) : null}

                {otherFestivals.length > 0 ? (
                  <div
                    className="stack"
                    style={{
                      gap: 4,
                      borderTop: "2px solid var(--ink)",
                      paddingTop: 8,
                      marginTop: 4,
                    }}
                  >
                    <span className="small" style={{ fontWeight: 700 }}>
                      Also coming up:
                    </span>
                    {otherFestivals.map((fest) => (
                      <div key={`${fest.name}-${fest.date}`} className="row between small">
                        <span>{fest.name}</span>
                        <span className="mono">
                          {daysLabel(fest.days_away)} ({fest.demand_multiplier}×)
                        </span>
                      </div>
                    ))}
                  </div>
                ) : null}

                <Link href={draftCount ? "/recommend" : "/scan"} className="btn sm paper block">
                  Plan for {nearestFestival.name} →
                </Link>
              </div>
            ) : (
              <div className="stack" style={{ gap: 8 }}>
                <strong>Weekly restock mode</strong>
                <p className="small muted">
                  No major festival spike detected right now. Keep core staples stocked.
                </p>
                {!shop?.city ? (
                  <Link href="/shop" className="btn sm paper">
                    Set city for regional festivals →
                  </Link>
                ) : null}
              </div>
            )}
          </section>

          <section className="box">
            <div className="row between wrap" style={{ marginBottom: 10 }}>
              <h3>Recent Orders · हाल के ऑर्डर</h3>
              <Link href="/history" className="small">
                View all history →
              </Link>
            </div>

            {ordersLoading && recentOrders.length === 0 ? (
              <SkeletonBlock variant="line" />
            ) : recentOrders.length > 0 ? (
              <div className="list">
                {recentOrders.map((order) => (
                  <Link
                    key={order.order_id}
                    href="/history"
                    className="box paper card-link"
                    style={{ padding: 10, textDecoration: "none" }}
                  >
                    <div className="row between wrap" style={{ gap: 6 }}>
                      <strong className="small">
                        {order.festival || "Weekly restock"}
                      </strong>
                      <span className={`chip small ${order.status}`}>
                        {ORDER_STATUS_LABEL[order.status] || order.status}
                      </span>
                    </div>
                    <div className="row between wrap" style={{ marginTop: 6 }}>
                      <span className="small muted">
                        {formatHistoryTime(order.created_at)} · {order.items?.length || 0} items
                      </span>
                      <strong className="mono small">{rupees(order.total_buy)}</strong>
                    </div>
                  </Link>
                ))}
              </div>
            ) : (
              <div className="stack" style={{ gap: 8 }}>
                <p className="small muted">
                  No orders yet. Scan your shelf or pick items to create your first purchase order.
                </p>
                <div className="row wrap" style={{ gap: 8 }}>
                  <Link href="/scan" className="btn sm paper">
                    Scan shelf →
                  </Link>
                  <Link href="/order?manual=1" className="btn sm paper">
                    Manual order →
                  </Link>
                </div>
              </div>
            )}
          </section>
        </aside>
      </div>
    </AppShell>
  );
}
