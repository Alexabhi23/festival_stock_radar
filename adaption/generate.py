"""
Build the Adaption training set: 500+ JSONL rows derived from /data.

    cd adaption
    python generate.py                 # Gemini invents scenarios, 500 rows
    python generate.py --rows 800
    python generate.py --offline       # no API key needed, seeded scenarios
    python generate.py --offline --date 2026-12-13 --val-split 0.1

WHAT GEMINI WRITES, AND WHAT IT DOES NOT
----------------------------------------
Gemini writes the *scenario*: a believable shop, a city, a festival, and what is
actually sitting on that shop's shelf. That is the part that needs world
knowledge and variety, and it is the part a person would otherwise have to type
by hand 500 times.

The *answer* — which items to order and how many — is computed by
`recommender.rules_plan()`, the same function the app falls back to. Quantities
are therefore always consistent with the catalog and with the festival formula.

That is a deliberate limit, and it is written down in train.md: a model trained
on this set learns to apply Festival Stock Radar's rule quickly and fluently. It
does not learn to out-think a shopkeeper, because we have no shopkeeper data to
learn from. Claiming otherwise would be the dishonest version of this file.

The prompt is built by `recommender.build_plan_prompt()`, the same builder the
runtime uses. A fine-tune is only useful if training and inference ask the same
question, so the code is shared rather than copied.
"""

from __future__ import annotations

import argparse
import json
import random
import sys
from dataclasses import dataclass
from datetime import date
from pathlib import Path

ADAPTION_DIR = Path(__file__).resolve().parent
REPO_ROOT = ADAPTION_DIR.parent
BACKEND_DIR = REPO_ROOT / "backend"

# The backend owns the catalog, the prices and the rules. Reuse it; never fork it.
sys.path.insert(0, str(BACKEND_DIR))

import catalog  # noqa: E402
import gemini  # noqa: E402
import recommender  # noqa: E402
from models import RecommendRequest, ScanLine, ShopProfile  # noqa: E402

# ---------------------------------------------------------------------------
# Knobs
# ---------------------------------------------------------------------------
TARGET_ROWS = 500
SEED = 7
BATCH_SIZE = 8
MAX_ATTEMPTS = 80
OUT_DIR = ADAPTION_DIR / "out"
OUT_FILE = OUT_DIR / "dataset.jsonl"
TRAIN_FILE = OUT_DIR / "train.jsonl"
VAL_FILE = OUT_DIR / "val.jsonl"

SHOP_TYPE_BY_NAME: dict[str, str] = {
    "Sharma Kirana": "Kirana",
    "Gupta General Store": "General store",
    "Patel Provision": "Kirana",
    "Nair Stores": "General store",
    "Reddy Kirana": "Kirana",
    "Singh Super Mart": "General store",
    "Devi Dairy": "Dairy",
    "Bose Store": "General store",
    "Iyer Grocery": "Kirana",
    "Khan Brothers": "General store",
    "Joshi Kirana": "Kirana",
    "Menon Stores": "General store",
}
SHOP_NAMES = list(SHOP_TYPE_BY_NAME.keys())
SUPPLIERS = [
    "Gupta Distributors", "Shah Wholesale", "Metro Suppliers", "Bansal Traders",
    "Sri Balaji Agencies", "Natarajan & Sons", "Ahuja Wholesale", "Kolkata Traders",
]
SHOP_TYPES = ["Kirana", "General store", "Dairy", "Sweet shop", "Medical", "Other"]

SYSTEM_PROMPT = (
    "You are a stock advisor for a small kirana shop in India. You answer with "
    "JSON only. You choose which catalog items to order and how many. You never "
    "state prices, margins or totals — the system computes those."
)


@dataclass
class Scenario:
    shop: ShopProfile
    festival: str
    today: date
    shelf: list[tuple[str, int]]  # (catalog_id, qty)


