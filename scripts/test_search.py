"""Run example queries through nlp.parse_query + search.search against data/listings.json.

Usage (from the project root):  python scripts/test_search.py ["your own query" ...]
"""

import json
import sys
from dataclasses import asdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from server.nlp import parse_query  # noqa: E402
from server.search import search  # noqa: E402

EXAMPLES = [
    "Luton vans under £15,000 near Bristol",
    "automatic diesel vans 2020 or newer under 60k miles",
    "tipper trucks between £15k and £60k",  # most tippers are POA -> excluded by max price
    "tractor units within 50 miles of Leeds",
    "refrigerated van near London, max £25k",
]


def fmt_price(item):
    return "POA" if item["price"] is None else f"£{item['price']:,.0f}"


def show(query: str) -> None:
    f = parse_query(query, limit=5)
    set_filters = {k: v for k, v in asdict(f).items() if v not in (None, [], 10) and k != "limit"}
    print(f"\n=== {query!r}")
    print(f"    filters: {set_filters}")
    try:
        results = search(LISTINGS, f)
    except ValueError as exc:
        print(f"    error: {exc}")
        return
    if not results:
        print("    (no matches)")
    for r in results:
        dist = f"{r['distance_miles']:>6.1f} mi  " if "distance_miles" in r else ""
        details = " | ".join(str(x) for x in (r["year"], r["fuel"], r["gearbox"],
                             f"{r['mileage']:,} mi" if r["mileage"] is not None else None) if x)
        print(f"    {dist}{fmt_price(r):>8}  [{r['type']}] {r['title'][:55]}")
        print(f"    {'':>{len(dist)}}{'':>8}  {details} | {', '.join(r['category'])} | {r['city']}")


if __name__ == "__main__":
    LISTINGS = json.loads((ROOT / "data" / "listings.json").read_text(encoding="utf-8"))
    print(f"Loaded {len(LISTINGS)} listings")
    for q in sys.argv[1:] or EXAMPLES:
        show(q)
