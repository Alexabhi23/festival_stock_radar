"use client";

import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";

import AppShell from "@/components/AppShell";
import { DEMO_SESSION, clearAllStores, session, shopStore } from "@/lib/session";
import { getSupabase, supabaseConfigured } from "@/lib/supabase";

/** Supabase speaks error codes; shopkeepers speak sentences. */
function plainError(message) {
  const text = String(message || "").toLowerCase();
  if (text.includes("invalid login credentials")) return "Wrong email or password.";
  if (text.includes("already registered")) return "This email already has an account. Sign in instead.";
  if (text.includes("password should be at least")) return "Password needs at least 6 letters.";
  if (text.includes("unable to validate email")) return "That email does not look right.";
  if (text.includes("email not confirmed")) {
    return "Please confirm your email first, or tap Resend confirmation below.";
  }
  if (
    text.includes("phone_provider_disabled") ||
    text.includes("unsupported phone provider") ||
    (text.includes("sms") &&
      (text.includes("disabled") || text.includes("not configured") || text.includes("provider")))
  ) {
    return "Phone OTP is not turned on in Supabase yet. Use Email login or Try the demo shop.";
  }
  if (text.includes("invalid phone") || text.includes("unable to validate phone")) {
    return "Enter a valid 10-digit Indian mobile number (like 9876543210).";
  }
  if (
    text.includes("token has expired") ||
    (text.includes("otp") && (text.includes("expired") || text.includes("invalid"))) ||
    text.includes("invalid token")
  ) {
    return "That OTP is wrong or expired. Please check the code or send a new one.";
  }
  if (text.includes("rate limit") || text.includes("too many")) {
    return "Too many tries. Wait a minute and try again.";
  }
  return message || "Could not sign in. Please try again.";
}

/** Auto-normalize 10-digit Indian mobile numbers to +91XXXXXXXXXX. */
function normalizeIndianPhone(raw) {
  const trimmed = String(raw || "").trim();
  if (!trimmed) return null;
  const cleaned = trimmed.replace(/[\s\-()]/g, "");
  if (/^\+\d{10,15}$/.test(cleaned)) return cleaned;

  const digits = cleaned.replace(/\D/g, "");
  if (digits.length === 10) return `+91${digits}`;
  if (digits.length === 11 && digits.startsWith("0")) return `+91${digits.slice(1)}`;
  if (digits.length === 12 && digits.startsWith("91")) return `+${digits}`;
  return null;
}

