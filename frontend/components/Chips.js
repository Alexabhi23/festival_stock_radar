/**
 * The small labels that carry most of the meaning in this app.
 *
 * Chip colours are fixed by the brief:
 *   Have = pista, Low = haldi, Missing = mirchi, Overstock = ink
 */

const STATUS_CLASS = {
  have: "have",
  low: "low",
  missing: "missing",
  overstock: "overstock",
};

const STATUS_LABEL = {
  have: "have · ठीक",
  low: "low · कम",
  missing: "missing · नहीं है",
  overstock: "overstock · ज़्यादा",
};

export function StatusChip({ status }) {
  const key = String(status || "").toLowerCase();
  return (
    <span className={`chip ${STATUS_CLASS[key] || ""}`}>
      {STATUS_LABEL[key] || status || "—"}
    </span>
  );
}

/**
 * Constraint 6: a margin under 5% gets its own flag. It is outlined rather than
 * filled so it can sit next to a status chip without fighting it.
 */
export function LowMarginFlag({ show }) {
  if (!show) return null;
  return (
    <span className="chip flag" title="You make less than 5% on this item">
      low margin · कम मार्जिन
    </span>
  );
}

const SOURCE_LABEL = {
  adaption: "Adaption model",
  gemini: "Gemini",
  rules: "Rules",
  demo_cache: "Demo shelf",
  catalog: "Catalog",
};

const SOURCE_TITLE = {
  adaption: "The trained Adaption model chose these quantities.",
  gemini: "Adaption was unavailable, so Gemini chose these quantities.",
  rules: "Both models were unavailable, so the built-in festival formula ran.",
  demo_cache: "A saved shelf photo, used because the live scan could not run.",
  catalog: "Read straight from your price catalog.",
};

/** Constraint 3: the response carries `source`, and the UI always shows it. */
export function SourceBadge({ source, label = "plan by" }) {
  if (!source) return null;
  return (
    <span className="chip src" title={SOURCE_TITLE[source] || ""}>
      {label}: {SOURCE_LABEL[source] || source}
    </span>
  );
}
