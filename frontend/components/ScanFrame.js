/**
 * Camera viewfinder & live scan-sweep frame for /scan.
 */

function CameraIcon() {
  return (
    <svg width="38" height="38" viewBox="0 0 38 38" fill="none" aria-hidden="true">
      <rect x="4" y="9" width="30" height="23" fill="#FFC933" stroke="#1B1B1B" strokeWidth="3" />
      <rect x="13" y="4" width="12" height="5" fill="#FFFAF0" stroke="#1B1B1B" strokeWidth="2.5" />
      <rect x="13" y="15" width="12" height="11" fill="#FFFAF0" stroke="#1B1B1B" strokeWidth="2.5" />
      <rect x="16.5" y="18" width="5" height="5" fill="#1B1B1B" />
    </svg>
  );
}

export default function ScanFrame({
  imageUrl,
  alt = "Shelf photo",
  scanning = false,
  emptyTitle = "No photo yet · अभी फोटो नहीं है",
  emptyHint = "Take a bright photo or pick one from your gallery.",
}) {
  if (imageUrl) {
    return (
      <div className="scan-frame">
        {/* eslint-disable-next-line @next/next/no-img-element */}
        <img src={imageUrl} alt={alt} className="thumb" style={{ border: "none", display: "block" }} />
        {scanning ? (
          <>
            <div className="scan-bar" aria-hidden="true" />
            <span className="chip haldi small scan-badge">READING SHELF…</span>
          </>
        ) : null}
      </div>
    );
  }

  return (
    <div className="viewfinder">
      <CameraIcon />
      <div className="stack" style={{ gap: 4, alignItems: "center", textAlign: "center" }}>
        <strong>{emptyTitle}</strong>
        <p className="small muted">{emptyHint}</p>
      </div>
    </div>
  );
}
