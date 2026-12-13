"use client";

import Link from "next/link";
import { useEffect, useMemo, useRef, useState } from "react";
import { useRouter } from "next/navigation";

import AppShell from "@/components/AppShell";
import CatalogPicker from "@/components/CatalogPicker";
import { SourceBadge } from "@/components/Chips";
import EmptyStateCard from "@/components/EmptyStateCard";
import ScanFrame from "@/components/ScanFrame";
import SkeletonBlock from "@/components/SkeletonBlock";
import { api } from "@/lib/api";
import { clampInt } from "@/lib/format";
import { buildOrderRow, recomputePlanSummary } from "@/lib/plan";
import { resizeForUpload, resizeSummary } from "@/lib/resize";
import {
  authToken,
  planStore,
  scanHistoryStore,
  scanStore,
  session,
  shopStore,
} from "@/lib/session";

export default function ScanPage() {
  const router = useRouter();
  const inputRef = useRef(null);

  const [shop, setShop] = useState(null);
  const [photo, setPhoto] = useState(null); // { url, meta }
  const [scan, setScan] = useState(null);
  const [lines, setLines] = useState([]);
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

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

    // Restore the last scan so a refresh (or a dead API) does not lose the demo.
    const cached = scanStore.get();
    if (cached?.items?.length) {
      setScan(cached);
      setLines(cached.items);
    }
  }, [router]);

  useEffect(() => {
    return () => {
      if (photo?.url) URL.revokeObjectURL(photo.url);
    };
  }, [photo]);

  function persistScan(nextLines, fallbackSource = "catalog", fallbackNote = null) {
    const nextScan = scan
      ? { ...scan, items: nextLines }
      : {
          source: fallbackSource,
          cached: false,
          items: nextLines,
          unmatched: [],
          note: fallbackNote,
        };
    setScan(nextScan);
    setLines(nextLines);
    scanStore.set(nextScan);
  }

  async function handleFile(event) {
    const file = event.target.files?.[0];
    event.target.value = "";
    if (!file) return;

    setError("");
    setNotice("");
    setScan(null);
    setLines([]);

    try {
      setBusy("resize");
      const result = await resizeForUpload(file);
      if (photo?.url) URL.revokeObjectURL(photo.url);
      setPhoto({ url: URL.createObjectURL(result.blob), meta: result, file: result.blob });
    } catch (caught) {
      setError(caught.message || "Could not read that photo.");
    } finally {
      setBusy("");
    }
  }

  function recordScanHistory(result) {
    if (!result?.items?.length) return;
    scanHistoryStore.add({
      scan_id: result.scan_id || `local-scan-${Date.now().toString(36)}`,
      source: result.source || "gemini",
      cached: Boolean(result.cached),
      image_url: result.image_url || null,
      items: result.items,
      unmatched: result.unmatched || [],
      note: result.note || null,
      created_at: new Date().toISOString(),
    });
  }

  async function runScan() {
    if (!photo?.file) {
      setError("Take or choose a photo first.");
      return;
    }

    setError("");
    setNotice("");
    setBusy("scan");

    try {
      const result = await api.scan(photo.file, authToken());
      setScan(result);
      setLines(result.items || []);
      scanStore.set(result);
      recordScanHistory(result);
      if (result.cached) setNotice(result.note || "Showing the saved demo shelf.");
    } catch (caught) {
      // The API is down or the scan failed. The demo must not stop here.
      const cached = scanStore.get();
      if (cached?.items?.length) {
        setScan(cached);
        setLines(cached.items);
        setNotice("Live scan is unavailable. Showing the last saved shelf.");
      } else {
        try {
          const demo = await api.demoScan();
          setScan(demo);
          setLines(demo.items || []);
          scanStore.set(demo);
          recordScanHistory(demo);
          setNotice("Live scan is unavailable. Showing the demo shelf.");
        } catch {
          setError(caught.message || "Scan failed. Try the demo shelf.");
        }
      }
    } finally {
      setBusy("");
    }
  }

  async function useDemoShelf() {
    setError("");
    setNotice("");
    setBusy("demo");
    try {
      const demo = await api.demoScan();
      setScan(demo);
      setLines(demo.items || []);
      scanStore.set(demo);
      recordScanHistory(demo);
      setNotice("Demo shelf loaded. Nothing was uploaded.");
    } catch (caught) {
      setError(caught.message || "Could not load the demo shelf.");
    } finally {
      setBusy("");
    }
  }

  function updateQty(catalogId, itemName, value) {
    const nextQty = clampInt(value, 0, 9999);
    const nextLines = lines.map((line) => {
      const isMatch = catalogId
        ? line.catalog_id === catalogId
        : line.item === itemName;
      return isMatch ? { ...line, qty: nextQty } : line;
    });
    persistScan(nextLines);
  }

  function removeLine(catalogId, itemName) {
    const nextLines = lines.filter((line) =>
      catalogId ? line.catalog_id !== catalogId : line.item !== itemName
    );
    persistScan(nextLines);
  }

  function handleAddCatalogItem(entry) {
    setError("");
    const existingIndex = lines.findIndex((line) =>
      entry.catalog_id && line.catalog_id
        ? line.catalog_id === entry.catalog_id
        : String(line.catalog_name || line.item).toLowerCase() === entry.item.toLowerCase()
    );

    let nextLines;
    if (existingIndex >= 0) {
      nextLines = lines.map((line, idx) =>
        idx === existingIndex
          ? {
              ...line,
              qty: clampInt((line.qty || 0) + 1, 1, 9999),
              matched: true,
              mrp: line.mrp ?? entry.mrp,
              est_buy: line.est_buy ?? entry.buy,
            }
          : line
      );
    } else {
      nextLines = [
        ...lines,
        {
          item: entry.item,
          brand: null,
          qty: 1,
          confidence: 1,
          catalog_id: entry.catalog_id,
          catalog_name: entry.item,
          category: entry.category,
          match_score: 100,
          matched: true,
          mrp: entry.mrp,
          est_buy: entry.buy,
        },
      ];
    }

    persistScan(nextLines, "catalog", "Added items from catalog.");
  }

  async function getPlan() {
    const matchedLines = lines.filter((line) => line.matched);
    if (!matchedLines.length) {
      setError("Scan your shelf or add items first.");
      return;
    }

    setError("");
    setBusy("plan");

    try {
      const plan = await api.recommend(
        {
          shop,
          scan: matchedLines.map((line) => ({
            item: line.item,
            qty: line.qty,
            catalog_id: line.catalog_id,
            catalog_name: line.catalog_name,
            category: line.category,
            confidence: line.confidence,
          })),
          festival: null,
        },
        authToken()
      );
      planStore.set(plan);
      router.push("/recommend");
    } catch (caught) {
      setError(caught.message || "Could not build a plan.");
      setBusy("");
    }
  }

  function skipToOrder() {
    const matchedLines = lines.filter((line) => line.matched);
    if (!matchedLines.length) {
      setError("Add at least one item first.");
      return;
    }

    const orderRows = matchedLines.map((line) =>
      buildOrderRow(
        {
          item: line.catalog_name || line.item,
          catalog_id: line.catalog_id,
          category: line.category || "Kirana",
          qty: line.qty > 0 ? line.qty : 1,
          buy: line.est_buy ?? 0,
          sell: line.mrp ?? line.est_buy ?? 0,
          status: line.qty === 0 ? "Missing" : "Low",
          reason: "Added from shelf",
          have: line.qty,
          target: Math.max(1, line.qty),
          estimate: true,
        },
        1
      )
    );

    const manualPlan = {
      source: scan?.source || "catalog",
      festival: null,
      order: orderRows,
      skip: [],
      summary: recomputePlanSummary(orderRows),
      notes: ["Opened directly in order table."],
    };
    planStore.set(manualPlan);
    router.push("/order");
  }

  const matched = lines.filter((line) => line.matched);
  const unmatched = scan?.unmatched || [];

  const addedIds = useMemo(() => {
    const set = new Set();
    for (const line of matched) {
      if (line.catalog_id) set.add(line.catalog_id);
      if (line.catalog_name) set.add(line.catalog_name.toLowerCase());
      if (line.item) set.add(line.item.toLowerCase());
    }
    return set;
  }, [matched]);

  return (
    <AppShell
      step="scan"
      title="Photo your shelf"
      hindi="अलमारी की फोटो लें"
      subtitle="Stand back so we can see the whole rack. Or add items manually below."
      hasDock={matched.length > 0}
    >
      <div className="desktop-split">
        <div className="desktop-main">
          {shop ? (
            <div className="row between wrap">
              <span className="small muted">
                {shop.name}
                {shop.city ? ` · ${shop.city}` : ""}
              </span>
              <Link href="/shop" className="small">
                ← Edit shop · दुकान बदलें
              </Link>
            </div>
          ) : null}

          <input
            ref={inputRef}
            type="file"
            accept="image/*"
            onChange={handleFile}
            style={{ display: "none" }}
          />

          <div className="box stack">
            <ScanFrame
              imageUrl={photo?.url}
              scanning={busy === "scan" || busy === "resize"}
              emptyTitle="No photo yet · अभी फोटो नहीं है"
              emptyHint="Take a photo, choose from gallery, or try the demo shelf."
            />

            {photo ? (
              <div className="row between wrap">
                <span className="small muted">{resizeSummary(photo.meta)}</span>
                <span className="small muted">Resized on phone</span>
              </div>
            ) : null}

            <div className="row wrap">
              <button
                type="button"
                className="btn sm"
                onClick={() => inputRef.current?.click()}
                disabled={busy === "resize"}
              >
                {busy === "resize"
                  ? "Preparing…"
                  : photo
                    ? "Retake · दूसरी फोटो"
                    : "Take / Pick photo · फोटो चुनें"}
              </button>
              {photo ? (
                <button
                  type="button"
                  className="btn sm pista"
                  onClick={runScan}
                  disabled={Boolean(busy)}
                >
                  {busy === "scan" ? "Reading shelf…" : "Scan this shelf · स्कैन करें"}
                </button>
              ) : null}
            </div>
          </div>

          <button
            type="button"
            className="btn block paper"
            onClick={useDemoShelf}
            disabled={Boolean(busy)}
          >
            {busy === "demo" ? "Loading…" : "Try a demo shelf instead · डेमो अलमारी देखें"}
          </button>

          <CatalogPicker
            onAdd={handleAddCatalogItem}
            addedIds={addedIds}
            buttonLabel="+ Add item · सामान जोड़ें"
          />

          {error ? <div className="banner mirchi">{error}</div> : null}
          {notice ? <div className="banner">{notice}</div> : null}
        </div>

        <div className="desktop-aside">
          {busy === "scan" || busy === "demo" ? (
            <div className="stack">
              <div className="row between wrap">
                <h2>Reading your shelf…</h2>
                <span className="chip haldi small">Scanning</span>
              </div>
              <SkeletonBlock variant="cards" count={2} />
            </div>
          ) : matched.length || scan ? (
            <>
              <div className="row between wrap">
                <div className="row wrap" style={{ gap: 8 }}>
                  <h2>On your shelf</h2>
                  {matched.length ? (
                    <span className="chip small">
                      {matched.length} items ·{" "}
                      {matched.reduce((sum, l) => sum + clampInt(l.qty, 0, 9999), 0)} units
                    </span>
                  ) : null}
                </div>
                {scan?.source ? <SourceBadge source={scan.source} label="read by" /> : null}
              </div>

              {scan?.note && !notice ? (
                <p className="small muted">{scan.note}</p>
              ) : null}

              <div className="list">
                {matched.map((line) => (
                  <div key={line.catalog_id || line.item} className="box snap-in">
                    <div className="row between" style={{ alignItems: "flex-start" }}>
                      <div className="stack" style={{ gap: 2, flex: 1 }}>
                        <strong>{line.catalog_name || line.item}</strong>
                        <span className="small muted">
                          {line.category} · saw &ldquo;{line.item}&rdquo;
                          {line.brand ? ` · ${line.brand}` : ""}
                        </span>
                      </div>
                      <div className="row" style={{ gap: 6, alignItems: "flex-end" }}>
                        <div className="field" style={{ width: 74 }}>
                          <label
                            className="label small"
                            htmlFor={`qty-${line.catalog_id || line.item}`}
                          >
                            Qty
                          </label>
                          <input
                            id={`qty-${line.catalog_id || line.item}`}
                            className="cell wide"
                            type="number"
                            inputMode="numeric"
                            min={0}
                            value={line.qty}
                            onChange={(event) =>
                              updateQty(line.catalog_id, line.item, event.target.value)
                            }
                          />
                        </div>
                        <button
                          type="button"
                          className="btn sm paper"
                          onClick={() => removeLine(line.catalog_id, line.item)}
                          aria-label={`Remove ${line.catalog_name || line.item}`}
                          title="Remove item"
                        >
                          ×
                        </button>
                      </div>
                    </div>
                    <div className="row wrap" style={{ marginTop: 8, gap: 8 }}>
                      {line.match_score != null && Number.isFinite(Number(line.match_score)) ? (
                        <span className="chip ghost small">
                          Catalog match · {Math.round(Number(line.match_score))}%
                        </span>
                      ) : null}
                      {line.confidence != null && Number.isFinite(Number(line.confidence)) ? (
                        <span className="chip ghost small">
                          Verified · {Math.round(Number(line.confidence) * 100)}%
                        </span>
                      ) : null}
                    </div>
                  </div>
                ))}
              </div>

              {matched.length ? (
                <button
                  type="button"
                  className="btn block paper sm"
                  onClick={skipToOrder}
                  disabled={Boolean(busy)}
                >
                  Skip to order table → · सीधे ऑर्डर खोलें
                </button>
              ) : null}

              {unmatched.length ? (
                <div className="box paper">
                  <strong>Not in your list</strong>
                  <p className="small muted" style={{ marginTop: 4 }}>
                    We did not price these, because a wrong price is worse than no price. Use + Add item above to add them manually.
                  </p>
                  <div className="row wrap" style={{ marginTop: 8 }}>
                    {unmatched.map((line, index) => (
                      <span key={`${line.item}-${index}`} className="chip ghost small">
                        {line.item}
                      </span>
                    ))}
                  </div>
                </div>
              ) : null}

              {!matched.length ? (
                <div className="banner">
                  No items matched yet. Try a closer photo, use the demo shelf, or add items manually above.
                </div>
              ) : null}
            </>
          ) : (
            <EmptyStateCard
              badge="Shelf Scanner"
              title="Shelf items appear here"
              hindi="यहाँ अलमारी का सामान दिखेगा"
              body="Take a shelf photo, load the demo shelf, or add items from the catalog on the left."
              steps={[
                "Snap a bright photo of one shelf rack",
                "Check or edit detected item counts",
                "See festival restock recommendations",
              ]}
              primary={{
                label: busy === "demo" ? "Loading…" : "Try demo shelf · डेमो अलमारी",
                onClick: useDemoShelf,
                disabled: Boolean(busy),
              }}
              secondary={{ label: "Manual order → · नया ऑर्डर", href: "/order?manual=1" }}
            />
          )}
        </div>
      </div>

      {matched.length ? (
        <div className="dock">
          <div className="inner">
            <button
              type="button"
              className="btn block cta"
              onClick={getPlan}
              disabled={Boolean(busy)}
            >
              {busy === "plan"
                ? "Planning…"
                : `What should I order? (${matched.length}) · प्लान देखें`}
            </button>
          </div>
        </div>
      ) : null}
    </AppShell>
  );
}
