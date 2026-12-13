/**
 * Supabase browser client.
 *
 * Created lazily so a build with no env vars does not throw — the app then runs
 * in demo mode instead of failing to render. The anon key is public by design;
 * RLS is what protects the rows.
 */

import { createClient } from "@supabase/supabase-js";

const url = process.env.NEXT_PUBLIC_SUPABASE_URL;
const anonKey = process.env.NEXT_PUBLIC_SUPABASE_ANON_KEY;

let cached = null;

export function supabaseConfigured() {
  return Boolean(url && anonKey);
}

export function getSupabase() {
  if (!supabaseConfigured()) return null;
  if (!cached) {
    cached = createClient(url, anonKey, {
      auth: {
        persistSession: true,
        autoRefreshToken: true,
        detectSessionInUrl: false,
      },
    });
  }
  return cached;
}
