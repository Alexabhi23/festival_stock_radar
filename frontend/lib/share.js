/**
 * Sharing the order with the supplier.
 *
 * Primary path: the Web Share API with the PDF as a real file attachment, so
 * the supplier gets the document itself in WhatsApp.
 *
 * Fallback: download the PDF and hand the shopkeeper a wa.me link with the
 * whole order as text. This is the honest limit — sending a PDF *into* WhatsApp
 * from a web page without the WhatsApp Business API (which is excluded) is not
 * possible, so the text carries the order instead.
 */

import { normalizeIndianPhone } from "./format";

export function downloadBlob(blob, filename) {
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  document.body.appendChild(link);
  link.click();
  document.body.removeChild(link);
  // Give the browser a moment to start the download before revoking.
  setTimeout(() => URL.revokeObjectURL(url), 4000);
}

export function whatsappUrl(phone, text) {
  const normalized = normalizeIndianPhone(phone);
  const target = normalized ? normalized.replace(/\D/g, "") : "";
  const encoded = encodeURIComponent(text || "");
  return target ? `https://wa.me/${target}?text=${encoded}` : `https://wa.me/?text=${encoded}`;
}

function canShareFiles(file) {
  if (typeof navigator === "undefined") return false;
  if (typeof navigator.share !== "function") return false;
  if (typeof navigator.canShare !== "function") return false;
  try {
    return navigator.canShare({ files: [file] });
  } catch {
    return false;
  }
}

/**
 * @returns {Promise<{method: "share"|"download"|"cancelled", whatsappUrl?: string}>}
 */
export async function shareOrderPdf({ blob, filename, text, phone }) {
  const file = new File([blob], filename, { type: "application/pdf" });

  if (canShareFiles(file)) {
    try {
      await navigator.share({
        files: [file],
        text,
        title: filename,
      });
      return { method: "share" };
    } catch (error) {
      if (error?.name === "AbortError") {
        return { method: "cancelled" };
      }
      // Not supported after all (some desktop browsers report canShare then
      // throw). Fall through to the download path.
    }
  }

  downloadBlob(blob, filename);

  let copied = false;
  try {
    if (navigator.clipboard?.writeText) {
      await navigator.clipboard.writeText(text);
      copied = true;
    }
  } catch {
    // Clipboard needs permission. The text is still on screen and in the link.
  }

  return { method: "download", whatsappUrl: whatsappUrl(phone, text), copied };
}
