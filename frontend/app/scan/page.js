"use client";

import { useEffect, useRef, useState } from "react";
import { useRouter } from "next/navigation";

import AppShell from "@/components/AppShell";
import { SourceBadge } from "@/components/Chips";
import { api } from "@/lib/api";
import { clampInt, percent } from "@/lib/format";
import { resizeForUpload, resizeSummary } from "@/lib/resize";
import { authToken, planStore, scanStore, session, shopStore } from "@/lib/session";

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

  async function handleFile(event) {
    const file = event.target.files?.[0];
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

  async function runScan() {
    if (!photo?.file) {
      setError("Take a photo first.");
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
      setNotice("Demo shelf loaded. Nothing was uploaded.");
    } catch (caught) {
      setError(caught.message || "Could not load the demo shelf.");
    } finally {
      setBusy("");
    }
  }

  function updateQty(catalogId, value) {
    setLines((current) =>
      current.map((line) =>
        line.catalog_id === catalogId ? { ...line, qty: clampInt(value, 0, 9999) } : line
      )
    );
  }

  async function getPlan() {
    if (!lines.length) {
      setError("Scan your shelf first.");
      return;
    }

    setError("");
    setBusy("plan");

    try {
      const plan = await api.recommend(
        {
          shop,
          scan: lines.map((line) => ({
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

  const matched = lines.filter((line) => line.matched);
  const unmatched = scan?.unmatched || [];

  return (
    <AppShell
      step="scan"
      title="Photo your shelf"
      hindi="अलमारी की फोटो लें"
      subtitle="Stand back so we can see the whole rack. One photo is enough."
    >
      <div className="stack">
        <input
          ref={inputRef}
          type="file"
          accept="image/*"
          capture="environment"
          onChange={handleFile}
          style={{ display: "none" }}
        />

        <div className="box">
          {photo ? (
            <div className="row" style={{ alignItems: "flex-start" }}>
              {/* eslint-disable-next-line @next/next/no-img-element */}
              <img src={photo.url} alt="Shelf preview" className="thumb" />
              <div className="stack" style={{ gap: 4, flex: 1 }}>
                <strong>Photo ready</strong>
                <span className="small muted">{resizeSummary(photo.meta)}</span>
                <span className="small muted">Resized on your phone. Nothing big is uploaded.</span>
              </div>
            </div>
          ) : (
            <div className="stack" style={{ gap: 8 }}>
              <strong>No photo yet</strong>
              <span className="small muted">Take a photo of your shelf, or try the demo shelf.</span>
            </div>
          )}

          <div className="row" style={{ marginTop: 12 }}>
            <button
              type="button"
              className="btn sm"
              onClick={() => inputRef.current?.click()}
              disabled={busy === "resize"}
            >
              {photo ? "Retake" : "Take photo"}
            </button>
            {photo ? (
              <button
                type="button"
                className="btn sm pista"
                onClick={runScan}
                disabled={Boolean(busy)}
              >
                {busy === "scan" ? "Reading shelf…" : "Scan this shelf"}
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
          {busy === "demo" ? "Loading…" : "Try a demo shelf instead"}
        </button>

        {error ? <div className="banner mirchi">{error}</div> : null}
        {notice ? <div className="banner">{notice}</div> : null}

        {scan ? (
          <>
            <div className="row between">
              <h2>On your shelf</h2>
              <SourceBadge source={scan.source} label="read by" />
            </div>

            {scan.note && !notice ? (
              <p className="small muted">{scan.note}</p>
            ) : null}

            <div className="list">
              {matched.map((line) => (
                <div key={line.catalog_id} className="box">
                  <div className="row between">
                    <div className="stack" style={{ gap: 2, flex: 1 }}>
                      <strong>{line.catalog_name}</strong>
                      <span className="small muted">
                        {line.category} · saw “{line.item}”
                        {line.brand ? ` · ${line.brand}` : ""}
                      </span>
                    </div>
                    <div className="field" style={{ width: 78 }}>
                      <label className="label small" htmlFor={`qty-${line.catalog_id}`}>
                        Qty
                      </label>
                      <input
                        id={`qty-${line.catalog_id}`}
                        className="cell wide"
                        type="number"
                        inputMode="numeric"
                        min={0}
                        value={line.qty}
                        onChange={(event) => updateQty(line.catalog_id, event.target.value)}
                      />
                    </div>
                  </div>
                  <div className="row" style={{ marginTop: 8, gap: 8 }}>
                    <span className="chip ghost small">match {Math.round(line.match_score)}%</span>
                    <span className="chip ghost small">sure {percent(line.confidence * 100)}</span>
                  </div>
                </div>
              ))}
            </div>

            {unmatched.length ? (
              <div className="box paper">
                <strong>Not in your list</strong>
                <p className="small muted" style={{ marginTop: 4 }}>
                  We did not price these, because a wrong price is worse than no price.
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
                We could not match anything. Try a closer photo, or use the demo shelf.
              </div>
            ) : null}
          </>
        ) : null}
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
              {busy === "plan" ? "Planning…" : `What should I order? (${matched.length})`}
            </button>
          </div>
        </div>
      ) : null}
    </AppShell>
  );
}
