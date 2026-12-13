/**
 * Stepped Neo-Brutalist skeleton placeholders (zero gradients, zero blur).
 */

export default function SkeletonBlock({ variant = "cards", count = 3 }) {
  if (variant === "line") {
    return (
      <div className="box paper stack" style={{ gap: 10 }} aria-busy="true">
        <div className="skeleton" style={{ width: "48%", height: 14 }} />
        <div className="skeleton" style={{ width: "84%", height: 18 }} />
        <div className="skeleton" style={{ width: "62%", height: 12 }} />
      </div>
    );
  }

  if (variant === "split") {
    return (
      <div className="desktop-split" aria-busy="true">
        <div className="desktop-main stack">
          <div className="box paper stack" style={{ gap: 12 }}>
            <div className="skeleton" style={{ width: "42%", height: 16 }} />
            <div className="skeleton" style={{ width: "78%", height: 24 }} />
            <div className="skeleton" style={{ width: "60%", height: 14 }} />
          </div>
          <div className="card-grid">
            {[0, 1].map((idx) => (
              <div key={idx} className="skeleton-card">
                <div className="skeleton" style={{ width: "55%", height: 18 }} />
                <div className="skeleton" style={{ width: "85%", height: 12 }} />
              </div>
            ))}
          </div>
        </div>
        <div className="desktop-aside stack">
          <div className="box haldi stack" style={{ gap: 10 }}>
            <div className="skeleton" style={{ width: "50%", height: 14 }} />
            <div className="skeleton" style={{ width: "70%", height: 26 }} />
            <div className="skeleton" style={{ width: "88%", height: 12 }} />
          </div>
        </div>
      </div>
    );
  }

  if (variant === "table") {
    return (
      <div className="stack" aria-busy="true">
        <div className="desktop-split">
          <div className="desktop-main">
            <div className="box paper stack" style={{ gap: 10 }}>
              <div className="skeleton" style={{ width: "45%", height: 16 }} />
              <div className="skeleton" style={{ width: "92%", height: 38 }} />
            </div>
          </div>
          <div className="desktop-aside">
            <div className="box lift stack" style={{ gap: 10 }}>
              <div className="skeleton" style={{ width: "40%", height: 14 }} />
              <div className="skeleton" style={{ width: "68%", height: 28 }} />
              <div className="skeleton" style={{ width: "100%", height: 38 }} />
            </div>
          </div>
        </div>
        <div className="box paper stack" style={{ gap: 12 }}>
          {[0, 1, 2, 3].map((row) => (
            <div key={row} className="row between" style={{ gap: 12 }}>
              <div className="skeleton" style={{ width: "42%", height: 16 }} />
              <div className="skeleton" style={{ width: "16%", height: 28 }} />
              <div className="skeleton" style={{ width: "22%", height: 28 }} />
            </div>
          ))}
        </div>
      </div>
    );
  }

  const items = Array.from({ length: Math.max(1, count) }, (_, i) => i);
  return (
    <div className="card-grid" aria-busy="true">
      {items.map((idx) => (
        <div key={idx} className="skeleton-card">
          <div className="row between">
            <div className="skeleton" style={{ width: "48%", height: 18 }} />
            <div className="skeleton" style={{ width: "22%", height: 18 }} />
          </div>
          <div className="skeleton" style={{ width: "82%", height: 14 }} />
          <div className="skeleton" style={{ width: "64%", height: 14 }} />
          <div className="skeleton" style={{ width: "100%", height: 34 }} />
        </div>
      ))}
    </div>
  );
}
