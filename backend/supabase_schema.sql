-- ============================================================================
-- Festival Stock Radar — Supabase schema
-- ============================================================================
-- Run this ONCE in the Supabase dashboard: SQL Editor -> New query -> paste -> Run.
-- It is idempotent, so re-running it is safe.
--
-- What this file sets up
--   1. Six tables from the State Schema: shops, catalog, festivals, scans,
--      orders, and the order-item shape (as a view over orders.items).
--   2. Row Level Security ENABLED on every table (constraint 9). A shopkeeper
--      can only ever read or write their own rows.
--   3. Storage bucket `shelves` for shelf photos, private, one folder per user.
--   4. updated_at triggers and the indexes the app actually queries.
--
-- Two dashboard settings this SQL cannot do for you (Auth -> Providers):
--   * Email:  enable "Email" provider. Turn OFF "Confirm email" for the demo so
--             a new account can log in immediately.
--   * Phone:  enable "Phone" provider and add an SMS provider (Twilio etc.) if
--             you want the phone path. Email alone is enough for the demo.
-- ============================================================================

create extension if not exists "pgcrypto";

-- ============================================================================
-- 1. shops
-- ============================================================================
create table if not exists public.shops (
  id             uuid primary key default gen_random_uuid(),
  user_id        uuid not null references auth.users (id) on delete cascade,
  name           text not null check (char_length(btrim(name)) between 1 and 120),
  type           text not null default 'kirana',
  city           text not null default '',
  supplier_name  text not null default '',
  supplier_phone text not null default '',
  created_at     timestamptz not null default now(),
  updated_at     timestamptz not null default now()
);

-- One shop per account keeps the demo flow linear: login -> your shop.
-- Drop this index if you ever want multi-shop owners.
create unique index if not exists shops_one_per_user_idx on public.shops (user_id);

alter table public.shops enable row level security;

drop policy if exists "shops select own" on public.shops;
create policy "shops select own" on public.shops
  for select to authenticated
  using (user_id = auth.uid());

drop policy if exists "shops insert own" on public.shops;
create policy "shops insert own" on public.shops
  for insert to authenticated
  with check (user_id = auth.uid());

drop policy if exists "shops update own" on public.shops;
create policy "shops update own" on public.shops
  for update to authenticated
  using (user_id = auth.uid())
  with check (user_id = auth.uid());

drop policy if exists "shops delete own" on public.shops;
create policy "shops delete own" on public.shops
  for delete to authenticated
  using (user_id = auth.uid());

-- ============================================================================
-- 2. catalog — shared reference data, seeded from data/catalog.csv
-- ============================================================================
create table if not exists public.catalog (
  -- stable slug from the CSV (e.g. "atta-wheat-flour"), so reseeding is idempotent
  id         text primary key,
  name       text not null,
  category   text not null,
  aliases    text[] not null default '{}',
  mrp        numeric(10, 2) not null check (mrp >= 0),
  est_buy    numeric(10, 2) not null check (est_buy >= 0),
  created_at timestamptz not null default now()
);

create index if not exists catalog_category_idx on public.catalog (category);

alter table public.catalog enable row level security;

-- Prices are public shop information, so anyone signed in may read them.
drop policy if exists "catalog read" on public.catalog;
create policy "catalog read" on public.catalog
  for select to anon, authenticated
  using (true);

-- No insert/update/delete policy on purpose: only the service role
-- (backend/seed.py) can change prices, and the service role bypasses RLS.

-- ============================================================================
-- 3. festivals
-- ============================================================================
create table if not exists public.festivals (
  id                uuid primary key default gen_random_uuid(),
  name              text not null,
  date              date not null,
  region            text not null default 'All India',
  categories        text[] not null default '{}',
  demand_multiplier numeric(4, 2) not null default 1.00 check (demand_multiplier >= 1.00),
  created_at        timestamptz not null default now(),
  unique (name, date)
);

create index if not exists festivals_date_idx on public.festivals (date);

alter table public.festivals enable row level security;

drop policy if exists "festivals read" on public.festivals;
create policy "festivals read" on public.festivals
  for select to anon, authenticated
  using (true);