# ---------------------------------------------------------------------------
# Scenario generation
# ---------------------------------------------------------------------------
def offline_scenarios(
    count: int, rng: random.Random, today: date = date(2026, 12, 13)
) -> list[Scenario]:
    """
    Deterministic, seeded scenarios. No API key, fully reproducible.

    Not as varied as Gemini's, but every row is valid by construction, so the
    dataset can be built and checked in CI or on a plane.
    """
    items = list(catalog.load_catalog())
    festivals = list(catalog.load_festivals())
    near_term = [f for f in festivals if 0 <= (f.date - today).days <= 60]
    remaining = [f for f in festivals if f not in near_term]

    scenarios: list[Scenario] = []
    for _ in range(count):
        if near_term and remaining:
            festival = rng.choice(near_term) if rng.random() < 0.70 else rng.choice(remaining)
        else:
            festival = rng.choice(near_term or remaining or festivals)

        city = rng.choice(list(catalog.CITY_REGIONS.keys())).title()
        shop_name = rng.choice(SHOP_NAMES)
        shop = ShopProfile(
            name=shop_name,
            type=SHOP_TYPE_BY_NAME.get(shop_name, "Kirana"),
            city=city,
            supplier_name=rng.choice(SUPPLIERS),
            supplier_phone=f"9{rng.randint(100000000, 899999999)}",
        )

        # A shelf holds 7-18 distinct products, mostly from the categories this
        # festival cares about, plus a few everyday items.
        festive_pool = [i for i in items if i.category in festival.categories]
        everyday_pool = [i for i in items if i.category not in festival.categories]

        picked: list = []
        if festive_pool:
            picked += rng.sample(festive_pool, min(len(festive_pool), rng.randint(4, 10)))
        if everyday_pool:
            picked += rng.sample(everyday_pool, min(len(everyday_pool), rng.randint(3, 8)))

        shelf = [(item.id, rng.randint(0, 14)) for item in picked]
        scenarios.append(Scenario(shop=shop, festival=festival.name, today=today, shelf=shelf))

    return scenarios


def parse_scenarios(raw: dict, today: date) -> list[Scenario]:
    """Validate Gemini's scenarios. Anything that does not fit is dropped."""
    known = catalog.by_id()
    out: list[Scenario] = []

    for entry in raw.get("scenarios", []) or []:
        if not isinstance(entry, dict):
            continue

        shop_raw = entry.get("shop") or {}
        name = str(shop_raw.get("name") or "").strip()
        city = str(shop_raw.get("city") or "").strip()
        if not name:
            continue

        shelf: list[tuple[str, int]] = []
        seen_ids: set[str] = set()
        for row in entry.get("shelf") or []:
            if not isinstance(row, dict):
                continue
            catalog_id = str(row.get("catalog_id") or "").strip()
            if catalog_id not in known or catalog_id in seen_ids:
                continue
            seen_ids.add(catalog_id)
            raw_qty = row.get("qty")
            if isinstance(raw_qty, bool):
                qty = 0
            else:
                try:
                    qty = max(0, min(60, int(raw_qty or 0)))
                except (TypeError, ValueError):
                    qty = 0
            shelf.append((catalog_id, qty))

        if len(shelf) < 5:
            continue

        out.append(
            Scenario(
                shop=ShopProfile(
                    name=name[:120],
                    type=str(shop_raw.get("type") or "Kirana")[:40],
                    city=city[:80],
                    supplier_name=str(shop_raw.get("supplier_name") or "")[:120],
                    supplier_phone=str(shop_raw.get("supplier_phone") or "")[:16],
                ),
                festival=str(entry.get("festival") or "").strip(),
                today=today,
                shelf=shelf,
            )
        )

    return out


def gemini_prompt(festival_names: list[str], count: int) -> str:
    items = catalog.load_catalog()
    listing = "\n".join(f"{item.id} | {item.name} | {item.category}" for item in items)

    return f"""Invent {count} realistic small-shop scenarios for an Indian kirana store
preparing for a festival.

Pick a festival from this list: {", ".join(festival_names)}.
Pick a real Indian city.
Give the shop a believable name, type and supplier.

For the shelf, choose 8 to 20 products from the catalog below and say how many
of each are physically on the shelf right now (0 to 14). A believable shelf has
some gaps — the shop runs low on popular festival items.

CATALOG (catalog_id | name | category):
{listing}

Rules:
- Use ONLY catalog_id values from the list above.
- The shelf must be realistic for that shop and that festival.
- Vary shop sizes: some nearly empty, some well stocked.

Return JSON only:
{{"scenarios": [{{"shop": {{"name": "string", "type": "string", "city": "string",
"supplier_name": "string", "supplier_phone": "10 digits"}},
"festival": "string", "shelf": [{{"catalog_id": "string", "qty": 0}}]}}]}}"""


SCENARIO_SCHEMA = {
    "type": "OBJECT",
    "properties": {
        "scenarios": {
            "type": "ARRAY",
            "items": {
                "type": "OBJECT",
                "properties": {
                    "shop": {
                        "type": "OBJECT",
                        "properties": {
                            "name": {"type": "STRING"},
                            "type": {"type": "STRING"},
                            "city": {"type": "STRING"},
                            "supplier_name": {"type": "STRING"},
                            "supplier_phone": {"type": "STRING"},
                        },
                        "required": ["name", "city"],
                    },
                    "festival": {"type": "STRING"},
                    "shelf": {
                        "type": "ARRAY",
                        "items": {
                            "type": "OBJECT",
                            "properties": {
                                "catalog_id": {"type": "STRING"},
                                "qty": {"type": "INTEGER"},
                            },
                            "required": ["catalog_id", "qty"],
                        },
                    },
                },
                "required": ["shop", "festival", "shelf"],
            },
        }
    },
    "required": ["scenarios"],
}


