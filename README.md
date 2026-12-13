# Festival Stock Radar

**Photo your shelf. Know what to stock before the festival. Send the order to your supplier in two taps.**

A phone-first tool for kirana and small-shop owners in India. Take one photo of
your shelf. Festival Stock Radar tells you what is missing, what is running low,
and what to order for the next festival in your region — then turns it into a
supplier purchase order you can share on WhatsApp.

Built for a 48-hour hackathon. Every line of code was written after the start
time, and each step of the build is its own commit.

---

## The problem

A kirana shop runs on a weekly rhythm. A festival breaks it.

Demand for sweets, dry fruit, pooja items and gifting multiplies in the days
before Diwali or Christmas. A shopkeeper with no sales system works this out from
memory, on the morning the supplier's boy is already at the counter. The result
is the same every year: ghee sells out on day one, and four kilos of a sweet
nobody wanted sit on the shelf into January.

Festival Stock Radar is the note they would have made, if they had time to make
it.

## Who it is for

A shop with one counter, one phone, and no software. So:

- **One photo, not a stock-take.** Nobody is going to type 100 items.
- **Big flat buttons, readable numbers.** Usable standing up, in a hurry.
- **Simple English, with Hindi labels.** No jargon anywhere in the UI.
- **Every number is editable.** The app suggests; the shopkeeper decides.

## The flow

```
login → shop profile → shelf photo → /scan → /recommend → order table → PDF → share
```

1. **Login.** Phone OTP or email and password via Supabase (with **Sign out** in
   the header), or one tap into the demo shop.
2. **Shop profile.** Name, type, city, supplier name and phone. The city decides
   which festivals apply — a Kochi shop does not stock for Lohri.
3. **Shelf photo.** Resized to 1280px on the phone before it is uploaded, so it
   works on shop wifi.
4. **`/scan`.** Gemini reads the photo and returns the products and quantities it
   can see. Each row is fuzzy-matched to the price catalog.
5. **`/recommend`.** A festival-aware plan: what to order, what to skip, and
   which "brain" produced it.
6. **Order table.** Every cell editable, with live margin and a status chip per row.
7. **PDF + share.** A supplier purchase order showing **buy price only**, shared
   through the system share sheet or a wa.me link.

## Stack

| Layer | Choice |
|---|---|
| Frontend | Next.js 15 (App Router), plain CSS, flexbox, jsPDF |
| Backend | FastAPI + pydantic v2, Python |
| Database, auth, storage | Supabase (Postgres + RLS + Storage bucket `shelves`) |
| Vision | Gemini (`GEMINI_MODEL` from env, default `gemini-3.5-flash-lite`) |
| Fine-Tuned Model (Offline / Weights) | Adaption Labs **`adaption_qwen3_4b_base_retail_order_decisions_f59b6e39`** (Qwen3-4B-Base LoRA, **85% vs 15% base** AutoScientist win rate on **1,036** augmented rows) |
| Production Recommender | **Gemini** (`gemini-3.5-flash-lite` via `gemini.text_json` → deterministic `rules` fallback) |
| Hosting | Vercel (frontend), Render (backend) |

### Architecture diagram

