"""
Catalog + festival reference data, and every money calculation in the app.

This module is the single source of truth for prices (constraint 5) and for the
margin rule (constraint 6). No model ever produces a number that lands in a
money column — the recommender only chooses *which items* and *how many*, and
prices are looked up here.

Price model
    buy  = est_buy from data/catalog.csv
    sell = mrp x category margin factor, from data/catalog.csv
Both are estimates, so the UI marks them with "~" and every cell is editable.
"""

from __future__ import annotations

import csv
import logging
import re
from dataclasses import dataclass
from datetime import date as Date
from functools import lru_cache
from typing import Iterable, Optional

from rapidfuzz import fuzz, process

from config import DATA_DIR

log = logging.getLogger("radar.catalog")

CATALOG_CSV = DATA_DIR / "catalog.csv"
FESTIVALS_CSV = DATA_DIR / "festivals.csv"

# ---------------------------------------------------------------------------
# Pricing rules
# ---------------------------------------------------------------------------
# How close to MRP a shop actually sells. Staples are the most price-sensitive
# thing on the shelf, so they carry a small discount; everything else sells at
# MRP. Written once here and used everywhere.
CATEGORY_SELL_FACTOR: dict[str, float] = {
    "Staples": 0.98,
    "Pulses": 0.99,
}
DEFAULT_SELL_FACTOR = 1.00

# Constraint 6.
LOW_MARGIN_PCT = 5.0

# How many units of one item a small kirana should hold in a normal week.
# The rules recommender multiplies this by the festival demand multiplier.
CATEGORY_BASELINE: dict[str, int] = {
    "Staples": 8,
    "Pulses": 6,
    "Oil & Ghee": 5,
    "Dairy": 6,
    "Spices": 4,
    "Snacks": 10,
    "Biscuits": 8,
    "Beverages": 10,
    "Sweets": 6,
    "Dry Fruits": 5,
    "Pooja": 8,
    "Personal Care": 5,
    "Household": 5,
    "Instant Food": 7,
    "Festive Gifting": 4,
}
DEFAULT_BASELINE = 5

# A category baseline is per item, but items inside one category move at very
# different speeds: a shop holds ten milk pouches and two ghee tins, both
# "Dairy". Without real sales data the only honest signal we have is price —
# cheap everyday packs turn over fast, expensive ones sit. This scales the
# category baseline by price band so the rules fallback does not tell a
# shopkeeper to buy ten packs of paneer.
PRICE_BAND_FACTOR: tuple[tuple[float, float], ...] = (
    (40.0, 1.00),    # under ₹40   — milk sachet, chips, matchbox
    (100.0, 0.70),   # under ₹100  — biscuits, butter, toothpaste
    (250.0, 0.50),   # under ₹250  — dal, oil, atta 5kg
    (float("inf"), 0.30),  # ₹250+ — ghee, dry fruit, gift boxes
)

# A festival only lifts the categories it actually touches; everything else
# still gets a mild bump because footfall rises anyway.
OFF_FESTIVAL_MULTIPLIER = 1.10



# ---------------------------------------------------------------------------
# Dataclasses
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class CatalogItem:
    id: str
    name: str
    category: str
    aliases: tuple[str, ...]
    mrp: float
    est_buy: float

    @property
    def sell(self) -> float:
        """Retail price: MRP adjusted by the category margin factor."""
        return round(self.mrp * CATEGORY_SELL_FACTOR.get(self.category, DEFAULT_SELL_FACTOR), 2)

    @property
    def buy(self) -> float:
        return round(self.est_buy, 2)

    @property
    def margin(self) -> float:
        return round(self.sell - self.buy, 2)

    @property
    def margin_pct(self) -> float:
        return round(self.margin / self.sell * 100, 1) if self.sell > 0 else 0.0

    @property
    def low_margin(self) -> bool:
        return self.margin_pct < LOW_MARGIN_PCT

    @property
    def baseline(self) -> int:
        """Units of THIS item a normal week needs. See PRICE_BAND_FACTOR."""
        base = CATEGORY_BASELINE.get(self.category, DEFAULT_BASELINE)
        for ceiling, factor in PRICE_BAND_FACTOR:
            if self.mrp < ceiling:
                return max(1, round(base * factor))
        return max(1, round(base * 0.30))


