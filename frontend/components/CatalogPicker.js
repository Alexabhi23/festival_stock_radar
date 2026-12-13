"use client";

import { useEffect, useState } from "react";

import { LowMarginFlag } from "@/components/Chips";
import { api } from "@/lib/api";
import { estimateRupees, percent } from "@/lib/format";
import { normalizeCatalogEntry } from "@/lib/plan";

/**
 * Reusable catalog search picker for /scan and /order.
 * Lets shopkeepers search the store catalog and add items manually.
 */
export default function CatalogPicker({
  onAdd,
  addedIds = new Set(),
  buttonLabel = "+ Add item · सामान जोड़ें",
  placeholder = "Search atta, ghee, sugar… · सामान खोजें",
}) {
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState("");
  const [items, setItems] = useState([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [justAddedKey, setJustAddedKey] = useState("");

  useEffect(() => {
    if (!open) return undefined;

    let alive = true;
    const timer = setTimeout(() => {
      setLoading(true);
      setError("");
      api
        .catalog(query.trim(), 25)
        .then((res) => {
          if (!alive) return;
          const list = Array.isArray(res) ? res : res?.items || [];
          setItems(list.map(normalizeCatalogEntry).filter((entry) => entry.item));
        })
        .catch((caught) => {
          if (!alive) return;
          setError(caught?.message || "Could not load catalog.");
          setItems([]);
        })
        .finally(() => {
          if (alive) setLoading(false);
        });
    }, query ? 220 : 0);

    return () => {
      alive = false;
      clearTimeout(timer);
    };
  }, [open, query]);

  function handleSelect(entry) {
    onAdd(entry);
    const key = entry.catalog_id || entry.item;
    setJustAddedKey(key);
    setTimeout(() => {
      setJustAddedKey((prev) => (prev === key ? "" : prev));
    }, 1400);
  }

  return (
    <div className="box paper">
      <div className="row between wrap">
        <strong className="small">Need an item not on the list?</strong>
        <button
          type="button"
          className={open ? "btn sm paper" : "btn sm"}
          onClick={() => setOpen((value) => !value)}
          aria-expanded={open}
        >
          {open ? "Close × · बंद करें" : buttonLabel}
        </button>
      </div>

      {open ? (
        <div className="stack" style={{ marginTop: 12 }}>
          <input
            type="search"
            className="input"
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            placeholder={placeholder}
            aria-label="Search catalog items"
          />

          {error ? <p className="err">{error}</p> : null}

          {loading ? (
            <p className="small muted">Searching catalog…</p>
          ) : items.length ? (
            <div className="catalog-results">
              {items.map((entry) => {
                const key = entry.catalog_id || entry.item;
                const alreadyInList =
                  addedIds.has(entry.catalog_id) || addedIds.has(entry.item.toLowerCase());
                const isJustAdded = justAddedKey === key;

                return (
                  <div key={key} className="catalog-row">
                    <div className="stack" style={{ gap: 2, flex: 1, minWidth: 0 }}>
                      <strong className="small">{entry.item}</strong>
                      <div className="row wrap" style={{ gap: 6 }}>
                        <span className="small muted">{entry.category}</span>
                        <span className="small mono">
                          {estimateRupees(entry.buy)} buy · {estimateRupees(entry.sell)} sell
                        </span>
                        <span className="small muted">{percent(entry.margin_pct)}</span>
                        <LowMarginFlag show={entry.low_margin} />
                      </div>
                    </div>
                    <button
                      type="button"
                      className={isJustAdded ? "btn sm pista" : "btn sm paper"}
                      onClick={() => handleSelect(entry)}
                    >
                      {isJustAdded ? "Added ✓" : alreadyInList ? "+1 · और" : "+ Add · जोड़ें"}
                    </button>
                  </div>
                );
              })}
            </div>
          ) : (
            <p className="small muted">
              No catalog match for &ldquo;{query}&rdquo;. Try a simpler word like atta, ghee, or tea.
            </p>
          )}
        </div>
      ) : null}
    </div>
  );
}
