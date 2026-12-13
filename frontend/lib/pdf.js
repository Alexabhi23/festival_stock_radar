/**
 * The supplier PDF.
 *
 * Constraint 11 is the whole point of this file: a supplier sees the BUY price
 * and the amount payable. Never the sell price, never the margin. If the
 * supplier knew the shop's retail price, the shop would lose its only
 * negotiating position.
 *
 * jsPDF ships the standard 14 fonts, which are WinAnsi-encoded — no Devanagari,
 * no rupee sign. Every string goes through `ascii()` so a shop name with a ₹ or
 * a Hindi word cannot turn the PDF into boxes.
 */

import { rupees } from "./format";

const PAGE = { width: 210, height: 297 };
const MARGIN = 14;
const ROW_HEIGHT = 7.5;
const BOTTOM_LIMIT = 268;

const INK = [27, 27, 27];
const PAPER = [255, 241, 214];
const HALDI = [255, 201, 51];

/** Anything jsPDF's built-in fonts cannot draw. */
function ascii(value) {
  return String(value ?? "")
    .replace(/₹/g, "Rs.")
    .replace(/[—–]/g, "-")
    .replace(/[’‘]/g, "'")
    .replace(/[“”]/g, '"')
    .replace(/[×]/g, "x")
    .replace(/[•]/g, "-")
    // eslint-disable-next-line no-control-regex
    .replace(/[^\x09\x0A\x0D\x20-\x7E\xA0-\xFF]/g, "")
    .replace(/\s+/g, " ")
    // Removing Devanagari can leave a dangling separator: "आटा / Atta" -> "/ Atta".
    .replace(/^[\s/\-–—,.:;]+/, "")
    .replace(/[\s/\-–—,.:;]+$/, "")
    .trim();
}

function money(value) {
  return rupees(value).replace("₹", "Rs.");
}

function today() {
  return new Date().toLocaleDateString("en-IN", {
    day: "2-digit",
    month: "short",
    year: "numeric",
  });
}

function safeName(value) {
  return ascii(value).toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "") || "order";
}

/**
 * @param {object} options
 * @param {object} options.shop     { name, city, supplier_name, supplier_phone }
 * @param {Array}  options.items    [{ item, qty, buy }]
 * @param {string} options.festival festival name, optional
 * @param {string} options.orderId  order reference, optional
 * @returns {Promise<{blob: Blob, filename: string}>}
 */
