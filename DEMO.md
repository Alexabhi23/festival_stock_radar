# Demo script

Three minutes, one phone, one story. Read the **Pre-flight** section five minutes
before you present, not during.

---

## Pre-flight (5 minutes before)

- [ ] Backend awake: open `<RENDER_URL>/health` in a tab and leave it open. Render's
      free tier sleeps; this wakes it.
- [ ] Frontend open on the phone you will present from, at `<VERCEL_URL>/login`.
- [ ] The little chip in the top right says **ready**. If it says **waking…**, wait.
      If it says **offline · retry**, tap it once.
- [ ] Supabase seeded: `<RENDER_URL>/health` shows `"catalog_items": 101`.
- [ ] Screen brightness up. Notification banners off.
- [ ] If you are on desktop: Chrome, window narrowed to phone width (~420px) so
      the layout is what judges expect. The Web Share sheet works better in
      Chrome than in Safari on macOS.

**Have a fallback ready.** The demo shelf needs no camera, no Gemini and no
network to the vision API. If the live scan misbehaves, tap
**"Try a demo shelf instead · डेमो अलमारी देखें"** and keep talking. Nobody notices.

---

## The 3-minute script

### 0:00 — The problem (20s, no screen yet)

> "Every kirana shop in India runs on a weekly rhythm. A festival breaks it.
> Demand for sweets and dry fruit triples. The shopkeeper works out what to
> order from memory, on the morning the supplier is already at the counter.
>
> Same result every year: ghee sells out on day one, and four kilos of a sweet
> nobody wanted sit on the shelf until January."

### 0:20 — Login (15s)

Open `/login`. Point at the health chip.

> "That chip is a health check. The backend sleeps on a free tier, so we wake it
> before the shopkeeper taps anything."

Tap **"Try the demo shop · डेमो दुकान →"**.

> "No signup for a demo. In production this supports Phone OTP or email and
> password on Supabase, with a Sign out button in the header."

### 0:35 — Shop profile (20s)

`/shop`. Type the shop name, set **City: Delhi**.

> "One field matters here: the city. Festivals are regional. A shop in Kochi
> does not stock for Lohri, and we should not pretend it does."

Tap **Next: photo your shelf · अलमारी फोटो लें**.

### 0:55 — The scan (35s)

`/scan`. Tap **Take / Pick photo · फोटो चुनें** (or **Try a demo shelf instead · डेमो अलमारी देखें**).

> "One photo. Not a stock-take — nobody is typing a hundred items."

After it loads, point at the resize line:

> "This was resized to 1280 pixels on the phone before upload. Shop wifi is bad
> and a 6-megabyte photo is how you lose a shopkeeper's patience."

Point at the rows:

> "Gemini read the shelf. Each row is fuzzy-matched to our price catalog, and
> this number is the match confidence. Anything it could not match goes down
> here as *not in your list* — we would rather show nothing than a wrong price."

### 1:30 — The plan (40s)

Tap **What should I order? · प्लान देखें**.

`/recommend`. Point at the badge first.

> "That badge is the honest part. It says which brain answered in our live
> **`Gemini → rules`** chain: **Gemini** or our built-in **Rules** fallback.
> Live requests go to Gemini with a strict JSON schema; if Gemini is offline
> or unavailable, it falls back deterministically to the rules formula."

Point at the festival card.

> "Christmas, twelve days away, 1.6× demand. It picked that from the date and
> the city."

Point at the numbers.

> "₹8,555 to buy. Sells for ₹9,836.85 (about ₹9,837). Profit ₹1,281.85 (about ₹1,282). Twenty-five items to order, four to skip."

Expand **items you do not need**.

> "This is the half that makes it trustworthy. It is not telling you to buy
> everything — it is telling you that you already have twelve packets of Maggi
> and three bottles of oil."

### 2:10 — The order table (30s)

Tap **Open order table → · ऑर्डर टेबल खोलें**.