export default function LoginPage() {
  const router = useRouter();
  const configured = supabaseConfigured();

  const [authTab, setAuthTab] = useState("email"); // "email" | "phone"
  const [mode, setMode] = useState("signin");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [showPassword, setShowPassword] = useState(false);
  const [canResendEmail, setCanResendEmail] = useState(false);

  const [phoneInput, setPhoneInput] = useState("");
  const [otpPhone, setOtpPhone] = useState("");
  const [otpCode, setOtpCode] = useState("");
  const [otpSent, setOtpSent] = useState(false);

  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

  useEffect(() => {
    if (session.get()) {
      router.replace(shopStore.get() ? "/scan" : "/shop");
    }
  }, [router]);

  function switchAuthTab(nextTab) {
    setAuthTab(nextTab);
    setError("");
    setNotice("");
  }

  async function finishSupabaseLogin(supabase, supaSession, user) {
    clearAllStores();
    session.set({
      mode: "supabase",
      email: user?.email || user?.phone || email.trim() || otpPhone,
      phone: user?.phone || otpPhone || null,
      userId: user?.id || null,
      token: supaSession.access_token,
    });

    try {
      const { data: cloudShop } = await supabase.from("shops").select("*").maybeSingle();
      if (cloudShop && cloudShop.name) {
        shopStore.set({
          name: cloudShop.name || "",
          type: cloudShop.type || "Kirana",
          city: cloudShop.city || "",
          supplier_name: cloudShop.supplier_name || "",
          supplier_phone: cloudShop.supplier_phone || "",
        });
        router.push("/scan");
        return;
      }
    } catch {
      // Cloud shop lookup failed — fall back to /shop form.
    }

    router.push("/shop");
  }

  async function handleEmailSubmit(event) {
    event.preventDefault();
    setError("");
    setNotice("");
    setCanResendEmail(false);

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
          setCanResendEmail(true);
          setMode("signin");
          return;
        }

        await finishSupabaseLogin(supabase, data.session, data.user);
        return;
      }

      const { data, error: signInError } = await supabase.auth.signInWithPassword({
        email: email.trim(),
        password,
      });
      if (signInError) {
        if (String(signInError.message || "").toLowerCase().includes("email not confirmed")) {
          setCanResendEmail(true);
        }
        throw signInError;
      }

      await finishSupabaseLogin(supabase, data.session, data.user);
    } catch (caught) {
      setError(plainError(caught.message));
    } finally {
      setBusy(false);
    }
  }

  async function handleResendConfirmation() {
    setError("");
    setNotice("");
    const supabase = getSupabase();
    if (!supabase || !email.trim()) return;

    setBusy(true);
    try {
      const { error: resendError } = await supabase.auth.resend({
        type: "signup",
        email: email.trim(),
      });
      if (resendError) throw resendError;
      setNotice("Confirmation email sent again. Check your inbox or spam folder.");
    } catch (caught) {
      setError(plainError(caught.message));
    } finally {
      setBusy(false);
    }
  }

  async function handleSendOtp(event) {
    event.preventDefault();
    setError("");
    setNotice("");

    const supabase = getSupabase();
    if (!supabase) {
      setError("Login is not set up in this build. Use the demo button below.");
      return;
    }

    const normalized = normalizeIndianPhone(phoneInput);
    if (!normalized) {
      setError("Enter a valid 10-digit Indian mobile number (like 9876543210).");
      return;
    }

    setBusy(true);
    try {
      const { error: otpError } = await supabase.auth.signInWithOtp({ phone: normalized });
      if (otpError) throw otpError;

      setOtpPhone(normalized);
      setOtpSent(true);
      setOtpCode("");
      setNotice(`OTP sent to ${normalized}. Enter the SMS code below.`);
    } catch (caught) {
      setError(plainError(caught.message));
    } finally {
      setBusy(false);
    }
  }

  async function handleVerifyOtp(event) {
    event.preventDefault();
    setError("");
    setNotice("");

    const supabase = getSupabase();
    if (!supabase) {
      setError("Login is not set up in this build. Use the demo button below.");
      return;
    }

    const token = otpCode.trim();
    if (token.length < 4) {
      setError("Enter the OTP sent to your phone.");
      return;
    }

    setBusy(true);
    try {
      const { data, error: verifyError } = await supabase.auth.verifyOtp({
        phone: otpPhone,
        token,
        type: "sms",
      });
      if (verifyError) throw verifyError;
      if (!data?.session) {
        throw new Error("Could not start session. Please request a new OTP.");
      }

      await finishSupabaseLogin(supabase, data.session, data.user);
    } catch (caught) {
      setError(plainError(caught.message));
    } finally {
      setBusy(false);
    }
  }

  async function handleResendOtp() {
    setError("");
    setNotice("");
    const supabase = getSupabase();
    if (!supabase || !otpPhone) return;

    setBusy(true);
    try {
      const { error: otpError } = await supabase.auth.signInWithOtp({ phone: otpPhone });
      if (otpError) throw otpError;
      setNotice(`New OTP sent to ${otpPhone}.`);
    } catch (caught) {
      setError(plainError(caught.message));
    } finally {
      setBusy(false);
    }
  }

  function continueAsDemo() {
    const supabase = getSupabase();
    if (supabase) {
      supabase.auth.signOut().catch(() => {});
    }
    clearAllStores();
    session.set(DEMO_SESSION);
    router.push("/shop");
  }

  return (
    <AppShell step="login">
      <div className="desktop-split">
        <div className="desktop-main">
          <div className="box lift">
            <h1>Your shop, ready for the festival.</h1>
            <span className="hindi">त्योहार के लिए दुकान तैयार।</span>
            <p className="muted" style={{ marginTop: 10 }}>
              Photo your shelf. We tell you what to order. Send it to your supplier.
            </p>
          </div>

          {configured ? (
            <div className="box stack" style={{ padding: 0, overflow: "hidden", gap: 0 }}>
              <div className="seg-bar" role="tablist" aria-label="Login method" style={{ border: "none", borderBottom: "3px solid var(--ink)" }}>
                <button
                  type="button"
                  role="tab"
                  aria-selected={authTab === "email"}
                  className={`seg-btn${authTab === "email" ? " active" : ""}`}
                  onClick={() => switchAuthTab("email")}
                  disabled={busy}
                >
                  Email · ईमेल
                </button>
                <button
                  type="button"
                  role="tab"
                  aria-selected={authTab === "phone"}
                  className={`seg-btn${authTab === "phone" ? " active" : ""}`}
                  onClick={() => switchAuthTab("phone")}
                  disabled={busy}
                >
                  Phone OTP · फ़ोन OTP
                </button>
              </div>

              <div className="stack" style={{ padding: "var(--pad)" }}>
                {authTab === "email" ? (
                  <form onSubmit={handleEmailSubmit} className="stack">
                    <div className="row between wrap">
                      <span className="chip small">
                        {mode === "signup" ? "NEW SHOP · नया खाता" : "SIGN IN · लॉगिन"}
                      </span>
                    </div>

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
                      <div className="row between">
                        <label className="label" htmlFor="password">
                          Password <span className="hi">पासवर्ड</span>
                        </label>
                        <button
                          type="button"
                          className="chip ghost small"
                          style={{ cursor: "pointer", fontFamily: "inherit" }}
                          onClick={() => setShowPassword((prev) => !prev)}
                        >
                          {showPassword ? "HIDE" : "SHOW"}
                        </button>
                      </div>
                      <input
                        id="password"
                        className="input"
                        type={showPassword ? "text" : "password"}
                        autoComplete={mode === "signup" ? "new-password" : "current-password"}
                        required
                        minLength={6}
                        value={password}
                        onChange={(event) => setPassword(event.target.value)}
                        placeholder="At least 6 letters"
                      />
                    </div>

                    {error ? <p className="err shake-err">{error}</p> : null}
                    {notice ? <div className="banner pista">{notice}</div> : null}

                    <button className="btn block cta" type="submit" disabled={busy}>
                      {busy
                        ? "Please wait…"
                        : mode === "signup"
                          ? "Create account · खाता बनाएं"
                          : "Login · लॉगिन"}
                    </button>

                    {canResendEmail && email.trim() ? (
                      <button
                        type="button"
                        className="btn block paper sm"
                        onClick={handleResendConfirmation}
                        disabled={busy}
                      >
                        Resend confirmation · दोबारा भेजें
                      </button>
                    ) : null}

                    <button
                      type="button"
                      className="btn block paper sm"
                      onClick={() => {
                        setMode(mode === "signup" ? "signin" : "signup");
                        setError("");
                        setNotice("");
                        setCanResendEmail(false);
                      }}
                      disabled={busy}
                    >
                      {mode === "signup" ? "I already have an account" : "New shop? Create account"}
                    </button>
                  </form>
                ) : !otpSent ? (
                  <form onSubmit={handleSendOtp} className="stack">
                    <div className="row" style={{ gap: 8 }}>
                      <span className="chip haldi small">1. Phone</span>
                      <span className="small muted">→</span>
                      <span className="chip ghost small">2. Verify OTP</span>
                    </div>

                    <div className="field">
                      <label className="label" htmlFor="phone">
                        Phone number <span className="hi">फ़ोन नंबर</span>
                      </label>
                      <div className="prefix-group">
                        <span className="prefix-tag">+91</span>
                        <input
                          id="phone"
                          className="input"
                          type="tel"
                          inputMode="tel"
                          autoComplete="tel"
                          required
                          value={phoneInput}
                          onChange={(event) => setPhoneInput(event.target.value)}
                          placeholder="9876543210"
                        />
                      </div>
                      <span className="help">
                        10-digit Indian mobile number (+91 added automatically).
                      </span>
                    </div>

                    {error ? <p className="err shake-err">{error}</p> : null}
                    {notice ? <div className="banner pista">{notice}</div> : null}

                    <button className="btn block cta" type="submit" disabled={busy}>
                      {busy ? "Sending OTP…" : "Send OTP · OTP भेजें"}
                    </button>
                  </form>
                ) : (
                  <form onSubmit={handleVerifyOtp} className="stack">
                    <div className="row" style={{ gap: 8 }}>
                      <span className="chip have small">1. Phone ✓</span>
                      <span className="small muted">→</span>
                      <span className="chip haldi small">2. Verify OTP</span>
                    </div>

                    <div className="field">
                      <label className="label" htmlFor="otp">
                        OTP code <span className="hi">OTP कोड</span>
                      </label>
                      <input
                        id="otp"
                        className="input"
                        type="text"
                        inputMode="numeric"
                        autoComplete="one-time-code"
                        required
                        maxLength={6}
                        value={otpCode}
                        onChange={(event) => setOtpCode(event.target.value)}
                        placeholder="123456"
                      />
                      <span className="help">Sent to {otpPhone}</span>
                    </div>

                    {error ? <p className="err shake-err">{error}</p> : null}
                    {notice ? <div className="banner pista">{notice}</div> : null}

                    <button className="btn block cta" type="submit" disabled={busy}>
                      {busy ? "Checking…" : "Verify & Login · सत्यापित करें"}
                    </button>

                    <div className="row">
                      <button
                        type="button"
                        className="btn sm paper"
                        style={{ flex: 1 }}
                        onClick={handleResendOtp}
                        disabled={busy}
                      >
                        Resend OTP
                      </button>
                      <button
                        type="button"
                        className="btn sm paper"
                        style={{ flex: 1 }}
                        onClick={() => {
                          setOtpSent(false);
                          setOtpCode("");
                          setError("");
                          setNotice("");
                        }}
                        disabled={busy}
                      >
                        Change number
                      </button>
                    </div>
                  </form>
                )}
              </div>
            </div>
          ) : (
            <div className="banner">
              Account sign-in is off in this local build (no Supabase keys). Use the Demo Shop card
              to explore every screen immediately.
            </div>
          )}
        </div>

        <aside className="desktop-aside">
          <div className="box haldi stack" style={{ gap: 10 }}>
            <strong>Why create an account? · खाता क्यों?</strong>
            <div className="stack" style={{ gap: 6 }}>
              <span className="small">✓ Save shop profile &amp; supplier number across devices</span>
              <span className="small">✓ Keep order &amp; shelf scan history in the cloud</span>
              <span className="small">✓ Get regional festival demand alerts for your city</span>
            </div>
          </div>

          <div className="box pista lift stack" style={{ gap: 10 }}>
            <div className="row between wrap">
              <strong>Try Demo Shop</strong>
              <span className="chip small">No login needed</span>
            </div>
            <span className="hindi">बिना खाते के डेमो देखें</span>
            <p className="small">
              Test the shelf scanner, festival planner, chatbot, and buy-price-only supplier PDF
              right away on this device.
            </p>
            <button type="button" className="btn block paper" onClick={continueAsDemo}>
              Try the demo shop · डेमो दुकान →
            </button>
          </div>
        </aside>
      </div>
    </AppShell>
  );
}
