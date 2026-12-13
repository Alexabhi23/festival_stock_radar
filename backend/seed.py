"""
Seed Supabase with the reference data in /data.

    cd backend
    python seed.py --dry-run     # validate the CSVs, touch nothing
    python seed.py               # write catalog + festivals to Supabase

Idempotent: re-running updates rows instead of duplicating them, because
catalog.id is a stable slug of the name and festivals have a unique (name, date).

Needs SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY in the environment. This is the
only script that uses the service role key — reference data is not per-user, so
RLS has no owner to check it against.
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from collections import Counter

from catalog import (
    LOW_MARGIN_PCT,
    load_catalog,
    load_festivals,
    regions_for_city,
    stats,
)
from config import settings


def build_catalog_rows() -> list[dict]:
    return [
        {
            "id": item.id,
            "name": item.name,
            "category": item.category,
            "aliases": list(item.aliases),
            "mrp": item.mrp,
            "est_buy": item.est_buy,
        }
        for item in load_catalog()
    ]


def build_festival_rows() -> list[dict]:
    return [
        {
            "name": festival.name,
            "date": festival.date.isoformat(),
            "region": festival.region,
            "categories": list(festival.categories),
            "demand_multiplier": festival.demand_multiplier,
        }
        for festival in load_festivals()
    ]


def report() -> bool:
    """Print what the CSVs actually contain. Returns False if something is wrong."""
    items = load_catalog()
    festivals = load_festivals()
    ok = True

    print("=" * 62)
    print("CATALOG")
    print("=" * 62)
    print(f"  items: {len(items)}")
    if len(items) < 80:
        print(f"  !! expected 80+ items, found {len(items)}")
        ok = False

    categories = Counter(item.category for item in items)
    print(f"  categories: {len(categories)}")
    for name, count in sorted(categories.items()):
        print(f"    - {name:<18} {count:>3}")

    # Duplicate names would silently overwrite each other on the slug.
    duplicates = [name for name, count in Counter(i.name for i in items).items() if count > 1]
    if duplicates:
        print(f"  !! duplicate names: {duplicates}")
        ok = False

    # A price of zero or a buy price above MRP means the CSV row is wrong.
    bad_prices = [
        item.name
        for item in items
        if item.mrp <= 0 or item.est_buy <= 0 or item.est_buy >= item.mrp
    ]
    if bad_prices:
        print(f"  !! buy price not below MRP: {bad_prices}")
        ok = False

    low = [item for item in items if item.low_margin]
    print(f"  margin < {LOW_MARGIN_PCT}%: {len(low)} items (these get the 'low margin' flag)")
    for item in low:
        print(f"    - {item.name:<26} buy {item.buy:>7.2f}  sell {item.sell:>7.2f}  {item.margin_pct:>5.1f}%")

    print()
    print("=" * 62)
    print("FESTIVALS")
    print("=" * 62)
    print(f"  rows: {len(festivals)}")
    if len(festivals) < 10:
        print(f"  !! expected 10+ festivals, found {len(festivals)}")
        ok = False

    known = set(categories)
    for festival in festivals:
        unknown = [c for c in festival.categories if c not in known]
        if unknown:
            print(f"  !! {festival.name}: categories not in catalog: {unknown}")
            ok = False

    print(f"  regions: {sorted({f.region for f in festivals})}")
    print(f"  first: {festivals[0].name} on {festivals[0].date}")
    print(f"  last:  {festivals[-1].name} on {festivals[-1].date}")

    print()
    print(f"  sample region lookup: 'Patna' -> {regions_for_city('Patna') or '(All India only)'}")
    print(f"  stats: {stats()}")
    return ok


async def seed() -> int:
    from db import service_upsert

    catalog_rows = build_catalog_rows()
    festival_rows = build_festival_rows()

    print(f"Seeding {len(catalog_rows)} catalog rows...")
    written = await service_upsert("catalog", catalog_rows, conflict="id")
    print(f"  catalog: {written} rows written")

    print(f"Seeding {len(festival_rows)} festival rows...")
    written = await service_upsert("festivals", festival_rows, conflict="name,date")
    print(f"  festivals: {written} rows written")

    print("\nDone. Check the Table Editor in Supabase.")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Seed Festival Stock Radar reference data.")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Only validate the CSVs. No database connection, no writes.",
    )
    args = parser.parse_args()

    ok = report()
    if not ok:
        print("\nCSV validation FAILED — fix the rows marked !! before seeding.")
        return 1

    if args.dry_run:
        print("\nDry run: CSVs are valid. Nothing was written.")
        return 0

    if not settings.has_supabase or not settings.supabase_service_key:
        print(
            "\nCannot seed: SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY must be set.\n"
            "Copy backend/.env.example to backend/.env and fill them in."
        )
        return 2

    try:
        return asyncio.run(seed())
    except Exception as exc:  # noqa: BLE001 - surfaced to the operator verbatim
        print(f"\nSeeding failed: {exc}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