# ---------------------------------------------------------------------------
# One training row
# ---------------------------------------------------------------------------
def build_row(scenario: Scenario) -> dict | None:
    """Turn a scenario into a chat row. The label comes from the rules, not a model."""
    festival = catalog.pick_festival(scenario.today, scenario.shop.city, scenario.festival)
    if festival is None:
        return None

    scan = [
        ScanLine(item=catalog.by_id()[catalog_id].name, qty=qty, catalog_id=catalog_id)
        for catalog_id, qty in scenario.shelf
        if catalog_id in catalog.by_id()
    ]

    request = RecommendRequest(shop=scenario.shop, scan=scan, date=scenario.today, festival=festival.name)
    candidates = recommender.build_candidates(scan, festival)
    if len(candidates) < 5:
        return None

    plan = recommender.rules_plan(candidates, festival, scenario.today)
    if not plan["order"]:
        return None

    prompt = recommender.build_plan_prompt(request, candidates, festival, scenario.today)

    # The assistant answer is the plan contract the runtime already parses.
    answer = {
        "order": [
            {"catalog_id": row["catalog_id"], "qty": row["qty"], "reason": row["reason"]}
            for row in plan["order"]
        ],
        "skip": [
            {"catalog_id": row["catalog_id"], "reason": row["reason"]}
            for row in plan["skip"]
        ],
    }

    return {
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": prompt},
            {"role": "assistant", "content": json.dumps(answer, ensure_ascii=False)},
        ],
        "meta": {
            "festival": festival.name,
            "festival_date": festival.date.isoformat(),
            "city": scenario.shop.city,
            "shop_type": scenario.shop.type,
            "shelf_items": len(scan),
            "candidates": len(candidates),
            "order_rows": len(plan["order"]),
            "skip_rows": len(plan["skip"]),
            "label_source": "rules",
        },
    }


def _extract_candidate_ids(user_prompt: str, known: dict) -> set[str]:
    ids: set[str] = set()
    for line in user_prompt.splitlines():
        if " | " not in line:
            continue
        candidate_id = line.split(" | ", 1)[0].strip()
        if candidate_id in known:
            ids.add(candidate_id)
    return ids


def validate_row(row: dict) -> bool:
    """Every catalog id in the answer must match prompt candidates, with sane qty and reason."""
    known = catalog.by_id()
    try:
        user_prompt = row["messages"][1]["content"]
        answer = json.loads(row["messages"][-1]["content"])
    except (KeyError, IndexError, TypeError, json.JSONDecodeError):
        return False

    if not isinstance(user_prompt, str) or not isinstance(answer, dict):
        return False

    candidate_ids = _extract_candidate_ids(user_prompt, known)
    if not candidate_ids:
        return False

    order = answer.get("order")
    skip = answer.get("skip", [])
    if not isinstance(order, list) or not order or not isinstance(skip, list):
        return False

    seen: set[str] = set()
    for entry in order:
        if not isinstance(entry, dict):
            return False
        catalog_id = entry.get("catalog_id")
        if catalog_id not in known or catalog_id in seen:
            return False
        seen.add(catalog_id)
        qty = entry.get("qty")
        if isinstance(qty, bool) or not isinstance(qty, int) or not 0 < qty <= 500:
            return False
        reason = entry.get("reason")
        if not isinstance(reason, str) or not reason.strip():
            return False

    for entry in skip:
        if not isinstance(entry, dict):
            return False
        catalog_id = entry.get("catalog_id")
        if catalog_id not in known or catalog_id in seen:
            return False
        seen.add(catalog_id)
        reason = entry.get("reason")
        if not isinstance(reason, str) or not reason.strip():
            return False

    return seen == candidate_ids


def split_rows(
    rows: list[dict], val_split: float, seed: int
) -> tuple[list[dict], list[dict]]:
    if not rows or val_split <= 0.0:
        return list(rows), []
    val_count = round(len(rows) * val_split)
    if val_count == 0 and len(rows) >= 2:
        val_count = 1
    if val_count >= len(rows):
        val_count = len(rows) - 1
    split_rng = random.Random(seed)
    val_indices = set(split_rng.sample(range(len(rows)), val_count))
    train_rows = [row for idx, row in enumerate(rows) if idx not in val_indices]
    val_rows = [row for idx, row in enumerate(rows) if idx in val_indices]
    return train_rows, val_rows


def _write_jsonl(path: Path, rows: list[dict]) -> None:
    with path.open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------
