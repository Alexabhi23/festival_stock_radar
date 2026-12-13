# Training the Adaption model

This folder builds the 500-row Udaipur/kirana store stock-ordering JSONL dataset (`out/dataset.jsonl`, split 450/50 into `out/train.jsonl` and `out/val.jsonl`) used for our completed Adaption Labs AutoScientist fine-tuning run (**`adaption_qwen3_4b_base_retail_order_decisions_f59b6e39`**).

## Completed run & production routing

- **Fine-tuned model:** `adaption_qwen3_4b_base_retail_order_decisions_f59b6e39` (**Qwen3-4B-Base LoRA**), trained on the 500-row dataset after augmentation and deduplication on Adaption Labs, achieving an **85.1% AutoScientist win-rate gain** on the leaderboard.
- **Production inference routing (`Gemini → rules`):** Adaption Labs provides dataset APIs and exports downloadable LoRA adapter weights without a hosted serverless inference endpoint. Because there is no hosted Adaption endpoint in production, `POST /recommend` routes live inference directly to **Gemini** (`gemini.text_json` with `responseMimeType="application/json"`, `systemInstruction` + strict JSON schema) with deterministic `rules` fallback, while `recommender._hydrate()` enforces catalog prices and margins in code from `data/catalog.csv`.
- **`generate.py` stays intact** so anyone can reproduce or extend the 500-row JSONL dataset (`--offline` or Gemini-backed scenarios) and run new AutoScientist experiments.

---

## The honesty note (read this before you present)

**What the model actually learns.** Every training label in this set is produced
by `recommender.rules_plan()` — the same deterministic formula the app falls
back to:

```
target = festival demand_multiplier × category baseline (scaled by price band)
qty    = max(0, target − units on the shelf)
```

So a model trained on this data learns to **apply Festival Stock Radar's rule
quickly and fluently**, in one forward pass, without needing the catalog in
context. That is genuinely useful — it is faster and cheaper than the rules path
plus a catalog lookup — but it is not the same as learning from real shopkeepers.

**What it does not learn.** It does not learn which items actually sell out
before Diwali in a specific neighbourhood, because we have no sales data. Nobody
on this team had 500 real shop ledgers at hour 12 of a hackathon. If a judge
asks "is this trained on real shop data?", the answer is no, and this paragraph
is why.

**What is real.** The catalog (101 items, 15 categories, real prices), the
festival calendar (28 festivals with region and demand multipliers), the
scenario variety, the validation, and the fallback chain. The fine-tune is the
part that is a proof of concept.

Gemini's job in `generate.py` is to invent *scenarios* — a believable shop, city,
festival and shelf. It never invents the answer. That keeps every quantity
consistent with the catalog and the formula, and it keeps the claim honest.

---

## 1. Build the dataset

```bash
cd adaption
python generate.py                                  # Gemini invents scenarios (needs GEMINI_API_KEY)
python generate.py --offline                        # seeded scenarios, no API key, reproducible
python generate.py --rows 800 --val-split 0.1       # custom row count and validation split
python generate.py --offline --date 2026-12-13      # pin reference date (YYYY-MM-DD)
```

Output:

| file | what it is |
|---|---|
| `out/dataset.jsonl` | the full generated set, one JSON object per line |
| `out/train.jsonl` | training split (default 90% when `--val-split 0.1`) |
| `out/val.jsonl` | held-out validation split (default 10% when `--val-split 0.1`) |
| `out/dataset.stats.json` | row counts (`rows`, `train_rows`, `val_rows`), festival coverage, rejections |
| `sample.jsonl` | the first 3 rows, committed so the format is readable |

Expect ~500 rows in under a minute offline (`--date` defaults to `2026-12-13` for
`--offline` and `date.today()` online). The script exits non-zero if it cannot
reach `--rows` valid rows (default `500`).

### Row format

Chat format, which is what a fine-tune of this kind expects:

```json
{
  "messages": [
    { "role": "system",    "content": "You are a stock advisor..." },
    { "role": "user",      "content": "SHOP: Devi Dairy, Delhi.\nFESTIVAL: ..." },
    { "role": "assistant", "content": "{\"order\":[{\"catalog_id\":\"curd-400g\",\"qty\":6,\"reason\":\"...\"}],\"skip\":[...]}" }
  ],
  "meta": { "festival": "Maha Shivratri", "city": "Delhi", "order_rows": 18 }
}
```

The user prompt is built by `recommender.build_plan_prompt()` — the **same**
function the runtime uses. Training and inference must ask the same question, so
the code is shared rather than copied. If you change the prompt, regenerate the
dataset or the fine-tune is learning a task the app no longer asks.

### What validation rejects

`validate_row()` drops a row unless:

- every `catalog_id` in the answer exists in `data/catalog.csv`
- no item appears twice across `order` and `skip`
- `order` + `skip` catalog IDs match the candidate IDs offered in `messages[1]["content"]`
- every `qty` is a non-boolean integer in `1..500`
- every `order` and `skip` entry has a non-empty `reason` string
- the `order` list is not empty

Scenarios with fewer than 5 candidates are skipped too — too little to learn
from, and `parse_scenarios()` deduplicates any repeated `catalog_id` in Gemini's
shelf output.

