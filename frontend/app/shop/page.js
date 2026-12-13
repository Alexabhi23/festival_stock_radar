"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";

import AppShell from "@/components/AppShell";
import { session, shopStore } from "@/lib/session";
import { getSupabase } from "@/lib/supabase";

const SHOP_TYPES = [
  "Kirana",
  "General store",
  "Dairy",
  "Sweet shop",
  "Medical",
  "Other",
];

const CITIES = [
  "Delhi", "Mumbai", "Bengaluru", "Chennai", "Kolkata", "Hyderabad",
  "Pune", "Ahmedabad", "Jaipur", "Lucknow", "Patna", "Varanasi",
  "Kochi", "Indore", "Nagpur", "Surat", "Chandigarh", "Guwahati",
];

const EMPTY = {
  name: "",
  type: "Kirana",
  city: "",
  supplier_name: "",
  supplier_phone: "",
};

export default function ShopPage() {
  const router = useRouter();
  const [form, setForm] = useState(EMPTY);
  const [hasExistingShop, setHasExistingShop] = useState(false);
  const [error, setError] = useState("");
  const [warning, setWarning] = useState("");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    const current = session.get();
    if (!current) {
      router.replace("/login");
      return;
    }
    const saved = shopStore.get();
    if (saved) {
      setForm({ ...EMPTY, ...saved });
      setHasExistingShop(true);
      return;
    }

    const supabase = getSupabase();
    if (current.mode === "supabase" && supabase) {
      let alive = true;
      supabase
        .from("shops")
        .select("*")
        .maybeSingle()
        .then(({ data }) => {
          if (!alive || !data || !data.name) return;
          const profile = {
            ...EMPTY,
            name: data.name || "",
            type: data.type || "Kirana",
            city: data.city || "",
            supplier_name: data.supplier_name || "",
            supplier_phone: data.supplier_phone || "",
          };
          shopStore.set(profile);
          setForm(profile);
          setHasExistingShop(true);
        })
        .catch(() => {});
      return () => {
        alive = false;
      };
    }
  }, [router]);

  function update(field, value) {
    setForm((current) => ({ ...current, [field]: value }));
  }

  async function handleSubmit(event) {
    event.preventDefault();
    setError("");
    setWarning("");

    if (!form.name.trim()) {
      setError("Please write your shop name.");
      return;
    }

    const digits = form.supplier_phone.replace(/\D/g, "");
    if (form.supplier_phone && digits.length !== 10 && digits.length !== 12) {
      setError("Supplier phone should be 10 digits.");
      return;
    }

    const profile = {
      ...form,
      name: form.name.trim(),
      city: form.city.trim(),
      supplier_name: form.supplier_name.trim(),
      supplier_phone: digits.slice(-10),
    };

    setBusy(true);

    // Always keep it on the phone: the whole flow works from here.
    shopStore.set(profile);

    // Best effort: mirror into Supabase so a real account has its shop saved.
    const current = session.get();
    const supabase = getSupabase();
    let syncFailedReason = "";
    if (current?.mode === "supabase" && current.userId && supabase) {
      try {
        const { error: upsertError } = await supabase.from("shops").upsert(
          {
            user_id: current.userId,
            name: profile.name,
            type: profile.type,
            city: profile.city,
            supplier_name: profile.supplier_name,
            supplier_phone: profile.supplier_phone,
          },
          { onConflict: "user_id" }
        );
        if (upsertError) {
          syncFailedReason = upsertError.message || "cloud sync failed";
        }
      } catch (caught) {
        syncFailedReason = caught?.message || "cloud sync failed";
      }
    }

    setBusy(false);

    if (syncFailedReason) {
      setWarning(
        "Saved on this phone, but could not sync to your cloud account right now. Tap Continue below when ready."
      );
      return;
    }

    router.push("/scan");
  }

  return (
    <AppShell
      step="shop"
      title="Your shop"
      hindi="आपकी दुकान"
      subtitle="We use this to pick the right festival for your area."
    >
      <div className="desktop-split">
        <form onSubmit={handleSubmit} className="desktop-main">
          {hasExistingShop ? (
            <div className="row between wrap">
              <span className="small muted">Saved shop · सहेजी गई दुकान</span>
              <Link href="/scan" className="small">
                ← Back to shelf · अलमारी पर जाएं
              </Link>
            </div>
          ) : null}

          <div className="box stack">
            <div className="row between wrap">
              <strong>1. Store Identity · दुकान की जानकारी</strong>
              <span className="chip small">Step 1</span>
            </div>

            <div className="field">
              <label className="label" htmlFor="name">
                Shop name <span className="hi">दुकान का नाम</span>
              </label>
              <input
                id="name"
                className="input"
                value={form.name}
                onChange={(event) => update("name", event.target.value)}
                placeholder="Sharma Kirana Store"
                autoComplete="organization"
                required
              />
            </div>

            <div className="field">
              <span className="label">
                Shop type <span className="hi">दुकान का प्रकार</span>
              </span>
              <div className="tile-grid" role="group" aria-label="Shop type">
                {SHOP_TYPES.map((type) => (
                  <button
                    key={type}
                    type="button"
                    className={`tile-btn${form.type === type ? " active" : ""}`}
                    onClick={() => update("type", type)}
                  >
                    {type}
                  </button>
                ))}
              </div>
            </div>

            <div className="field">
              <label className="label" htmlFor="city">
                City <span className="hi">शहर</span>
              </label>
              <input
                id="city"
                className="input"
                list="city-list"
                value={form.city}
                onChange={(event) => update("city", event.target.value)}
                placeholder="Delhi"
                autoComplete="address-level2"
              />
              <datalist id="city-list">
                {CITIES.map((city) => (
                  <option key={city} value={city} />
                ))}
              </datalist>
              <div className="row wrap" style={{ gap: 6, marginTop: 4 }}>
                {["Delhi", "Mumbai", "Bengaluru", "Kolkata", "Jaipur", "Kochi"].map((quickCity) => (
                  <button
                    key={quickCity}
                    type="button"
                    className={form.city.trim() === quickCity ? "chip low small" : "chip ghost small"}
                    style={{ cursor: "pointer", fontFamily: "inherit" }}
                    onClick={() => update("city", quickCity)}
                  >
                    {quickCity}
                  </button>
                ))}
              </div>
              <span className="help">
                Festivals change by region. Kochi and Delhi are not the same.
              </span>
            </div>
          </div>

          <div className="box paper stack">
            <div className="row between wrap">
              <strong>2. Supplier &amp; WhatsApp · सप्लायर</strong>
              <span
                key={String(form.supplier_phone.replace(/\D/g, "").length >= 10)}
                className={`chip small stamp-pop ${
                  form.supplier_phone.replace(/\D/g, "").length >= 10 ? "have" : "ghost"
                }`}
              >
                {form.supplier_phone.replace(/\D/g, "").length >= 10
                  ? "WhatsApp Ready ✓"
                  : "Optional"}
              </span>
            </div>

            <div className="field">
              <label className="label" htmlFor="supplier_name">
                Supplier name <span className="hi">सप्लायर का नाम</span>
              </label>
              <input
                id="supplier_name"
                className="input"
                value={form.supplier_name}
                onChange={(event) => update("supplier_name", event.target.value)}
                placeholder="Gupta Distributors"
              />
            </div>

            <div className="field">
              <label className="label" htmlFor="supplier_phone">
                Supplier phone <span className="hi">सप्लायर का फोन</span>
              </label>
              <div className="prefix-group">
                <span className="prefix-tag">+91</span>
                <input
                  id="supplier_phone"
                  className="input"
                  type="tel"
                  inputMode="numeric"
                  value={form.supplier_phone}
                  onChange={(event) => update("supplier_phone", event.target.value)}
                  placeholder="9876543210"
                />
              </div>
              <span className="help">We send the order here on WhatsApp.</span>
            </div>
          </div>

          {error ? <p className="err shake-err">{error}</p> : null}
          {warning ? (
            <div className="banner">
              <div className="stack" style={{ gap: 8, width: "100%" }}>
                <span>{warning}</span>
                <Link href="/scan" className="btn sm paper">
                  Continue to shelf scan → · आगे बढ़ें
                </Link>
              </div>
            </div>
          ) : null}

          <button className="btn block cta" type="submit" disabled={busy}>
            {busy ? "Saving…" : "Next: photo your shelf · अलमारी फोटो लें"}
          </button>
        </form>

        <aside className="desktop-aside">
          <div className="box haldi lift stack" style={{ gap: 8 }}>
            <div className="row between wrap">
              <span className="label">Order card preview · ऑर्डर कार्ड</span>
              <span
                className={`chip small ${
                  form.supplier_phone.replace(/\D/g, "").length >= 10 ? "have" : "ghost"
                }`}
              >
                {form.supplier_phone.replace(/\D/g, "").length >= 10
                  ? "WhatsApp Ready ✓"
                  : "Add phone for WhatsApp"}
              </span>
            </div>
            <h2>{form.name.trim() || "Your Shop Name"}</h2>
            <div className="row wrap" style={{ gap: 6 }}>
              <span className="chip small">{form.type || "Kirana"}</span>
              {form.city.trim() ? <span className="chip small">{form.city.trim()}</span> : null}
            </div>
            <hr className="divider" />
            <div className="stack" style={{ gap: 2 }}>
              <span className="small" style={{ fontWeight: 700 }}>
                Supplier · सप्लायर
              </span>
              <span className="small">
                {form.supplier_name.trim() || "Not set yet"}
                {form.supplier_phone.trim() ? ` · ${form.supplier_phone.trim()}` : ""}
              </span>
            </div>
          </div>

          <div className="box paper stack" style={{ gap: 6 }}>
            <strong>Why we ask for city &amp; supplier</strong>
            <span className="hindi">शहर और सप्लायर क्यों ज़रूरी हैं</span>
            <p className="small muted">
              Festival demand shifts by city (Onam in Kochi, Diwali in Delhi, Durga Puja in
              Kolkata). Your supplier phone lets WhatsApp open directly to their chat with your
              buy-price PO.
            </p>
          </div>
        </aside>
      </div>
    </AppShell>
  );
}