async def main_async(args) -> int:
    rng = random.Random(SEED)
    today = args.date or (date(2026, 12, 13) if args.offline else date.today())
    festival_names = sorted({f.name for f in catalog.load_festivals()})

    rows: list[dict] = []
    rejected = 0
    scenarios_seen = 0

    def take(scenarios: list[Scenario]) -> None:
        nonlocal rejected, scenarios_seen
        for scenario in scenarios:
            if len(rows) >= args.rows:
                return
            scenarios_seen += 1
            row = build_row(scenario)
            if row and validate_row(row):
                rows.append(row)
            else:
                rejected += 1

    use_gemini = gemini.is_configured() and not args.offline
    if not use_gemini:
        reason = "--offline" if args.offline else "GEMINI_API_KEY not set"
        print(f"Scenario source: seeded ({reason}), date={today.isoformat()}")
        # Seeded scenarios are cheap, so over-generate and let validation filter.
        take(offline_scenarios(args.rows * 2, rng, today))
    else:
        print(f"Scenario source: {__import__('config').settings.gemini_model}, date={today.isoformat()}")
        attempts = 0
        while len(rows) < args.rows and attempts < MAX_ATTEMPTS:
            attempts += 1
            try:
                raw = await gemini.text_json(
                    gemini_prompt(festival_names, BATCH_SIZE),
                    schema=SCENARIO_SCHEMA,
                    temperature=0.9,
                    max_tokens=8192,
                )
            except gemini.GeminiError as exc:
                print(f"  batch {attempts} failed: {exc}")
                continue

            batch = parse_scenarios(raw, today)
            print(f"  batch {attempts}: {len(batch)} valid scenarios, {len(rows)} rows so far")
            take(batch)

        if len(rows) < args.rows:
            print(f"  only reached {len(rows)} rows from Gemini; topping up with seeded scenarios")
            take(offline_scenarios((args.rows - len(rows)) * 2, rng, today))

    train_rows, val_rows = split_rows(rows, args.val_split, SEED)

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    _write_jsonl(OUT_FILE, rows)
    _write_jsonl(TRAIN_FILE, train_rows)
    _write_jsonl(VAL_FILE, val_rows)

    # A small committed sample so the format is readable without running this.
    sample_path = ADAPTION_DIR / "sample.jsonl"
    _write_jsonl(sample_path, rows[:3])

    festivals = {}
    for row in rows:
        name = row["meta"]["festival"]
        festivals[name] = festivals.get(name, 0) + 1

    stats = {
        "rows": len(rows),
        "train_rows": len(train_rows),
        "val_rows": len(val_rows),
        "val_split": args.val_split,
        "date": today.isoformat(),
        "scenarios_seen": scenarios_seen,
        "rejected": rejected,
        "target": args.rows,
        "seed": SEED,
        "label_source": "rules (recommender.rules_plan)",
        "scenario_source": "gemini" if use_gemini else "seeded",
        "festivals": dict(sorted(festivals.items(), key=lambda kv: -kv[1])),
        "avg_order_rows": round(
            sum(row["meta"]["order_rows"] for row in rows) / max(1, len(rows)), 1
        ),
    }
    (OUT_DIR / "dataset.stats.json").write_text(
        json.dumps(stats, indent=2) + "\n", encoding="utf-8"
    )

    print()
    print(f"rows written : {len(rows)}  -> {OUT_FILE}")
    print(f"train / val  : {len(train_rows)} / {len(val_rows)} (val_split={args.val_split})")
    print(f"rejected     : {rejected}")
    print(f"festivals    : {len(festivals)} covered")
    print(f"avg order    : {stats['avg_order_rows']} rows per scenario")

    if len(rows) < args.rows:
        print(f"\nWARNING: {len(rows)} rows is under the {args.rows} target.")
        return 1

    print(f"\nOK: {len(rows)} valid rows (target {args.rows}).")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Generate the Adaption training set.")
    parser.add_argument("--rows", type=int, default=TARGET_ROWS)
    parser.add_argument(
        "--offline",
        action="store_true",
        help="Skip Gemini and use seeded scenarios. Reproducible, no API key.",
    )
    parser.add_argument(
        "--date",
        type=date.fromisoformat,
        default=None,
        help="Reference date in YYYY-MM-DD (default: 2026-12-13 for --offline, today otherwise).",
    )
    parser.add_argument(
        "--val-split",
        type=float,
        default=0.1,
        help="Validation split fraction in [0.0, 1.0) (default: 0.1).",
    )
    args = parser.parse_args()
    if not 0.0 <= args.val_split < 1.0:
        parser.error("--val-split must be in [0.0, 1.0)")

    import asyncio

    return asyncio.run(main_async(args))


if __name__ == "__main__":
    sys.exit(main())
