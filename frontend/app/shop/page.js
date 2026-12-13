"use client";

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
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (!session.get()) {
      router.replace("/login");
      return;
    }
    const saved = shopStore.get();
    if (saved) setForm({ ...EMPTY, ...saved });
  }, [router]);

  function update(field, value) {
    setForm((current) => ({ ...current, [field]: value }));
  }

  async function handleSubmit(event) {
    event.preventDefault();
    setError("");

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
          // Not fatal — the shop still works on this phone.
          console.warn("shop not saved to Supabase:", upsertError.message);
        }
      } catch (caught) {
        console.warn("shop not saved to Supabase:", caught.message);
      }
    }

    setBusy(false);
    router.push("/scan");
  }

  return (
    <AppShell
      step="shop"
      title="Your shop"
      hindi="आपकी दुकान"
      subtitle="We use this to pick the right festival for your area."
    >
      <form onSubmit={handleSubmit} className="stack">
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
          <label className="label" htmlFor="type">
            Shop type <span className="hi">दुकान का प्रकार</span>
          </label>
          <select
            id="type"
            className="select"
            value={form.type}
            onChange={(event) => update("type", event.target.value)}
          >
            {SHOP_TYPES.map((type) => (
              <option key={type} value={type}>
                {type}
              </option>
            ))}
          </select>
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
          <span className="help">Festivals change by region. Kochi and Delhi are not the same.</span>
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
          <input
            id="supplier_phone"
            className="input"
            type="tel"
            inputMode="numeric"
            value={form.supplier_phone}
            onChange={(event) => update("supplier_phone", event.target.value)}
            placeholder="9876543210"
          />
          <span className="help">We send the order here on WhatsApp.</span>
        </div>

        {error ? <p className="err">{error}</p> : null}

        <button className="btn block cta" type="submit" disabled={busy}>
          {busy ? "Saving…" : "Next: photo your shelf"}
        </button>
      </form>
    </AppShell>
  );
}
