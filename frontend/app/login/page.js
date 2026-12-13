"use client";

import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";

import AppShell from "@/components/AppShell";
import { DEMO_SESSION, session, shopStore } from "@/lib/session";
import { getSupabase, supabaseConfigured } from "@/lib/supabase";

/** Supabase speaks error codes; shopkeepers speak sentences. */
function plainError(message) {
  const text = String(message || "").toLowerCase();
  if (text.includes("invalid login credentials")) return "Wrong email or password.";
  if (text.includes("already registered")) return "This email already has an account. Sign in instead.";
  if (text.includes("password should be at least")) return "Password needs at least 6 letters.";
  if (text.includes("unable to validate email")) return "That email does not look right.";
  if (text.includes("email not confirmed")) return "Please confirm your email first, or turn off email confirmation in Supabase.";
  if (text.includes("rate limit")) return "Too many tries. Wait a minute and try again.";
  return message || "Could not sign in. Please try again.";
}

export default function LoginPage() {
  const router = useRouter();
  const configured = supabaseConfigured();

  const [mode, setMode] = useState("signin");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

  useEffect(() => {
    if (session.get()) {
      router.replace(shopStore.get() ? "/scan" : "/shop");
    }
  }, [router]);

  const nextScreen = () => (shopStore.get() ? "/scan" : "/shop");

  async function handleSubmit(event) {
    event.preventDefault();
    setError("");
    setNotice("");

    const supabase = getSupabase();
    if (!supabase) {
      setError("Login is not set up in this build. Use the demo button below.");
      return;
    }

    setBusy(true);
    try {
      if (mode === "signup") {
        const { data, error: signUpError } = await supabase.auth.signUp({
          email: email.trim(),
          password,
        });
        if (signUpError) throw signUpError;

        if (!data.session) {
          setNotice("Account made. Check your email to confirm, then sign in.");
          setMode("signin");
          return;
        }

        session.set({
          mode: "supabase",
          email: data.user?.email || email.trim(),
          userId: data.user?.id || null,
          token: data.session.access_token,
        });
        router.push("/shop");
        return;
      }

      const { data, error: signInError } = await supabase.auth.signInWithPassword({
        email: email.trim(),
        password,
      });
      if (signInError) throw signInError;

      session.set({
        mode: "supabase",
        email: data.user?.email || email.trim(),
        userId: data.user?.id || null,
        token: data.session.access_token,
      });
      router.push(nextScreen());
    } catch (caught) {
      setError(plainError(caught.message));
    } finally {
      setBusy(false);
    }
  }

  function continueAsDemo() {
    session.set(DEMO_SESSION);
    router.push(nextScreen());
  }

  return (
    <AppShell step="login">
      <div className="box lift">
        <h1>Your shop, ready for the festival.</h1>
        <span className="hindi">त्योहार के लिए दुकान तैयार।</span>
        <p className="muted" style={{ marginTop: 10 }}>
          Photo your shelf. We tell you what to order. Send it to your supplier.
        </p>
      </div>

      {configured ? (
        <form onSubmit={handleSubmit} className="stack" style={{ marginTop: 16 }}>
          <div className="field">
            <label className="label" htmlFor="email">
              Email <span className="hi">ईमेल</span>
            </label>
            <input
              id="email"
              className="input"
              type="email"
              inputMode="email"
              autoComplete="email"
              required
              value={email}
              onChange={(event) => setEmail(event.target.value)}
              placeholder="shop@example.com"
            />
          </div>

          <div className="field">
            <label className="label" htmlFor="password">
              Password <span className="hi">पासवर्ड</span>
            </label>
            <input
              id="password"
              className="input"
              type="password"
              autoComplete={mode === "signup" ? "new-password" : "current-password"}
              required
              minLength={6}
              value={password}
              onChange={(event) => setPassword(event.target.value)}
              placeholder="At least 6 letters"
            />
          </div>

          {error ? <p className="err">{error}</p> : null}
          {notice ? <div className="banner pista">{notice}</div> : null}

          <button className="btn block cta" type="submit" disabled={busy}>
            {busy ? "Please wait…" : mode === "signup" ? "Create account" : "Login"}
          </button>

          <button
            type="button"
            className="btn block paper sm"
            onClick={() => {
              setMode(mode === "signup" ? "signin" : "signup");
              setError("");
              setNotice("");
            }}
          >
            {mode === "signup" ? "I already have an account" : "New shop? Create account"}
          </button>
        </form>
      ) : (
        <div className="banner" style={{ marginTop: 16 }}>
          Login is off in this build (no Supabase keys). The demo below works fully.
        </div>
      )}

      <div style={{ marginTop: 18 }}>
        <hr className="divider" />
        <button type="button" className="btn block pista" onClick={continueAsDemo}>
          Try the demo shop
        </button>
        <p className="help" style={{ marginTop: 8 }}>
          No account needed. Nothing is saved.
        </p>
      </div>
    </AppShell>
  );
}