-- ============================================================================
-- 4. scans — one row per shelf photo
-- ============================================================================
create table if not exists public.scans (
  id         uuid primary key default gen_random_uuid(),
  shop_id    uuid not null references public.shops (id) on delete cascade,
  -- denormalised on purpose: RLS stays a single-column comparison instead of a
  -- join on every request, and deleting a user takes their scans with them.
  user_id    uuid not null references auth.users (id) on delete cascade,
  image_url  text,
  detected   jsonb not null default '[]'::jsonb,
  source     text not null default 'gemini'
             check (source in ('adaption', 'gemini', 'rules', 'demo_cache', 'catalog')),
  created_at timestamptz not null default now()
);

create index if not exists scans_shop_id_idx on public.scans (shop_id, created_at desc);
create index if not exists scans_user_id_idx on public.scans (user_id, created_at desc);

alter table public.scans drop constraint if exists scans_source_check;
alter table public.scans
  add constraint scans_source_check
  check (source in ('adaption', 'gemini', 'rules', 'demo_cache', 'catalog'));

alter table public.scans enable row level security;

drop policy if exists "scans select own" on public.scans;
create policy "scans select own" on public.scans
  for select to authenticated
  using (user_id = auth.uid());

drop policy if exists "scans insert own" on public.scans;
create policy "scans insert own" on public.scans
  for insert to authenticated
  with check (
    user_id = auth.uid()
    and exists (
      select 1 from public.shops s
      where s.id = scans.shop_id and s.user_id = auth.uid()
    )
  );

drop policy if exists "scans delete own" on public.scans;
create policy "scans delete own" on public.scans
  for delete to authenticated
  using (user_id = auth.uid());

-- ============================================================================
-- 5. orders
-- ============================================================================
create table if not exists public.orders (
  id          uuid primary key default gen_random_uuid(),
  shop_id     uuid not null references public.shops (id) on delete cascade,
  user_id     uuid not null references auth.users (id) on delete cascade,

  -- Each element has the order-item shape from the State Schema:
  --   { item, qty, buy, sell, margin, margin_pct, status, reason, ... }
  -- Query it through the public.order_items view below.
  items       jsonb not null default '[]'::jsonb,

  -- Money. Written by the backend after recomputing from the edited table
  -- (constraint 4: never by a model).
  total_buy   numeric(12, 2) not null default 0 check (total_buy >= 0),
  exp_revenue numeric(12, 2) not null default 0 check (exp_revenue >= 0),
  -- Profit can never disagree with revenue minus cost, because Postgres does
  -- the subtraction. A generated column cannot be written by a client at all.
  exp_profit  numeric(12, 2) generated always as (exp_revenue - total_buy) stored,

  status      text not null default 'draft'
              check (status in ('draft', 'sent', 'received', 'cancelled')),
  festival    text,
  source      text not null default 'rules'
              check (source in ('adaption', 'gemini', 'rules', 'demo_cache', 'catalog')),
  created_at  timestamptz not null default now(),
  updated_at  timestamptz not null default now()
);

create index if not exists orders_shop_id_idx on public.orders (shop_id, created_at desc);
create index if not exists orders_user_id_idx on public.orders (user_id, created_at desc);

alter table public.orders drop constraint if exists orders_status_check;
alter table public.orders
  add constraint orders_status_check
  check (status in ('draft', 'sent', 'received', 'cancelled'));

alter table public.orders drop constraint if exists orders_source_check;
alter table public.orders
  add constraint orders_source_check
  check (source in ('adaption', 'gemini', 'rules', 'demo_cache', 'catalog'));

alter table public.orders enable row level security;

drop policy if exists "orders select own" on public.orders;
create policy "orders select own" on public.orders
  for select to authenticated
  using (user_id = auth.uid());

drop policy if exists "orders insert own" on public.orders;
create policy "orders insert own" on public.orders
  for insert to authenticated
  with check (
    user_id = auth.uid()
    and exists (
      select 1 from public.shops s
      where s.id = orders.shop_id and s.user_id = auth.uid()
    )
  );

drop policy if exists "orders update own" on public.orders;
create policy "orders update own" on public.orders
  for update to authenticated
  using (user_id = auth.uid())
  with check (
    user_id = auth.uid()
    and exists (
      select 1 from public.shops s
      where s.id = orders.shop_id and s.user_id = auth.uid()
    )
  );

drop policy if exists "orders delete own" on public.orders;
create policy "orders delete own" on public.orders
  for delete to authenticated
  using (user_id = auth.uid());

