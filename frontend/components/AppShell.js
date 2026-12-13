"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { usePathname, useRouter } from "next/navigation";

import ChatDrawer from "@/components/ChatDrawer";
import { api } from "@/lib/api";
import { activateSession, clearAllStores, session } from "@/lib/session";
import { getSupabase, subscribeAuth, supabaseConfigured } from "@/lib/supabase";

/**
 * The shell every screen sits in.
 *
 * It pings /health on load (constraint 10). Render's free tier sleeps, so this
 * request wakes the server while the shopkeeper is still typing, and the little
 * dot tells them the truth instead of leaving them guessing at a dead button.
 */

const STEPS = [
  { key: "login", label: "Login", href: "/login" },
  { key: "shop", label: "Shop", href: "/shop" },
  { key: "scan", label: "Scan", href: "/scan" },
  { key: "recommend", label: "Plan", href: "/recommend" },
  { key: "order", label: "Order", href: "/order" },
];

const NAV_ITEMS = [
  { href: "/", label: "Home · होम" },
  { href: "/shop", label: "Shop · दुकान" },
  { href: "/scan", label: "Scan · स्कैन" },
  { href: "/recommend", label: "Plan · योजना" },
  { href: "/order", label: "Order · ऑर्डर" },
  { href: "/history", label: "History · इतिहास" },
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
        <span className="status-sq checking" aria-hidden="true" />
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
        <span className="status-sq offline" aria-hidden="true" />
        offline · retry
      </button>
    );
  }

  const integrations = health.data?.integrations || {};
  const live = integrations.gemini ? "live scan on" : "demo shelf only";

  return (
    <span className="chip have small" title={`Gemini: ${integrations.gemini}; Adaption: ${integrations.adaption}; Supabase: ${integrations.supabase}`}>
      <span className="status-sq ok" aria-hidden="true" />
      ready · {live}
    </span>
  );
}

function StepStrip({ current }) {
  const index = STEPS.findIndex((step) => step.key === current);
  if (index === -1) return null;

  return (
    <nav className="steps" aria-label="Progress">
      {STEPS.map((step, position) => {
        const canGoBack = position < index && step.key !== "login";
        return (
          <span key={step.key} style={{ display: "inline-flex", gap: 6, alignItems: "center" }}>
            {canGoBack ? (
              <Link href={step.href} className="on" style={{ textDecoration: "underline" }}>
                {step.label}
              </Link>
            ) : (
              <span className={position <= index ? "on" : undefined}>{step.label}</span>
            )}
            {position < STEPS.length - 1 ? <span aria-hidden="true">→</span> : null}
          </span>
        );
      })}
    </nav>
  );
}

export default function AppShell({
  children,
  step,
  title,
  hindi,
  subtitle,
  hasDock = false,
}) {
  const router = useRouter();
  const pathname = usePathname();
  const health = useHealth();
  const [hydrated, setHydrated] = useState(false);
  const [hasSession, setHasSession] = useState(false);
  const [signingOut, setSigningOut] = useState(false);

  useEffect(() => {
    setHasSession(Boolean(session.get()));
    setHydrated(true);

    if (!supabaseConfigured()) return undefined;

    return subscribeAuth((supaSession, event) => {
      const current = session.get();

      if (supaSession) {
        // Keep demo mode intact if an old Supabase session surfaces on initial load.
        if (current?.mode === "demo" && event === "INITIAL_SESSION") {
          setHasSession(true);
          return;
        }
        activateSession({
          mode: "supabase",
          email: supaSession.user?.email || supaSession.user?.phone || current?.email || "",
          phone: supaSession.user?.phone || current?.phone || null,
          userId: supaSession.user?.id || null,
          token: supaSession.access_token,
        });
        setHasSession(true);
      } else if (
        event === "SIGNED_OUT" ||
        (current?.mode === "supabase" && event === "INITIAL_SESSION")
      ) {
        clearAllStores();
        setHasSession(false);
      } else {
        setHasSession(Boolean(current));
      }
    });
  }, []);

  async function handleSignOut() {
    setSigningOut(true);
    try {
      const supabase = getSupabase();
      if (supabase) {
        await supabase.auth.signOut();
      }
    } catch {
      // Always clear local state even if Supabase signOut fails offline.
    } finally {
      clearAllStores();
      setHasSession(false);
      setSigningOut(false);
      router.replace("/login");
    }
  }

  return (
    <main className="app">
      <header className="topbar" style={{ flexWrap: "wrap" }}>
        <Link href="/" className="brand" style={{ textDecoration: "none" }}>
          <strong>Festival Stock Radar</strong>
          <span className="small muted">त्योहार स्टॉक रडार</span>
        </Link>
        <div className="row" style={{ gap: 8, flexWrap: "wrap", justifyContent: "flex-end" }}>
          <HealthDot health={health} />
          {hasSession ? (
            <button
              type="button"
              className="chip ghost small"
              onClick={handleSignOut}
              disabled={signingOut}
              style={{ cursor: "pointer", textTransform: "none", fontFamily: "inherit" }}
              title="Sign out"
            >
              {signingOut ? "Signing out…" : "Sign out · साइन आउट"}
            </button>
          ) : null}
        </div>
      </header>

      {!hydrated ? (
        <nav className="topnav" aria-label="Main navigation">
          <Link href="/" className="topnav-link">
            Home · होम
          </Link>
        </nav>
      ) : hasSession ? (
        <nav className="topnav" aria-label="Main navigation">
          {NAV_ITEMS.map((item) => {
            const active =
              item.href === "/" ? pathname === "/" : pathname?.startsWith(item.href);
            return (
              <Link
                key={item.href}
                href={item.href}
                className={`topnav-link${active ? " active" : ""}`}
                aria-current={active ? "page" : undefined}
              >
                {item.label}
              </Link>
            );
          })}
        </nav>
      ) : (
        <nav className="topnav" aria-label="Main navigation">
          <Link
            href="/"
            className={`topnav-link${pathname === "/" ? " active" : ""}`}
            aria-current={pathname === "/" ? "page" : undefined}
          >
            Home · होम
          </Link>
          <Link
            href="/login"
            className={`topnav-link${pathname === "/login" ? " active" : ""}`}
            aria-current={pathname === "/login" ? "page" : undefined}
          >
            Login · लॉगिन
          </Link>
        </nav>
      )}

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

      <footer className="app-footer">
        <span className="small muted">
          Festival Stock Radar · Buy-price-only supplier PDFs · Offline ready
        </span>
        <div className="row" style={{ gap: 10 }}>
          <Link href="/shop" className="small" style={{ fontWeight: 800 }}>
            Shop
          </Link>
          <Link href="/history" className="small" style={{ fontWeight: 800 }}>
            History
          </Link>
        </div>
      </footer>

      <ChatDrawer hasDock={hasDock} />
    </main>
  );
}
