"""Pull listings from The Commercial Trader's public WordPress (GeoDirectory) API.

Run standalone to refresh data/listings.json:
    python -m server.fetch
"""

from __future__ import annotations

import html
import json
import logging
import re
from pathlib import Path
from urllib.parse import urlparse
from typing import Any

import httpx

log = logging.getLogger(__name__)

API_BASE = "https://thecommercialtrader.com/wp-json/geodir/v2"
DATA_FILE = Path(__file__).resolve().parent.parent / "data" / "listings.json"
PER_PAGE = 100
TIMEOUT = httpx.Timeout(30.0, connect=10.0)

# Endpoints to pull in full: (API endpoint, our type label).
ENDPOINTS = [("vans", "van"), ("trucks", "truck")]

# Vans and trucks name some fields differently.
MILEAGE_FIELD = {"van": "mileage_miles", "truck": "mileage_in_miles"}
GEARBOX_FIELD = {"van": "gearbox", "truck": "transmission"}

# Only request what we normalise — cuts each page from ~490KB to ~95KB.
_FIELDS = ",".join([
    "id", "title", "link", "price", "price_display", "manufacture_year",
    "mileage_miles", "mileage_in_miles", "fuel_type", "gearbox", "transmission",
    "post_category", "region", "city", "zip", "latitude", "longitude",
    "featured_image", "seller_type",
])


# --- value helpers --------------------------------------------------------

def _raw(value: Any) -> Any:
    """GeoDirectory wraps many fields as {"raw": ..., "rendered": ...}."""
    return value.get("raw") if isinstance(value, dict) else value


def _text(value: Any) -> str | None:
    value = _raw(value)
    if value is None:
        return None
    value = html.unescape(str(value)).strip()
    return value or None


def _float(value: Any) -> float | None:
    try:
        return float(_raw(value))
    except (TypeError, ValueError):
        return None


def _int(value: Any) -> int | None:
    f = _float(value)
    return int(f) if f is not None else None


# --- normalisation --------------------------------------------------------

# Truck sellers often enter mileage in thousands of km ("704" for 704,000 km)
# or junk like "1". Below this, a truck mileage is treated as unknown.
MIN_REAL_TRUCK_MILEAGE = 1000


# "No image" placeholders used by the site and dealer feeds, matched on the
# image filename: placeholder-image-truck.png, *photos-incoming*.jpg,
# awaiting-images-2-scaled.jpg, no-image*.jpg, image-coming-soon.png, ...
_PLACEHOLDER_IMAGE = re.compile(
    r"placeholder|photos?[-_]?incoming|awaiting[-_]?(?:images?|photos?)|no[-_]?(?:image|photo)|"
    r"(?:image|photo)s?[-_]?coming[-_]?soon|coming[-_]?soon",
    re.IGNORECASE,
)


def is_placeholder_image(url: str) -> bool:
    filename = urlparse(url).path.rsplit("/", 1)[-1]
    return bool(_PLACEHOLDER_IMAGE.search(filename))


def clean_mileage(kind: str, mileage: int | None) -> int | None:
    if kind == "truck" and mileage is not None and mileage < MIN_REAL_TRUCK_MILEAGE:
        return None
    return mileage


def normalise(raw: dict[str, Any], kind: str) -> dict[str, Any] | None:
    """Map one API record to our listing shape, or None if it should be skipped.

    Skipped: no featured image (or a "no image" placeholder), or no price unless the listing is POA
    (POA listings never carry a price, so they're kept with price=None).
    """
    image = (raw.get("featured_image") or {}).get("src") if isinstance(raw.get("featured_image"), dict) else None
    if not image or is_placeholder_image(image):
        return None

    poa = _text(raw.get("price_display")) == "POA"
    price = _float(raw.get("price"))
    if not price or price <= 0:
        price = None
    if price is None and not poa:
        return None

    return {
        "id": raw["id"],
        "type": kind,
        "title": _text(raw.get("title")),
        "price": price,
        "poa": poa,
        "year": _int(raw.get("manufacture_year")),
        "mileage": clean_mileage(kind, _int(raw.get(MILEAGE_FIELD[kind]))),
        "fuel": _text(raw.get("fuel_type")),
        "gearbox": _text(raw.get(GEARBOX_FIELD[kind])),
        "category": [c["slug"] for c in raw.get("post_category") or [] if isinstance(c, dict) and c.get("slug")],
        "region": _text(raw.get("region")),
        "city": _text(raw.get("city")),
        "postcode": _text(raw.get("zip")),
        "lat": _float(raw.get("latitude")),
        "lng": _float(raw.get("longitude")),
        "image": image,
        "url": raw.get("link"),
        "seller_type": _text(raw.get("seller_type")),
    }


