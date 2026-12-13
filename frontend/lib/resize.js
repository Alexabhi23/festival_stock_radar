/**
 * Client-side image resize (constraint 7).
 *
 * A modern phone photo is 3-8 MB. Uploading that over patchy shop wifi while a
 * shopkeeper waits is the difference between a demo and a dead demo. So the
 * photo is downscaled to 1280px on the long edge, in the browser, before it
 * ever leaves the phone.
 *
 * Also fixes EXIF rotation, which matters because shelf photos are often taken
 * sideways and the model reads sideways text badly.
 */

export const MAX_EDGE = 1280;
export const JPEG_QUALITY = 0.85;

async function decode(file) {
  if (typeof createImageBitmap === "function") {
    try {
      // from-image applies the EXIF orientation for us.
      return await createImageBitmap(file, { imageOrientation: "from-image" });
    } catch {
      // Fall through to the <img> path below.
    }
  }

  const url = URL.createObjectURL(file);
  try {
    const image = await new Promise((resolve, reject) => {
      const element = new Image();
      element.onload = () => resolve(element);
      element.onerror = () => reject(new Error("decode failed"));
      element.src = url;
    });
    return image;
  } finally {
    // The bitmap is already drawn to a canvas by the time this matters.
    setTimeout(() => URL.revokeObjectURL(url), 0);
  }
}

/**
 * @returns {Promise<{blob: Blob, width: number, height: number,
 *                    originalWidth: number, originalHeight: number,
 *                    resized: boolean, scale: number}>}
 */
export async function resizeForUpload(file, maxEdge = MAX_EDGE, quality = JPEG_QUALITY) {
  const source = await decode(file);

  const originalWidth = source.width;
  const originalHeight = source.height;
  const longest = Math.max(originalWidth, originalHeight);

  // Never upscale: a small photo stays the size it is.
  const scale = longest > maxEdge ? maxEdge / longest : 1;
  const width = Math.max(1, Math.round(originalWidth * scale));
  const height = Math.max(1, Math.round(originalHeight * scale));

  // Always normalize through <canvas> when possible so EXIF orientation from
  // phone cameras (e.g. small sideways JPEGs) is baked into upright pixels.
  const canvas = document.createElement("canvas");
  canvas.width = width;
  canvas.height = height;

  const context = canvas.getContext("2d");
  if (!context) {
    if (typeof source.close === "function") source.close();
    if (scale === 1 && file.size <= 1_200_000) {
      return {
        blob: file,
        width: originalWidth,
        height: originalHeight,
        originalWidth,
        originalHeight,
        resized: false,
        scale: 1,
      };
    }
    throw new Error("This phone cannot resize the photo. Please try another one.");
  }

  context.imageSmoothingEnabled = true;
  context.imageSmoothingQuality = "high";
  context.drawImage(source, 0, 0, width, height);

  if (typeof source.close === "function") source.close();

  const blob = await new Promise((resolve) =>
    canvas.toBlob(resolve, "image/jpeg", quality)
  );

  if (!blob) {
    throw new Error("Could not read that photo. Please take it again.");
  }

  return {
    blob,
    width,
    height,
    originalWidth,
    originalHeight,
    resized: scale < 1,
    scale,
  };
}

/** Human summary for the UI: "1920×1080 → 1280×720". */
export function resizeSummary(result) {
  if (!result) return "";
  const from = `${result.originalWidth}×${result.originalHeight}`;
  if (!result.resized) return `${from} — already small enough`;
  return `${from} → ${result.width}×${result.height}`;
}
