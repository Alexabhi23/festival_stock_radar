"use client";

import { useEffect } from "react";
import { useRouter } from "next/navigation";

import { planStore, session, shopStore } from "@/lib/session";

/**
 * Entry point. Sends you to wherever you left off, so a returning shopkeeper
 * does not have to walk through login and the shop form again.
 */
export default function HomePage() {
  const router = useRouter();

  useEffect(() => {
    if (!session.get()) {
      router.replace("/login");
      return;
    }
    if (!shopStore.get()) {
      router.replace("/shop");
      return;
    }
    if (planStore.get()) {
      router.replace("/order");
      return;
    }
    router.replace("/scan");
  }, [router]);

  return (
    <main className="app">
      <div className="box">
        <p className="muted">Opening Festival Stock Radar…</p>
      </div>
    </main>
  );
}