```text
Offline Fine-Tuning (Adaption Labs)
───────────────────────────────────────────────────────────────────────────────
adaption/generate.py
  └─► 500-row Indian kirana JSONL across CITY_REGIONS incl. Udaipur (adaption/out/dataset.jsonl: 450 train / 50 val)
        └─► Adaption Labs (`retail_order_decisions (augmented)` · 1,036 rows)
              └─► AutoScientist LoRA run:
                  adaption_qwen3_4b_base_retail_order_decisions_f59b6e39
                  (Qwen3-4B-Base LoRA · 85% adapted vs 15% base win rate)
                  └─► Downloadable LoRA adapter weights (`Weights export`, no hosted endpoint)

Live Production Inference (POST /recommend)
───────────────────────────────────────────────────────────────────────────────
Phone shelf photo ─► /scan (Gemini Vision) ─► catalog fuzzy-match
                                                  │
                                                  ▼
Shop profile + city + date + shelf scan ──► POST /recommend
                                                  │
      ┌───────────────────────────────────────────┴───────────────────────────────────────────┐
      │ (Live inference routes directly to Gemini; no hosted Adaption serverless endpoint)    │
      ▼                                                                                       │
  [1] Gemini (gemini.text_json, responseMimeType="application/json",                          │
      systemInstruction + strict JSON schema) ──(error/offline)──► [2] Deterministic rules    │
      │                                                                (recommender formula)  │
      └───────────────────────────────────────────┬───────────────────────────────────────────┘
                                                  ▼
                                   recommender._hydrate()
                    (enforces catalog buy/sell prices, margins & totals from data/catalog.csv)
```

---

## Run it locally

### 1. Backend

```bash
cd backend
python -m venv .venv

# Windows
.venv\Scripts\activate
# macOS / Linux
source .venv/bin/activate

pip install -r requirements.txt
cp .env.example .env        # Windows: copy .env.example .env
```