> "Every cell is editable. Quantity, buy price, sell price. The tilde means
> 'this came from our catalog and it is an estimate' — type over it and the
> tilde disappears."

Change one quantity. Point at the margin column updating, and at the totals.

> "Margin is computed in code, never by a model. Same for the status chip and
> every total. The model only ever chooses *which items* and *how many*. It
> never touches a price."

Point at the milk row.

> "Milk, sugar and salt are flagged **low margin** — under five percent. A
> shopkeeper should know that before they order twenty kilos of sugar."

### 2:40 — PDF and share (20s)

Tap **Send to supplier · सप्लायर को भेजें**.

> "The system share sheet, with a real PDF attached."

Open the PDF, scroll it.

> "Buy price only. There is no sell price and no margin anywhere in this
> document — because if the supplier knew your retail price, you would have no
> negotiating position left."

Close on this:

> "One photo, forty seconds of work, and an order the supplier can actually
> read. That is the whole product."

---

## If something breaks

| Symptom | What it means | What to say / do |
|---|---|---|
| Health chip says **waking…** | Render cold start | Keep talking. It resolves in 20-50s. |
| Health chip says **offline · retry** | Backend down or wrong URL | Tap retry. If it stays offline, the demo shelf still renders from the phone's cache. |
| Scan shows "Live scan is unavailable" | Gemini missing, rate-limited, or failed twice | This is the designed fallback, not a crash. "Gemini did not answer, so it is showing a saved shelf. Everything after this is live." |
| Badge says **plan by: Rules** | Gemini missing, offline, or returned an empty order | "Gemini did not answer, so it fell through to our built-in festival formula. That is the `Gemini → rules` fallback doing its job." |
| Banner says **"Order saved."** with *"was not saved — no database is connected."* | No Supabase in this build (demo mode) | "Demo mode — it is not persisting to a cloud account, so it tells you honestly. The order and the PDF are real." |
| Share sheet does not appear | Desktop browser without file share | The PDF downloads and an **Open WhatsApp · WhatsApp खोलें** button appears with the order text already copied. |
| PDF looks wrong | — | Do not debug live. Tap **Download PDF · PDF** and keep moving; the table on screen is the demo. |

**Never debug on stage.** Every failure above has a designed path through it.
Take the path, say what happened in one sentence, and move on.

---

## Questions judges ask

**"Is the Adaption model trained on real shop data?"**
No. Every training label is generated by our own festival formula. The fine-tune
learns to apply that rule quickly; it does not learn what actually sells out in a
specific neighbourhood. We had no sales data. It is written down in the README
and in `adaption/train.md`.

**"Why `Gemini → rules` in production when you trained an Adaption model?"**
On Adaption Labs we fine-tuned **`adaption_qwen3_4b_base_retail_order_decisions_f59b6e39`**
(Qwen3-4B-Base LoRA) on our 500-row kirana dataset and got an **85.1%
AutoScientist win-rate gain**. However, Adaption Labs provides dataset APIs and
downloadable LoRA adapter weights rather than a hosted serverless inference
endpoint. So in live production, `POST /recommend` routes through **`Gemini → rules`**
(Gemini with `systemInstruction` + strict JSON schema, falling back to our
deterministic festival rules), and the badge on screen always reports honestly
which engine answered.

**"What stops the model from giving a wrong price?"**
It never gives a price. Models return catalog ids and quantities only. Prices,
margins and totals come from `data/catalog.csv` in code. A hallucinated ₹9 packet
of cashews cannot reach the screen.

**"What happens if the shelf photo is unreadable?"**
Nothing is invented. Rows that do not match the catalog go into "not in your
list" unpriced, and if nothing matches we say so and ask for a closer photo.

**"How would this make money?"**
It does not need to be a subscription. A distributor pays for a legible order
instead of a WhatsApp voice note, and the shopkeeper pays nothing.

**"What is next?"**
Real sales history would replace the price-band heuristic that currently guesses
how fast an item turns over. That is the one input that would turn the
recommender from a rule into advice.
