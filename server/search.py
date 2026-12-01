"""Filtering and ranking of listings. Pure functions — no I/O, no MCP."""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any

Listing = dict[str, Any]

# Approximate city-centre coordinates (lat, lng) for major UK places.
UK_PLACES: dict[str, tuple[float, float]] = {
    "aberdeen": (57.1497, -2.0943),
    "belfast": (54.5973, -5.9301),
    "birmingham": (52.4862, -1.8904),
    "bradford": (53.7960, -1.7594),
    "brighton": (50.8225, -0.1372),
    "bristol": (51.4545, -2.5879),
    "cambridge": (52.2053, 0.1218),
    "cardiff": (51.4816, -3.1791),
    "coventry": (52.4068, -1.5197),
    "derby": (52.9225, -1.4746),
    "doncaster": (53.5228, -1.1285),
    "dundee": (56.4620, -2.9707),
    "edinburgh": (55.9533, -3.1883),
    "exeter": (50.7184, -3.5339),
    "glasgow": (55.8642, -4.2518),
    "hull": (53.7676, -0.3274),
    "inverness": (57.4778, -4.2247),
    "leeds": (53.8008, -1.5491),
    "leicester": (52.6369, -1.1398),
    "liverpool": (53.4084, -2.9916),
    "london": (51.5074, -0.1278),
    "luton": (51.8787, -0.4200),
    "manchester": (53.4808, -2.2426),
    "milton keynes": (52.0406, -0.7594),
    "newcastle": (54.9783, -1.6178),
    "norwich": (52.6309, 1.2974),
    "nottingham": (52.9548, -1.1581),
    "oxford": (51.7520, -1.2577),
    "plymouth": (50.3755, -4.1427),
    "portsmouth": (50.8198, -1.0880),
    "preston": (53.7632, -2.7031),
    "reading": (51.4543, -0.9781),
    "sheffield": (53.3811, -1.4701),
    "southampton": (50.9097, -1.4044),
    "stoke": (53.0027, -2.1794),
    "swansea": (51.6214, -3.9436),
    "swindon": (51.5558, -1.7797),
    "york": (53.9600, -1.0873),
}
PLACE_ALIASES = {
    "newcastle upon tyne": "newcastle",
    "stoke-on-trent": "stoke",
    "stoke on trent": "stoke",
    "kingston upon hull": "hull",
}

EARTH_RADIUS_MILES = 3958.8


@dataclass
class SearchFilters:
    type: str | None = None             # "van" | "truck"
    min_price: float | None = None
    max_price: float | None = None
    category: list[str] = field(default_factory=list)  # match ANY of these slugs
    min_year: int | None = None
    max_mileage: int | None = None
    fuel: str | None = None             # e.g. "diesel" (case-insensitive)
    gearbox: str | None = None          # e.g. "automatic", "manual", "semi-automatic"
    near: str | None = None             # place name from UK_PLACES
    radius_miles: float | None = None   # only applies with `near`
    limit: int = 10
    # Set by nlp when the query names a place not in UK_PLACES. search()
    # ignores it; callers should tell the user rather than search without it.
    unknown_place: str | None = None


def resolve_place(name: str) -> tuple[float, float] | None:
    key = " ".join(name.lower().split())
    key = PLACE_ALIASES.get(key, key)
    return UK_PLACES.get(key)


def haversine_miles(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lng2 - lng1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * EARTH_RADIUS_MILES * math.asin(math.sqrt(a))


def _eq(a: str | None, b: str) -> bool:
    return a is not None and a.strip().lower() == b.strip().lower()


def matches(item: Listing, f: SearchFilters) -> bool:
    """True if the listing passes every set filter.

    When a filter is set and the listing's value for it is unknown (None), the
    listing is excluded — we can't claim it matches. The one documented
    exception: POA listings (price None) pass a min_price-only filter.
    """
    if f.type and item.get("type") != f.type:
        return False

    price = item.get("price")
    if f.max_price is not None and (price is None or price > f.max_price):
        return False  # POA excluded whenever a max price is set
    if f.min_price is not None and price is not None and price < f.min_price:
        return False

    if f.category and not set(f.category) & set(item.get("category") or []):
        return False
    if f.min_year is not None and (item.get("year") is None or item["year"] < f.min_year):
        return False
    if f.max_mileage is not None and (item.get("mileage") is None or item["mileage"] > f.max_mileage):
        return False
    if f.fuel and not _eq(item.get("fuel"), f.fuel):
        return False
    if f.gearbox and not _eq(item.get("gearbox"), f.gearbox):
        return False
    return True


def search(listings: list[Listing], f: SearchFilters) -> list[Listing]:
    """Filter listings and return the top `f.limit`.

    With `f.near`, results get a `distance_miles` field, are sorted nearest
    first, and (if `f.radius_miles`) capped to that radius; listings without
    coordinates are dropped. Without `f.near`, the input order is kept.
    Raises ValueError for an unknown place name.
    """
    results = [item for item in listings if matches(item, f)]

    if f.near:
        origin = resolve_place(f.near)
        if origin is None:
            raise ValueError(f"Unknown place: {f.near!r}")
        ranked = []
        for item in results:
            if item.get("lat") is None or item.get("lng") is None:
                continue
            dist = haversine_miles(origin[0], origin[1], item["lat"], item["lng"])
            if f.radius_miles is not None and dist > f.radius_miles:
                continue
            ranked.append({**item, "distance_miles": round(dist, 1)})
        ranked.sort(key=lambda x: x["distance_miles"])
        results = ranked

    return results[: max(f.limit, 0)]
