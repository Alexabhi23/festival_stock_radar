import Link from "next/link";

function EmptyStampIcon() {
  return (
    <svg width="36" height="36" viewBox="0 0 36 36" fill="none" aria-hidden="true">
      <rect x="3" y="3" width="30" height="30" fill="#FFC933" stroke="#1B1B1B" strokeWidth="3" />
      <rect x="9" y="10" width="18" height="4" fill="#1B1B1B" />
      <rect x="9" y="17" width="12" height="4" fill="#1B1B1B" />
      <rect x="9" y="24" width="8" height="3" fill="#8BD17C" stroke="#1B1B1B" strokeWidth="1.5" />
    </svg>
  );
}

function ActionButton({ action, className }) {
  if (!action) return null;
  if (action.href) {
    return (
      <Link href={action.href} className={className}>
        {action.label}
      </Link>
    );
  }
  return (
    <button type="button" className={className} onClick={action.onClick} disabled={action.disabled}>
      {action.label}
    </button>
  );
}

export default function EmptyStateCard({
  badge,
  title,
  hindi,
  body,
  steps = [],
  tone = "paper",
  primary,
  secondary,
}) {
  return (
    <div className={`box ${tone} empty-card snap-in`}>
      <div className="row" style={{ alignItems: "flex-start", gap: 12 }}>
        <EmptyStampIcon />
        <div className="stack" style={{ gap: 4, flex: 1 }}>
          {badge ? (
            <div>
              <span className="chip haldi small">{badge}</span>
            </div>
          ) : null}
          <h2>{title}</h2>
          {hindi ? <span className="hindi">{hindi}</span> : null}
        </div>
      </div>

      {body ? <p className="muted">{body}</p> : null}

      {steps.length > 0 ? (
        <div className="empty-steps">
          {steps.map((step, index) => (
            <div key={step} className="row" style={{ gap: 8 }}>
              <span className="step-num" style={{ width: 24, height: 24, fontSize: 12 }}>
                {index + 1}
              </span>
              <span className="small" style={{ fontWeight: 700 }}>
                {step}
              </span>
            </div>
          ))}
        </div>
      ) : null}

      {primary || secondary ? (
        <div className="row wrap" style={{ gap: 10, marginTop: 4 }}>
          <ActionButton action={primary} className="btn sm" />
          <ActionButton action={secondary} className="btn sm paper" />
        </div>
      ) : null}
    </div>
  );
}