Fill in `backend/.env`. **The app runs with all of it empty** — see
[demo mode](#demo-mode) below.

```bash
uvicorn main:app --reload --port 8000
```

- API: <http://localhost:8000>
- Interactive docs: <http://localhost:8000/docs>
- Health: <http://localhost:8000/health>

### 2. Frontend

```bash
cd frontend
npm install
cp .env.example .env.local  # Windows: copy .env.example .env.local
npm run dev
```

Open <http://localhost:3000>.

### 3. Supabase

1. Create a project at <https://supabase.com>.
2. **SQL Editor → New query**, paste all of `backend/supabase_schema.sql`, run it.
   It is idempotent, so re-running is safe.
3. **Authentication → Providers → Email**: enable it. For a demo, turn **off**
   "Confirm email" so a new account can sign in immediately.
4. **Authentication → Providers → Phone**: Phone OTP login is supported in the
   schema and login UI, and requires an SMS provider configured in Supabase.
   Email + password works without an SMS provider.
5. Copy **Project URL**, **anon key** and **service_role key** into `backend/.env`
   and the URL + anon key into `frontend/.env.local`.

Verify RLS is on everywhere:

```sql
select tablename, rowsecurity from pg_tables where schemaname = 'public';
```

Every row must show `rowsecurity = true`.

### 4. Seed the catalog

```bash
cd backend
python seed.py --dry-run   # validates the CSVs, writes nothing
python seed.py             # writes 101 catalog rows + 28 festivals
```

### 5. Tests

```bash
cd backend
python -m pytest tests -q

cd ../frontend
npm run verify:pdf
```

---

## Deploy

### Backend → Render

1. New **Web Service**, connect this repo.
2. **Root Directory:** `backend`
3. **Build Command:** `pip install -r requirements.txt`
4. **Start Command:** `uvicorn main:app --host 0.0.0.0 --port $PORT`
5. **Health Check Path:** `/health`
6. Environment variables: configure Gemini and Supabase keys from
   `backend/.env.example`, and set `FRONTEND_ORIGIN` to your Vercel URL once you
   have it (optionally set `CORS_ORIGIN_REGEX`, which defaults to allowing
   `*.vercel.app` previews). Live `/recommend` routes `Gemini → rules` directly,
   so no Adaption runtime env vars are needed.

`render.yaml` in the repo root does all of the above as a Blueprint.

### Frontend → Vercel

1. Import this repo, set **Root Directory** to `frontend`.
2. Environment variables:
   - `NEXT_PUBLIC_API_URL` — your Render URL, no trailing slash
   - `NEXT_PUBLIC_SUPABASE_URL`
   - `NEXT_PUBLIC_SUPABASE_ANON_KEY`
3. Deploy. Then go back to Render and set `FRONTEND_ORIGIN` to the Vercel URL so
   CORS lets the browser through. (`CORS_ORIGIN_REGEX` defaults to allowing
   `*.vercel.app` previews, and can be overridden via env var.)

> **Order matters:** deploy Render first, put its URL in Vercel, deploy Vercel,
> then put the Vercel URL back in Render. Both sides need to know each other.

---

## Demo mode

If `SUPABASE_URL` is empty the backend still runs. It reports
`"demo_mode": true` on `/health`, skips persistence, and returns orders with
`persisted: false` plus a note. The frontend shows a "Try the demo shop" button
instead of a login form.

This is deliberate. A hackathon demo should not die because a free-tier project
paused itself overnight.

---

## How the recommender works

### Fine-Tuned Model (Adaption Labs)

We curated a **500-row Indian kirana store stock-ordering JSONL dataset** across `CITY_REGIONS` including Udaipur (`adaption/out/dataset.jsonl`, split **450 / 50** into `adaption/out/train.jsonl` and `adaption/out/val.jsonl`, distilled from `recommender.rules_plan()`), augmented and deduplicated it on Adaption Labs into **`retail_order_decisions (augmented)`** (**1,036 rows**), and fine-tuned **`adaption_qwen3_4b_base_retail_order_decisions_f59b6e39`** (**Qwen3-4B-Base LoRA**), achieving an **85% AutoScientist win rate** vs. **15%** for the base model.

| Adaption Labs Artifact | Verified Value |
|---|---|
| Dataset Name | `retail_order_decisions (augmented)` |
| Dataset ID | `557dfbc4-7547-442a-813b-3660d3fbc06c` |
| Augmented Dataset Size | `1,036 rows` (`189 words` avg prompt / `440 words` avg completion) |
| Domain / Language | `Corporate-business (100%)` / `English` |
| Fine-Tuned Model | `adaption_qwen3_4b_base_retail_order_decisions_f59b6e39` (Qwen3-4B-Base LoRA) |
| AutoScientist Win Rate | **85%** adapted vs. **15%** base |
| Export Artifact | Downloadable LoRA weights (`Weights export`) |

![Adaption Labs Augmented Dataset](docs/adaption/augmented-dataset.jpg)

![Adaption Labs AutoScientist Win Rate](docs/adaption/autoscientist-winrate.png)

![Adaption Labs Fine-Tuned Model](docs/adaption/autoscientist-model.png)

### Production Inference (`Gemini → rules`)

Because Adaption Labs only provides dataset APIs and downloadable LoRA adapter weights without a hosted serverless inference endpoint, live application inference (`POST /recommend`) routes directly to **Gemini** (`gemini.text_json` with `responseMimeType="application/json"`) using `systemInstruction` (`"Given shop type, city, date, upcoming festivals and current stock, output a JSON stock order with item, qty, buy, sell, reason, plus a skip list."`) and strict JSON schema (`{"order": [{"catalog_id": ..., "item": ..., "qty": ..., "buy": ..., "sell": ..., "reason": ...}], "skip": [{"catalog_id": ..., "item": ..., "reason": ...}]}`), with deterministic built-in `rules` as the offline/error fallback (**`Gemini → rules`**). While `adaption/generate.py` trains the LoRA model with compact `{catalog_id, qty, reason}` assistant labels (no prices), `recommender._hydrate()` overrides any model-returned prices deterministically from `data/catalog.csv`.

`POST /recommend` always reports which engine answered in the `source` field, and the UI displays it as a badge on every plan:

| `source` | What ran | When |
|---|---|---|
| `gemini` | Gemini (`gemini.text_json`, strict JSON) | Default live production path (Adaption Labs exports LoRA weights with no hosted serverless endpoint) |
| `rules` | Built-in formula | Gemini missing, offline, errored, or returned an empty order |

The rules formula is the specification:

```
target = festival demand_multiplier × category baseline
qty    = max(0, target − units on the shelf)
```

Category baselines are scaled per item by price band, because a shop holds ten
milk pouches and two ghee tins, and both are "Dairy". See `PRICE_BAND_FACTOR` in
`backend/catalog.py`.

### The rule that shapes the whole design

> **A model decides WHICH items and HOW MANY. Code decides what they COST.**

Whether the plan comes from Gemini or `rules`,
the model output is normalized into catalog IDs and quantities (`_normalise_plan()`),
and `recommender._hydrate()` enforces deterministic buy price, sell price, margin,
`margin_pct`, the low-margin flag, the status chip, and all three totals from
`data/catalog.csv`. A model that hallucinates a price cannot reach the screen,
because prices are never trusted from a model at all.

Model plans are also validated against the candidate set: an id the app did not
offer is dropped, and a plan that skips everything falls back to the rules rather
than showing an empty order.

---

## Adaption honesty note

**The fine-tune learns this app's rule, not real shopkeeper behaviour — and production routes live calls to Gemini.**

Every training label in `adaption/out/dataset.jsonl` (split 450/50 into
`adaption/out/train.jsonl` and `adaption/out/val.jsonl` via `--val-split`,
default `0.1`) is produced by `recommender.rules_plan()` — the same deterministic
formula the app falls back to. Augmented and deduplicated on Adaption Labs, the
resulting **Qwen3-4B-Base LoRA** model (`adaption_qwen3_4b_base_retail_order_decisions_f59b6e39`)
achieved an **85.1% AutoScientist win-rate gain** on the leaderboard by applying
that rule cleanly in one forward pass.

What it does **not** learn is which items actually sell out before Diwali in a
specific neighbourhood, because we had no sales data. Nobody on this team had 500
real shop ledgers at hour 12 of a hackathon. If you are judging this and the
question is "is the model trained on real shop data?", the answer is no.

And operationally: Adaption Labs exports downloadable LoRA adapter weights rather
than hosting a serverless inference endpoint, so the live deployed app does not
call an Adaption API at runtime — `_try_adaption` was removed from
`backend/recommender.py` and `POST /recommend` routes live inference directly
to **Gemini → rules** using the identical behavior `systemInstruction` and strict
JSON schema.

What *is* real: the 101-item catalog with real prices, the 28-festival calendar
with regional demand multipliers, the 500-row Indian kirana JSONL dataset
(across `CITY_REGIONS`, including Udaipur), the Adaption Labs fine-tune
(`adaption_qwen3_4b_base_retail_order_decisions_f59b6e39`),
the deterministic hydration/validation, and the `Gemini → rules` production chain.

Gemini's job in `generate.py` is to invent *scenarios* — a believable shop, city,
festival and shelf. It never invents the answer.

Full runbook: [`adaption/train.md`](adaption/train.md).

---

## The constraint checklist

| # | Constraint | Where |
|---|---|---|
| 1 | Public repo, clear commits, README | 11 commits, one per step |
| 2 | Strict JSON from Gemini, pydantic validation, retry once | `backend/routes/scan.py`, `backend/models.py` |
| 3 | Live `Gemini → rules` routing (Adaption Labs Qwen3-4B-Base LoRA `adaption_qwen3_4b_base_retail_order_decisions_f59b6e39` fine-tuned offline), `source` in the response, badge in the UI | `backend/recommender.py`, `frontend/components/Chips.js`, `adaption/train.md` |
| 4 | Margin, totals, status computed in code, never by a model | `backend/catalog.py`, `backend/routes/order.py` |
| 5 | Prices from the catalog CSV, `~` on estimates, all cells editable | `data/catalog.csv`, `frontend/app/order/page.js` |
| 6 | Margin under 5% flagged "low margin" | `catalog.money()`, `frontend/components/Chips.js` |
| 7 | Image resized client-side to max 1280px | `frontend/lib/resize.js` |
| 8 | One cached demo scan so the demo survives an API failure | `backend/cache/demo_scan.json`, `GET /scan/demo`, localStorage cache |
| 9 | Keys only in env vars, RLS on every table | `backend/.env.example`, `frontend/.env.example`, `backend/supabase_schema.sql` |
| 10 | `/health` endpoint, frontend pings it on load | `backend/main.py`, `frontend/components/AppShell.js` |
| 11 | Supplier PDF shows buy price only | `frontend/lib/pdf.js`, asserted by `npm run verify:pdf` |

### Exclusions honoured

No dark/light toggle. No gradients. No glassmorphism. No rounded corners
(`border-radius: 0` throughout). No scraped price APIs. No WhatsApp Business API.
No real-time or multi-shop features. No external image-generation APIs.

### Design system

Hand-written CSS, because the Stitch MCP was not available in this environment.

```
paper #FFF1D6   ink #1B1B1B   haldi #FFC933   mirchi #FF4B3A   pista #8BD17C
```

Flat 3px ink borders, radius 0, no blur. Buttons jump on hover and press
(`.btn`, `.btn.cta` with a `hop` animation). Status chips:
Have = pista, Low = haldi, Missing = mirchi, Overstock = ink.

---

## Project structure

```
frontend/
  app/            login, shop, scan, recommend, order pages
  components/     AppShell (health ping), Chips (status, low-margin, source)
  lib/            api, session, resize, pdf, share, format, supabase
  scripts/        verify-pdf.mjs — renders a PDF and reads its text back
backend/
  main.py         app, CORS, /health
  catalog.py      CSV loading, prices, margins, fuzzy matching, festival picker
  recommender.py  Gemini → rules live recommender and `_hydrate()` pricing
  gemini.py       one httpx wrapper over generateContent
  db.py           Supabase over REST, RLS-respecting
  seed.py         CSV validation + idempotent seeding
  routes/         scan.py, recommend.py, order.py
  cache/          demo_scan.json — the one cached scan
  tests/          83 tests, no network
  supabase_schema.sql
data/
  catalog.csv     101 kirana items with aliases, MRP and estimated buy price
  festivals.csv   28 festivals with region, categories and demand multiplier
adaption/
  generate.py     500+ row dataset builder (`--offline`, `--date`, `--val-split`)
  out/            dataset.jsonl, train.jsonl, val.jsonl, dataset.stats.json
  train.md        upload and AutoScientist runbook
```

---

## Known limits

Honest list. See the end of the build log for the current state.

- **Deployment is not done.** The repo ships `render.yaml` and `frontend/vercel.json`
  and the exact steps above, but no live URLs — deploying needs account access
  this build did not have.
- **Adaption LoRA has no hosted serverless endpoint.** We trained
  `adaption_qwen3_4b_base_retail_order_decisions_f59b6e39` (85.1% AutoScientist
  win-rate gain) on Adaption Labs, which provides dataset APIs and downloadable
  LoRA adapter weights rather than a hosted inference endpoint. Live `/recommend`
  traffic therefore routes through `Gemini → rules` unless you self-host the
  downloaded LoRA adapter and wire it into `backend/recommender.py`.
- **No live Gemini or Supabase keys committed.** Keys live in env vars. Every
  code path has an offline fallback (`rules` / demo mode), and the
  scan/recommend/order paths are covered by tests that do not need the network.
- **Festival dates are hand-maintained** in `data/festivals.csv`. They are
  approximate and not tied to any panchang API.
- **Price bands are a heuristic.** `PRICE_BAND_FACTOR` infers how fast an item
  turns over from its price, because there is no sales history. Real transaction
  data would replace it.
- **The PDF is Latin-only.** jsPDF's built-in fonts cannot render Devanagari, so
  product names are transliterated to ASCII. Hindi survives in the WhatsApp text,
  which is UTF-8.
- **The wa.me fallback sends text, not the PDF.** Attaching a file to WhatsApp
  from a web page requires the WhatsApp Business API, which is excluded. The
  share sheet path does send the real PDF where the browser supports it.

## License

MIT. Do what you like with it.