export async function buildOrderPdf({ shop, items, festival, orderId }) {
  const { jsPDF } = await import("jspdf");
  const doc = new jsPDF({ unit: "mm", format: "a4", compress: true });

  const usable = PAGE.width - MARGIN * 2;
  const orderItems = (items || []).filter((row) => Number(row.qty) > 0);

  // ---- Header band ------------------------------------------------------
  doc.setFillColor(...INK);
  doc.rect(0, 0, PAGE.width, 26, "F");

  doc.setTextColor(...PAPER);
  doc.setFont("helvetica", "bold");
  doc.setFontSize(16);
  doc.text("PURCHASE ORDER", MARGIN, 12);

  doc.setFont("helvetica", "normal");
  doc.setFontSize(9);
  doc.text(ascii(shop?.name || "Shop") || "Shop", MARGIN, 19);
  doc.text(today(), PAGE.width - MARGIN, 12, { align: "right" });
  doc.text(`Ref: ${ascii(orderId || "draft") || "draft"}`, PAGE.width - MARGIN, 19, {
    align: "right",
  });

  // ---- Parties ----------------------------------------------------------
  let y = 36;

  doc.setTextColor(...INK);
  doc.setFont("helvetica", "bold");
  doc.setFontSize(10);
  doc.text("BUYER", MARGIN, y);
  doc.text("SUPPLIER", MARGIN + usable / 2, y);

  doc.setFont("helvetica", "normal");
  doc.setFontSize(9);
  y += 5;
  doc.text(ascii(shop?.name || "-") || "-", MARGIN, y);
  doc.text(ascii(shop?.supplier_name || "Not set") || "Not set", MARGIN + usable / 2, y);

  y += 4.5;
  doc.text(ascii(shop?.city || ""), MARGIN, y);
  doc.text(
    shop?.supplier_phone ? `Phone: ${ascii(shop.supplier_phone) || "-"}` : "Phone: -",
    MARGIN + usable / 2,
    y
  );

  const festivalLabel = festival ? ascii(festival) : "";
  if (festivalLabel) {
    y += 4.5;
    doc.setFont("helvetica", "bold");
    doc.text(`For: ${festivalLabel}`, MARGIN, y);
    doc.setFont("helvetica", "normal");
  }

  // ---- Table ------------------------------------------------------------
  y += 9;

  const columns = {
    index: MARGIN + 2,
    product: MARGIN + 12,
    qty: MARGIN + usable - 62,
    buy: MARGIN + usable - 34,
    amount: MARGIN + usable - 2,
  };

  function drawTableHead() {
    doc.setFillColor(...HALDI);
    doc.rect(MARGIN, y - 5, usable, 8, "F");
    doc.setDrawColor(...INK);
    doc.setLineWidth(0.4);
    doc.rect(MARGIN, y - 5, usable, 8, "S");

    doc.setFont("helvetica", "bold");
    doc.setFontSize(8);
    doc.setTextColor(...INK);
    doc.text("#", columns.index, y);
    doc.text("PRODUCT", columns.product, y);
    doc.text("QTY", columns.qty, y, { align: "right" });
    doc.text("BUY RATE", columns.buy, y, { align: "right" });
    doc.text("AMOUNT", columns.amount, y, { align: "right" });
    y += 8;
  }

  drawTableHead();

  doc.setFont("helvetica", "normal");
  doc.setFontSize(9);

  let total = 0;

  orderItems.forEach((row, index) => {
    if (y > BOTTOM_LIMIT) {
      doc.addPage();
      y = MARGIN + 8;
      drawTableHead();
      doc.setFont("helvetica", "normal");
      doc.setFontSize(9);
    }

    const qty = Number(row.qty) || 0;
    // Buy price only. The sell price is deliberately not passed in.
    const rate = Number(row.buy) || 0;
    const amount = Math.round(qty * rate * 100) / 100;
    total += amount;

    // Zebra rows make a long list readable at arm's length.
    if (index % 2 === 1) {
      doc.setFillColor(252, 246, 232);
      doc.rect(MARGIN, y - 5, usable, ROW_HEIGHT, "F");
    }

    doc.setTextColor(...INK);
    doc.text(String(index + 1), columns.index, y);

    const name = ascii(row.item) || "Kirana item";
    const clipped = name.length > 46 ? `${name.slice(0, 45)}...` : name;
    doc.text(clipped, columns.product, y);
    doc.text(String(qty), columns.qty, y, { align: "right" });
    doc.text(money(rate), columns.buy, y, { align: "right" });
    doc.text(money(amount), columns.amount, y, { align: "right" });

    y += ROW_HEIGHT;
  });

  // ---- Totals -----------------------------------------------------------
  if (y > BOTTOM_LIMIT - 24) {
    doc.addPage();
    y = MARGIN + 8;
  }

  y += 4;
  doc.setDrawColor(...INK);
  doc.setLineWidth(0.6);
  doc.line(MARGIN, y, MARGIN + usable, y);

  y += 8;
  doc.setFont("helvetica", "bold");
  doc.setFontSize(12);
  doc.text("TOTAL PAYABLE", columns.qty, y, { align: "right" });
  doc.setFontSize(14);
  doc.text(money(Math.round(total * 100) / 100), columns.amount, y, { align: "right" });

  y += 6;
  doc.setFont("helvetica", "normal");
  doc.setFontSize(8);
  doc.setTextColor(90, 90, 90);
  doc.text(
    `${orderItems.length} items. Prices are estimates and can change. Please confirm before dispatch.`,
    MARGIN,
    y
  );

  // ---- Footer -----------------------------------------------------------
  const pages = doc.getNumberOfPages();
  for (let page = 1; page <= pages; page += 1) {
    doc.setPage(page);
    doc.setFont("helvetica", "normal");
    doc.setFontSize(7);
    doc.setTextColor(120, 120, 120);
    doc.text(
      `Made with Festival Stock Radar - page ${page} of ${pages}`,
      PAGE.width / 2,
      PAGE.height - 8,
      { align: "center" }
    );
  }

  const filename = `${safeName(shop?.name)}-order-${new Date()
    .toISOString()
    .slice(0, 10)}.pdf`;

  return { blob: doc.output("blob"), filename };
}

/**
 * The wa.me fallback message.
 *
 * This is plain text, so it has to carry the whole order — the supplier cannot
 * open an attachment from a wa.me link. Buy price only, same rule as the PDF.
 */
export function buildOrderText({ shop, items, festival }) {
  const orderItems = (items || []).filter((row) => Number(row.qty) > 0);
  const lines = [];

  lines.push(`*Purchase order - ${shop?.name || "Shop"}*`);
  if (shop?.city) lines.push(shop.city);
  if (festival) lines.push(`For: ${festival}`);
  lines.push("");

  // The total is summed from the lines printed below it, never passed in.
  // A message whose total disagrees with its own item list is how a supplier
  // ends up disputing an order on the phone.
  let total = 0;
  orderItems.forEach((row, index) => {
    const qty = Number(row.qty) || 0;
    const rate = Number(row.buy) || 0;
    const amount = Math.round(qty * rate * 100) / 100;
    total += amount;
    lines.push(`${index + 1}. ${row.item} - ${qty} x ${rupees(rate)} = ${rupees(amount)}`);
  });

  lines.push("");
  lines.push(`*Total: ${rupees(Math.round(total * 100) / 100)}*`);
  lines.push("");
  lines.push("Please confirm availability. Thank you.");

  return lines.join("\n");
}

export { ascii as pdfAscii };