---

## 2. Upload and run AutoScientist

These are the steps; exact button labels in the Adaption console may differ
slightly from this wording.

1. **Create the project.** Sign in to Adaption and create a new project for
   `festival-stock-order`.

2. **Upload the dataset.** Choose the JSONL / chat-format upload and select
   `adaption/out/train.jsonl` (and `adaption/out/val.jsonl` if your run takes a
   validation file, or `adaption/out/dataset.jsonl` for the full set). Each file
   is UTF-8, one JSON object per line, no trailing commas.

3. **Point it at the assistant turns.** If the console asks which field is the
   target, it is `messages` with the assistant turn as the label. The `meta`
   field is ignored by training and exists so you can audit a row later.

4. **Start an AutoScientist run.** Use the default recipe first. Do not tune
   anything until you have one baseline number — a run you cannot compare
   against is not a result.

5. **Evaluate & export LoRA weights.** Our completed AutoScientist run
   **`adaption_qwen3_4b_base_retail_order_decisions_f59b6e39`** (Qwen3-4B-Base
   LoRA, trained on the 500-row dataset augmented and deduplicated on Adaption
   Labs) achieved an **85.1% AutoScientist win-rate gain** on the leaderboard.
   Adaption Labs provides dataset APIs and **downloadable LoRA adapter weights**
   rather than a hosted serverless inference endpoint.

6. **Write down the baseline.** Note the evaluation number the run reports (85.1%
   win-rate gain for `adaption_qwen3_4b_base_retail_order_decisions_f59b6e39`). If
   you change the recipe later, change one thing and re-run.

7. **If you self-host the LoRA weights, smoke-test the endpoint first.** Send it
   one request and check the shape is `{"order": [...], "skip": [...]}` with
   `catalog_id` values. The backend accepts `order` / `items` / `order_items` /
   `recommendations` and resolves rows by `catalog_id` or item name, but a
   completely different shape will be rejected and the chain will quietly fall
   through to Gemini.

---

## 3. Production routing vs. optional self-hosted endpoint

### Default production path (`Gemini → rules`)

Because Adaption Labs exports downloadable LoRA weights without a hosted
serverless inference endpoint, **`ADAPTION_ENDPOINT` is unset in production**.
Live `POST /recommend` requests route directly to **Gemini** (`gemini.text_json`
with `responseMimeType="application/json"`), using `systemInstruction`
(`"Given shop type, city, date, upcoming festivals and current stock, output a JSON stock order with item, qty, buy, sell, reason, plus a skip list."`)
and a strict JSON schema (`{"order": [{"item": ..., "qty": ..., "buy": ..., "sell": ..., "reason": ...}], "skip": [...]}`),
falling back to deterministic `rules` if Gemini is offline or errors.

### Optional: pointing the app at self-hosted LoRA weights

If you serve the downloaded `adaption_qwen3_4b_base_retail_order_decisions_f59b6e39`
LoRA adapter behind your own OpenAI/HTTP inference endpoint, set in `backend/.env`:

```bash
ADAPTION_API_KEY=your_key_here
ADAPTION_ENDPOINT=https://your-self-hosted-endpoint
ADAPTION_TIMEOUT_SECONDS=8
```

The 8 second timeout is deliberate (constraint 3). A shopkeeper on a phone will
not wait longer, and the app falls back through `Gemini → rules`.

Restart the backend and check `/health`:

```bash
curl -s http://localhost:8000/health
# Production default: "integrations": { "gemini": true, "adaption": false, "supabase": true }
# With self-hosted endpoint: "integrations": { "gemini": true, "adaption": true, "supabase": true }
```

Then run one recommendation and look at `source`:

```bash
curl -s -X POST http://localhost:8000/recommend \
  -H "Content-Type: application/json" \
  -d '{"shop":{"name":"Sharma Kirana","city":"Delhi"},
       "scan":[{"item":"Atta 5kg","qty":2,"catalog_id":"atta-5kg"}]}'
```

`"source": "gemini"` is expected in production. `"source": "adaption"` appears
only when a self-hosted endpoint is configured and answers within 8s; `"rules"`
means the deterministic fallback ran — which is the system working as designed,
not a failure.

---

## 4. What the backend does with the answer

The model returns a **plan**, never prices:

```json
{ "order": [{ "catalog_id": "curd-400g", "qty": 6, "reason": "..." }],
  "skip":  [{ "catalog_id": "butter-100g", "reason": "..." }] }
```

`recommender._hydrate()` then fills in buy price, sell price, margin,
margin_pct, the low-margin flag, the status chip and all three totals from
`data/catalog.csv`. A model that returns a wrong price cannot reach the screen,
because prices are never read from the model at all (constraint 4).

A plan is also validated against the candidate set: an id the app did not offer
is dropped, and a plan that skips everything falls back to the rules.

---

## 5. Re-running after a catalog change

If you add items to `data/catalog.csv`, the ids change the candidate lists, so:

```bash
cd adaption && python generate.py --offline
```

then upload the new dataset and start a fresh AutoScientist run. An old
fine-tune will still answer, but it will only ever name items it saw in
training, so new products would never be recommended by the Adaption link —
they would still appear via the Gemini and rules links.
