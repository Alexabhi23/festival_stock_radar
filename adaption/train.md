# Training the Adaption model

The recommender chain in this app is **Adaption → Gemini → rules**. This folder
builds the dataset that trains the first link.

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
python generate.py              # Gemini invents scenarios (needs GEMINI_API_KEY)
python generate.py --offline    # seeded scenarios, no API key, reproducible
python generate.py --rows 800   # more rows
```

Output:

| file | what it is |
|---|---|
| `out/dataset.jsonl` | the training set, one JSON object per line |
| `out/dataset.stats.json` | row count, festival coverage, rejections |
| `sample.jsonl` | the first 3 rows, committed so the format is readable |

Expect ~500 rows in under a minute offline. The script exits non-zero if it
cannot reach 500 valid rows.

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
- every `qty` is an integer in `1..500`
- the `order` list is not empty

Scenarios with fewer than 5 candidates are skipped too — too little to learn
from.

---

## 2. Upload and run AutoScientist

These are the steps; exact button labels in the Adaption console may differ
slightly from this wording.

1. **Create the project.** Sign in to Adaption and create a new project for
   `festival-stock-order`.

2. **Upload the dataset.** Choose the JSONL / chat-format upload and select
   `adaption/out/dataset.jsonl`. The file is UTF-8, one JSON object per line, no
   trailing commas, ~500 rows.

3. **Point it at the assistant turns.** If the console asks which field is the
   target, it is `messages` with the assistant turn as the label. The `meta`
   field is ignored by training and exists so you can audit a row later.

4. **Start an AutoScientist run.** Use the default recipe first. Do not tune
   anything until you have one baseline number — a run you cannot compare
   against is not a result.

5. **Wait for the endpoint.** When the run finishes, Adaption gives you:
   - an **endpoint URL**
   - an **API key**

6. **Write down the baseline.** Note the evaluation number the run reports. If
   you change the recipe later, change one thing and re-run.

7. **Smoke-test the endpoint before touching the app.** Send it one request and
   check the shape is `{"order": [...], "skip": [...]}` with `catalog_id` values.
   The backend accepts `order` / `items` / `order_items` / `recommendations` and
   resolves rows by `catalog_id` or item name, but a completely different shape
   will be rejected and the chain will quietly fall through to Gemini.

---

## 3. Point the app at it

In `backend/.env`:

```bash
ADAPTION_API_KEY=your_key_here
ADAPTION_ENDPOINT=https://your-endpoint-from-adaption
ADAPTION_TIMEOUT_SECONDS=8
```

The 8 second timeout is deliberate (constraint 3). A shopkeeper on a phone will
not wait longer, and the chain has two more links behind it.

Restart the backend and check `/health`:

```bash
curl -s http://localhost:8000/health
# "integrations": { "gemini": true, "adaption": true, "supabase": true }
```

Then run one recommendation and look at `source`:

```bash
curl -s -X POST http://localhost:8000/recommend \
  -H "Content-Type: application/json" \
  -d '{"shop":{"name":"Sharma Kirana","city":"Delhi"},
       "scan":[{"item":"Atta 5kg","qty":2,"catalog_id":"atta-5kg"}]}'
```

`"source": "adaption"` means the trained model answered. `"gemini"` means it
timed out or errored and the fallback caught it — which is the system working as
designed, not a failure.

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
