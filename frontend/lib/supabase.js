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
        detectSessionInUrl: true,
      },
    });
  }
  return cached;
}

export async function getFreshAccessToken() {
  const supabase = getSupabase();
  if (!supabase) return null;
  try {
    const { data, error } = await supabase.auth.getSession();
    if (error || !data?.session?.access_token) return null;
    return data.session.access_token;
  } catch {
    return null;
  }
}

export function subscribeAuth(onSession) {
  const supabase = getSupabase();
  if (!supabase) return () => {};

  supabase.auth
    .getSession()
    .then(({ data }) => {
      onSession(data?.session || null, "INITIAL_SESSION");
    })
    .catch(() => {});

  const { data } = supabase.auth.onAuthStateChange((event, supaSession) => {
    onSession(supaSession || null, event);
  });

  return () => {
    data?.subscription?.unsubscribe();
  };
}
