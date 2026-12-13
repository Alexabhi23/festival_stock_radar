/**
 * Compact 3-tile Neo-Brutalist summary ribbon for dashboards and history.
 */

export default function KpiStrip({ items = [] }) {
  if (!items.length) return null;

  return (
    <div className="kpi-strip snap-in">
      {items.map((item) => (
        <div key={item.label} className={`kpi-tile ${item.tone || "paper"}`}>
          <div className="small muted" style={{ fontWeight: 700 }}>
            {item.label}
          </div>
          {item.hindi ? (
            <div className="small muted" style={{ fontSize: 11 }}>
              {item.hindi}
            </div>
          ) : null}
          <div className="big-num" style={{ fontSize: 22, marginTop: 4 }}>
            {item.value}
          </div>
          {item.sub ? (
            <div className="small muted" style={{ marginTop: 2 }}>
              {item.sub}
            </div>
          ) : null}
        </div>
      ))}
    </div>
  );
}