# --- fetching -------------------------------------------------------------

def fetch_type(client: httpx.Client, endpoint: str, kind: str) -> list[dict[str, Any]]:
    """Page through one endpoint until the API has no more pages."""
    out: list[dict[str, Any]] = []
    seen: set[int] = set()
    raw_count = 0
    page, total_pages = 1, None
    while total_pages is None or page <= total_pages:
        resp = client.get(
            f"{API_BASE}/{endpoint}",
            params={"per_page": PER_PAGE, "page": page, "_fields": _FIELDS},
        )
        resp.raise_for_status()
        total_pages = int(resp.headers.get("X-WP-TotalPages", page))
        records = resp.json()
        if not records:
            break
        raw_count += len(records)
        for r in records:
            n = normalise(r, kind)
            # Listings added mid-fetch shift the pages, so the same one can appear twice.
            if n and n["id"] not in seen:
                seen.add(n["id"])
                out.append(n)
        log.info("%s page %d/%d -> %d usable so far", endpoint, page, total_pages, len(out))
        page += 1
    log.info("%s: %d usable of %d fetched", endpoint, len(out), raw_count)
    return out


def fetch_listings() -> list[dict[str, Any]]:
    """Fetch the full van and truck catalogue from the live API. Raises on network/HTTP errors."""
    listings: list[dict[str, Any]] = []
    with httpx.Client(timeout=TIMEOUT, headers={"User-Agent": "commercialtrader-app/0.1"}) as client:
        for endpoint, kind in ENDPOINTS:
            listings.extend(fetch_type(client, endpoint, kind))
    return listings


def save_listings(listings: list[dict[str, Any]], path: Path = DATA_FILE) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(listings, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(path)  # atomic: never leave a half-written cache behind


def load_saved(path: Path = DATA_FILE) -> list[dict[str, Any]]:
    return json.loads(path.read_text(encoding="utf-8"))


def load_listings() -> tuple[list[dict[str, Any]], str]:
    """Live fetch (refreshing the saved copy), falling back to data/listings.json.

    Returns (listings, source) where source is "live" or "cache".
    Raises only if both the live fetch and the saved file fail.
    """
    try:
        listings = fetch_listings()
        save_listings(listings)
        return listings, "live"
    except Exception as exc:  # network, HTTP, bad JSON — anything means "use the cache"
        log.warning("Live fetch failed (%s); falling back to %s", exc, DATA_FILE)
        # The saved file may predate the mileage and placeholder-image fixes.
        listings = [item for item in load_saved() if not is_placeholder_image(item["image"])]
        for item in listings:
            item["mileage"] = clean_mileage(item["type"], item.get("mileage"))
        return listings, "cache"


def image_hosts(listings: list[dict[str, Any]]) -> list[str]:
    """Distinct https origins serving listing images (the widget CSP allow-list)."""
    return sorted(
        {"https://thecommercialtrader.com"}
        | {f"https://{urlparse(item['image']).netloc}" for item in listings if item.get("image")}
    )


def count_by_type(listings: list[dict[str, Any]]) -> dict[str, int]:
    counts = {"van": 0, "truck": 0}
    for item in listings:
        counts[item["type"]] = counts.get(item["type"], 0) + 1
    return counts


if __name__ == "__main__":
    import time

    logging.basicConfig(level=logging.INFO, format="%(message)s")
    started = time.monotonic()
    data = fetch_listings()
    elapsed = time.monotonic() - started
    save_listings(data)
    c = count_by_type(data)
    print(f"Saved {c['van']} vans and {c['truck']} trucks to {DATA_FILE}")
    print(f"Distinct image hosts: {len(image_hosts(data))}")
    print(f"Fetch took {elapsed:.1f}s")
