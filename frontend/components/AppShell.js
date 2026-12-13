"use client";

import { useEffect, useState } from "react";

import { api } from "@/lib/api";

/**
 * The shell every screen sits in.
 *
 * It pings /health on load (constraint 10). Render's free tier sleeps, so this
 * request wakes the server while the shopkeeper is still typing, and the little
 * dot tells them the truth instead of leaving them guessing at a dead button.
 */

const STEPS = [
  { key: "login", label: "Login" },
  { key: "shop", label: "Shop" },
  { key: "scan", label: "Scan" },
  { key: "order", label: "Order" },
];

function useHealth() {
  const [state, setState] = useState({ status: "checking", data: null, error: null });

  const ping = () => {
    setState((previous) => ({ ...previous, status: "checking" }));
    api
      .health()
      .then((data) => setState({ status: "ok", data, error: null }))
      .catch((error) => setState({ status: "offline", data: null, error: error.message }));
  };

  useEffect(() => {
    let alive = true;
    api
      .health()
      .then((data) => alive && setState({ status: "ok", data, error: null }))
      .catch(
        (error) => alive && setState({ status: "offline", data: null, error: error.message })
      );
    return () => {
      alive = false;
    };
  }, []);

  return { ...state, ping };
}

function HealthDot({ health }) {
  if (health.status === "checking") {
    return (
      <span className="chip ghost small" title="Waking the server">
        waking…
      </span>
    );
  }

  if (health.status === "offline") {
    return (
      <button
        type="button"
        className="chip missing small"
        onClick={health.ping}
        title={health.error || "Server unreachable"}
      >
        offline · retry
      </button>
    );
  }

  const integrations = health.data?.integrations || {};
  const live = integrations.gemini ? "live scan on" : "demo shelf only";

  return (
    <span className="chip have small" title={`Gemini: ${integrations.gemini}; Adaption: ${integrations.adaption}; Supabase: ${integrations.supabase}`}>
      ready · {live}
    </span>
  );
}

function StepStrip({ current }) {
  const index = STEPS.findIndex((step) => step.key === current);
  if (index === -1) return null;

  return (
    <nav className="steps" aria-label="Progress">
      {STEPS.map((step, position) => (
        <span key={step.key} style={{ display: "inline-flex", gap: 6, alignItems: "center" }}>
          <span className={position <= index ? "on" : undefined}>{step.label}</span>
          {position < STEPS.length - 1 ? <span aria-hidden="true">→</span> : null}
        </span>
      ))}
    </nav>
  );
}

export default function AppShell({ children, step, title, hindi, subtitle }) {
  const health = useHealth();

  return (
    <main className="app">
      <header className="topbar">
        <div className="brand">
          <strong>Festival Stock Radar</strong>
          <span className="small muted">त्योहार स्टॉक रडार</span>
        </div>
        <HealthDot health={health} />
      </header>

      {step ? <StepStrip current={step} /> : null}

      {title ? (
        <div style={{ margin: "14px 0 16px" }}>
          <h1>{title}</h1>
          {hindi ? <span className="hindi">{hindi}</span> : null}
          {subtitle ? (
            <p className="muted" style={{ marginTop: 6 }}>
              {subtitle}
            </p>
          ) : null}
        </div>
      ) : null}

      {children}
    </main>
  );
}