@dataclass(frozen=True)
class Festival:
    name: str
    date: Date
    region: str
    categories: tuple[str, ...]
    demand_multiplier: float


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def slugify(value: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-")
    return slug or "item"


def _split_aliases(raw: str) -> tuple[str, ...]:
    parts = [p.strip().lower() for p in re.split(r"[|;]", raw or "") if p.strip()]
    return tuple(dict.fromkeys(parts))


def _to_float(raw: str, default: float = 0.0) -> float:
    try:
        return float(str(raw).replace("₹", "").replace(",", "").strip())
    except (TypeError, ValueError):
        return default


# ---------------------------------------------------------------------------
# Loading
# ---------------------------------------------------------------------------
@lru_cache(maxsize=1)
def load_catalog() -> tuple[CatalogItem, ...]:
    """Read data/catalog.csv once, at first use. A bad row is skipped, not fatal."""
    if not CATALOG_CSV.exists():
        log.error("catalog.csv not found at %s", CATALOG_CSV)
        return ()

    items: list[CatalogItem] = []
    seen_ids: set[str] = set()

    with CATALOG_CSV.open("r", encoding="utf-8-sig", newline="") as handle:
        for row in csv.DictReader(handle):
            name = (row.get("name") or "").strip()
            category = (row.get("category") or "").strip()
            if not name or not category:
                continue

            item_id = slugify(name)
            if item_id in seen_ids:
                item_id = f"{item_id}-{len(seen_ids)}"
            seen_ids.add(item_id)

            items.append(
                CatalogItem(
                    id=item_id,
                    name=name,
                    category=category,
                    aliases=_split_aliases(row.get("aliases", "")),
                    mrp=_to_float(row.get("mrp")),
                    est_buy=_to_float(row.get("est_buy")),
                )
            )

    log.info("catalog loaded: %d items", len(items))
    return tuple(items)


@lru_cache(maxsize=1)
def load_festivals() -> tuple[Festival, ...]:
    if not FESTIVALS_CSV.exists():
        log.error("festivals.csv not found at %s", FESTIVALS_CSV)
        return ()

    festivals: list[Festival] = []
    with FESTIVALS_CSV.open("r", encoding="utf-8-sig", newline="") as handle:
        for row in csv.DictReader(handle):
            name = (row.get("name") or "").strip()
            raw_date = (row.get("date") or "").strip()
            if not name or not raw_date:
                continue
            try:
                year, month, day = (int(part) for part in raw_date.split("-"))
                when = Date(year, month, day)
            except (ValueError, TypeError):
                log.warning("skipping festival with bad date: %r", raw_date)
                continue

            festivals.append(
                Festival(
                    name=name,
                    date=when,
                    region=(row.get("region") or "All India").strip(),
                    categories=tuple(
                        c.strip()
                        for c in re.split(r"[|;]", row.get("categories") or "")
                        if c.strip()
                    ),
                    demand_multiplier=max(1.0, _to_float(row.get("demand_multiplier"), 1.0)),
                )
            )

    festivals.sort(key=lambda f: f.date)
    log.info("festivals loaded: %d", len(festivals))
    return tuple(festivals)


@lru_cache(maxsize=1)
def by_id() -> dict[str, CatalogItem]:
    return {item.id: item for item in load_catalog()}


# ---------------------------------------------------------------------------
# Region awareness — a Chennai shop does not stock for Lohri
# ---------------------------------------------------------------------------
CITY_REGIONS: dict[str, tuple[str, ...]] = {
    # West
    "mumbai": ("West India",), "pune": ("West India",), "nagpur": ("West India",),
    "ahmedabad": ("West India",), "surat": ("West India",), "vadodara": ("West India",),
    "indore": ("West India",), "bhopal": ("West India",), "rajkot": ("West India",),
    "udaipur": ("North India", "West India"),
    "jodhpur": ("North India", "West India"),
    "kota": ("North India", "West India"),
    # North
    "delhi": ("North India",), "new delhi": ("North India",), "gurgaon": ("North India",),
    "noida": ("North India",), "jaipur": ("North India",), "lucknow": ("North India",),
    "kanpur": ("North India",), "agra": ("North India",), "chandigarh": ("North India",),
    "ludhiana": ("North India",), "amritsar": ("North India",), "dehradun": ("North India",),
    # Bihar / UP belt
    "patna": ("Bihar & UP",), "varanasi": ("Bihar & UP",), "ranchi": ("Bihar & UP",),
    "gorakhpur": ("Bihar & UP",), "muzaffarpur": ("Bihar & UP",),
    # East
    "kolkata": ("East India",), "bhubaneswar": ("East India",),
    "guwahati": ("East India",), "siliguri": ("East India",),
    # South
    "bengaluru": ("South India",), "bangalore": ("South India",),
    "chennai": ("South India",), "hyderabad": ("South India",),
    "coimbatore": ("South India",), "mysore": ("South India",),
    "visakhapatnam": ("South India",), "vijayawada": ("South India",),
    # Kerala
    "kochi": ("Kerala", "South India"), "cochin": ("Kerala", "South India"),
    "thiruvananthapuram": ("Kerala", "South India"), "kozhikode": ("Kerala", "South India"),
}


def regions_for_city(city: str) -> tuple[str, ...]:
    return CITY_REGIONS.get((city or "").strip().lower(), ())


def _region_matches(festival_region: str, shop_regions: Iterable[str]) -> bool:
    if "all india" in festival_region.lower():
        return True
    regions = tuple(shop_regions)
    if not regions:
        return False
    return any(region.lower() in festival_region.lower() for region in regions)


# ---------------------------------------------------------------------------
# Festival selection
# ---------------------------------------------------------------------------
def upcoming_festivals(
    on_date: Optional[Date] = None, city: str = "", limit: int = 12
) -> list[Festival]:
    """Region-appropriate festivals still ahead of us, nearest first."""
    today = on_date or Date.today()
    shop_regions = regions_for_city(city)

    ahead = [f for f in load_festivals() if f.date >= today]
    regional = [f for f in ahead if _region_matches(f.region, shop_regions)]

    chosen = regional or ahead
    return chosen[:limit]


def pick_festival(
    on_date: Optional[Date] = None,
    city: str = "",
    preferred: Optional[str] = None,
) -> Optional[Festival]:
    """
    The festival this order is for.

    `preferred` is the name the shopkeeper tapped in the dropdown; it wins if we
    can find it. Otherwise the nearest upcoming festival for their region.
    """
    today = on_date or Date.today()

    if preferred:
        needle = preferred.strip().lower()
        candidates = [f for f in load_festivals() if needle in f.name.lower()]
        if candidates:
            future = [f for f in candidates if f.date >= today]
            return (future or candidates)[0]

    options = upcoming_festivals(today, city)
    return options[0] if options else None


def demand_for(category: str, festival: Optional[Festival]) -> float:
    """Festival lift for one category. Untouched categories still get footfall."""
    if festival is None:
        return 1.0
    if category in festival.categories:
        return festival.demand_multiplier
    return OFF_FESTIVAL_MULTIPLIER


def target_units(item: CatalogItem, festival: Optional[Festival]) -> int:
    """
    The rules fallback, in one line:

        festival demand_multiplier x category baseline

    with the baseline resolved per item (see PRICE_BAND_FACTOR) so a slow-moving
    premium item does not get a fast-mover's quantity.
    """
    return max(1, round(item.baseline * demand_for(item.category, festival)))


# ---------------------------------------------------------------------------
# Fuzzy matching (constraint: rapidfuzz)
# ---------------------------------------------------------------------------
MATCH_THRESHOLD = 70.0


@lru_cache(maxsize=1)
def _match_index() -> tuple[tuple[tuple[str, str], ...], tuple[str, ...]]:
    """(searchable text, catalog id) pairs and parallel choices tuple."""
    pairs: list[tuple[str, str]] = []
    choices: list[str] = []
    for item in load_catalog():
        lower_name = item.name.lower()
        pairs.append((lower_name, item.id))
        choices.append(lower_name)
        for alias in item.aliases:
            pairs.append((alias, item.id))
            choices.append(alias)
    return tuple(pairs), tuple(choices)


def match_item(text: Optional[str], brand: Optional[str] = None) -> tuple[Optional[CatalogItem], float]:
    """
    Map whatever the model saw on the shelf to a catalog row.

    Returns (item, score). `item` is None when nothing clears MATCH_THRESHOLD —
    the caller shows those to the shopkeeper as "not in your list" rather than
    guessing, because a wrong price is worse than a missing one.
    """
    safe_text = (text or "").strip()
    safe_brand = (brand or "").strip()
    query = " ".join(part for part in (safe_brand, safe_text) if part)
    if not query:
        return None, 0.0

    index, choices = _match_index()
    if not index:
        return None, 0.0

    # WRatio forgives word order and partial words; token_set_ratio handles
    # "atta 5 kg" vs "aashirvaad atta 5kg".
    best = process.extractOne(
        query.lower(),
        choices,
        scorer=fuzz.WRatio,
        score_cutoff=MATCH_THRESHOLD,
    )
    if best is None:
        # One more pass: brand + item sometimes drags a good match under the
        # cutoff. Try the bare item text before giving up.
        if safe_brand and safe_text:
            best = process.extractOne(
                safe_text.lower(), choices, scorer=fuzz.WRatio, score_cutoff=MATCH_THRESHOLD
            )
        if best is None:
            return None, 0.0

    matched_text, score, index_position = best
    catalog_id = index[index_position][1]
    return by_id().get(catalog_id), round(float(score), 1)


# ---------------------------------------------------------------------------
# Status + money (constraint 4: always code, never a model)
# ---------------------------------------------------------------------------
def status_for(have: int, target: int) -> str:
    """
    Have / Low / Missing / Overstock.

    Deliberately blunt, because a shopkeeper reads it in half a second.
    Overstock needs real headroom (twice the target) — telling someone they have
    "too much" when they hold one extra bottle of oil is just noise.
    """
    if have <= 0:
        return "Missing"
    if target <= 0:
        return "Have"
    if have >= target * 2:
        return "Overstock"
    if have < target:
        return "Low"
    return "Have"


def money(buy: float, sell: float) -> tuple[float, float, bool]:
    """(margin, margin_pct, low_margin) — one function, one rounding rule."""
    buy = round(float(buy), 2)
    sell = round(float(sell), 2)
    margin = round(sell - buy, 2)
    margin_pct = round(margin / sell * 100, 1) if sell > 0 else 0.0
    return margin, margin_pct, margin_pct < LOW_MARGIN_PCT


def stats() -> dict[str, int]:
    return {"catalog_items": len(load_catalog()), "festivals": len(load_festivals())}