-- ============================================================================
-- 6. order items — the State Schema's "order item" entity
-- ============================================================================
-- orders.items is the source of truth (one jsonb write, no chance of the rows
-- drifting from the order). This view unpacks it so the fields are queryable
-- with exactly the names in the State Schema.
--
-- security_invoker keeps RLS honest: the view runs as the caller, so a
-- shopkeeper still only sees their own orders through it.
drop view if exists public.order_items;
create view public.order_items
with (security_invoker = true) as
select
  o.id                                                      as order_id,
  o.shop_id,
  o.user_id,
  o.created_at,
  elem ->> 'item'                                           as item,
  elem ->> 'catalog_id'                                     as catalog_id,
  elem ->> 'category'                                       as category,
  coalesce((elem ->> 'qty')::int, 0)                        as qty,
  coalesce((elem ->> 'buy')::numeric, 0)                    as buy,
  coalesce((elem ->> 'sell')::numeric, 0)                   as sell,
  coalesce((elem ->> 'margin')::numeric, 0)                 as margin,
  coalesce((elem ->> 'margin_pct')::numeric, 0)             as margin_pct,
  coalesce(elem ->> 'status', 'Low')                        as status,
  coalesce(elem ->> 'reason', '')                           as reason,
  coalesce((elem ->> 'have')::int, 0)                       as have,
  coalesce((elem ->> 'target')::int, 0)                     as target,
  coalesce((elem ->> 'estimate')::boolean, true)            as estimate,
  coalesce((elem ->> 'low_margin')::boolean, false)         as low_margin
from public.orders o
-- explicit column alias: for a set-returning function the bare alias would name
-- the column too, and `elem` reads better than `item.value`.
cross join lateral jsonb_array_elements(o.items) as t (elem);

grant select on public.order_items to authenticated;

-- ============================================================================
-- 7. updated_at triggers
-- ============================================================================
create or replace function public.touch_updated_at()
returns trigger
language plpgsql
set search_path = ''
as $$
begin
  new.updated_at := now();
  return new;
end;
$$;

drop trigger if exists shops_touch_updated_at on public.shops;
create trigger shops_touch_updated_at
  before update on public.shops
  for each row execute function public.touch_updated_at();

drop trigger if exists orders_touch_updated_at on public.orders;
create trigger orders_touch_updated_at
  before update on public.orders
  for each row execute function public.touch_updated_at();

-- ============================================================================
-- 8. Storage bucket: shelves
-- ============================================================================
-- Private bucket. Path convention: {user_id}/{timestamp}.jpg
-- The backend uploads with the service role and hands back a signed URL, so a
-- shop photo is never world-readable.
insert into storage.buckets (id, name, public)
values ('shelves', 'shelves', false)
on conflict (id) do nothing;

drop policy if exists "shelves read own" on storage.objects;
create policy "shelves read own" on storage.objects
  for select to authenticated
  using (
    bucket_id = 'shelves'
    and (storage.foldername(name))[1] = auth.uid()::text
  );

drop policy if exists "shelves insert own" on storage.objects;
create policy "shelves insert own" on storage.objects
  for insert to authenticated
  with check (
    bucket_id = 'shelves'
    and (storage.foldername(name))[1] = auth.uid()::text
  );

drop policy if exists "shelves update own" on storage.objects;
create policy "shelves update own" on storage.objects
  for update to authenticated
  using (
    bucket_id = 'shelves'
    and (storage.foldername(name))[1] = auth.uid()::text
  )
  with check (
    bucket_id = 'shelves'
    and (storage.foldername(name))[1] = auth.uid()::text
  );

drop policy if exists "shelves delete own" on storage.objects;
create policy "shelves delete own" on storage.objects
  for delete to authenticated
  using (
    bucket_id = 'shelves'
    and (storage.foldername(name))[1] = auth.uid()::text
  );

-- ============================================================================
-- 9. Grants
-- ============================================================================
-- Supabase usually applies these by default. Being explicit costs nothing and
-- saves an hour of "why is my table empty" when default privileges differ.
grant usage on schema public to anon, authenticated;
grant select on public.catalog, public.festivals to anon, authenticated;
grant select, insert, update, delete on public.shops, public.scans, public.orders
  to authenticated;

-- ============================================================================
-- Done. Verify with:
--   select tablename, rowsecurity from pg_tables where schemaname = 'public';
-- Every row must show rowsecurity = true.
-- ============================================================================
