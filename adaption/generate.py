"""
Build the Adaption training set: 500+ JSONL rows derived from /data.

    cd adaption
    python generate.py                 # Gemini invents scenarios, 500 rows
    python generate.py --rows 800
    python generate.py --offline       # no API key needed, seeded scenarios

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
from datetime import date, timedelta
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

SHOP_NAMES = [
    "Sharma Kirana", "Gupta General Store", "Patel Provision", "Nair Stores",
    "Reddy Kirana", "Singh Super Mart", "Devi Dairy", "Bose Store",
    "Iyer Grocery", "Khan Brothers", "Joshi Kirana", "Menon Stores",
]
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
def offline_scenarios(count: int, rng: random.Random) -> list[Scenario]:
    """
    Deterministic, seeded scenarios. No API key, fully reproducible.

    Not as varied as Gemini's, but every row is valid by construction, so the
    dataset can be built and checked in CI or on a plane.
    """
    items = list(catalog.load_catalog())
    festivals = list(catalog.load_festivals())
    today = date(2026, 12, 13)

    scenarios: list[Scenario] = []
    for _ in range(count):
        festival = rng.choice(festivals)
        city = rng.choice(list(catalog.CITY_REGIONS.keys())).title()
        shop = ShopProfile(
            name=rng.choice(SHOP_NAMES),
            type=rng.choice(SHOP_TYPES),
            city=city,
            supplier_name=rng.choice(SUPPLIERS),
            supplier_phone=f"9{rng.randint(100000000, 899999999)}",
        )

        # A shelf holds 8-20 distinct products, mostly from the categories this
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
        for row in entry.get("shelf") or []:
            if not isinstance(row, dict):
                continue
            catalog_id = str(row.get("catalog_id") or "").strip()
            if catalog_id not in known:
                continue
            try:
                qty = max(0, min(60, int(row.get("qty") or 0)))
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


def validate_row(row: dict) -> bool:
    """Every catalog id in the answer must exist, and every qty must be sane."""
    known = catalog.by_id()
    try:
        answer = json.loads(row["messages"][-1]["content"])
    except (KeyError, IndexError, json.JSONDecodeError):
        return False

    if not answer.get("order"):
        return False

    seen: set[str] = set()
    for entry in answer["order"]:
        catalog_id = entry.get("catalog_id")
        if catalog_id not in known or catalog_id in seen:
            return False
        seen.add(catalog_id)
        qty = entry.get("qty")
        if not isinstance(qty, int) or not 0 < qty <= 500:
            return False

    for entry in answer.get("skip", []):
        catalog_id = entry.get("catalog_id")
        if catalog_id not in known or catalog_id in seen:
            return False
        seen.add(catalog_id)

    return True


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------
async def main_async(args) -> int:
    rng = random.Random(SEED)
    today = date.today()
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
        print(f"Scenario source: seeded ({reason})")
        # Seeded scenarios are cheap, so over-generate and let validation filter.
        take(offline_scenarios(args.rows * 2, rng))
    else:
        print(f"Scenario source: {__import__('config').settings.gemini_model}")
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
            take(offline_scenarios(args.rows, rng))

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    with OUT_FILE.open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")

    # A small committed sample so the format is readable without running this.
    sample_path = ADAPTION_DIR / "sample.jsonl"
    with sample_path.open("w", encoding="utf-8") as handle:
        for row in rows[:3]:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")

    festivals = {}
    for row in rows:
        name = row["meta"]["festival"]
        festivals[name] = festivals.get(name, 0) + 1

    stats = {
        "rows": len(rows),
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
        json.dumps(stats, indent=2), encoding="utf-8"
    )

    print()
    print(f"rows written : {len(rows)}  -> {OUT_FILE}")
    print(f"rejected     : {rejected}")
    print(f"festivals    : {len(festivals)} covered")
    print(f"avg order    : {stats['avg_order_rows']} rows per scenario")

    if len(rows) < 500:
        print(f"\nWARNING: {len(rows)} rows is under the 500 the brief asks for.")
        return 1

    print("\nOK: 500+ valid rows.")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Generate the Adaption training set.")
    parser.add_argument("--rows", type=int, default=TARGET_ROWS)
    parser.add_argument(
        "--offline",
        action="store_true",
        help="Skip Gemini and use seeded scenarios. Reproducible, no API key.",
    )
    args = parser.parse_args()

    import asyncio

    return asyncio.run(main_async(args))


if __name__ == "__main__":
    sys.exit(main())
