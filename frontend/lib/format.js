/**
 * Formatting helpers.
 *
 * `estimate()` is the "~" from constraint 5. Every price we show came from the
 * catalog CSV, so every price is a guess until the shopkeeper edits it.
 */

const INR = new Intl.NumberFormat("en-IN", {
  maximumFractionDigits: 2,
  minimumFractionDigits: 0,
});

export function rupees(value) {
  const number = Number(value);
  if (!Number.isFinite(number)) return "₹0";
  return `₹${INR.format(number)}`;
}

/** A price straight from the catalog — an estimate, so it wears a tilde. */
export function estimateRupees(value, isEstimate = true) {
  return isEstimate ? `~${rupees(value)}` : rupees(value);
}

export function percent(value) {
  const number = Number(value);
  if (!Number.isFinite(number)) return "0.0%";
  return `${number.toFixed(1)}%`;
}

export function daysLabel(days) {
  if (days === 0) return "today";
  if (days === 1) return "tomorrow";
  return `in ${days} days`;
}

export function toNumber(value, fallback = 0) {
  const number = Number(String(value).replace(/[^0-9.-]/g, ""));
  return Number.isFinite(number) ? number : fallback;
}

export function clampInt(value, min = 0, max = 9999) {
  const number = Math.round(toNumber(value, min));
  return Math.min(max, Math.max(min, number));
}
