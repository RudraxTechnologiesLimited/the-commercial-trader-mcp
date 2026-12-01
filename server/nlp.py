"""Parse a free-text query into SearchFilters using regex/keyword rules.

    >>> parse_query("Luton vans under £15,000 near Bristol")
    SearchFilters(type='van', max_price=15000.0, category=['used-luton-vans-for-sale'], near='bristol', ...)

Matched phrases are blanked out as they're consumed, so e.g. "under 80k miles"
is read as mileage and never as a price.
"""

from __future__ import annotations

import re

from server.search import PLACE_ALIASES, UK_PLACES, SearchFilters

# Body-type words -> site category slugs. Most words map to both the van and
# truck version of the category; the `type` filter narrows it further.
CATEGORY_KEYWORDS: list[tuple[str, list[str]]] = [
    (r"cherry[\s-]?pickers?", ["cherry-picker-vans", "cherry-picker-trucks"]),
    (r"pick[\s-]?ups?(?:\s+trucks?)?", ["pickup-trucks"]),  # a VAN category on this site
    (r"lutons?", ["used-luton-vans-for-sale"]),
    (r"curtain[\s-]?sid(?:e|er)s?", ["used-curtain-side-trucks-for-sale"]),
    (r"tippers?", ["tipper-vans", "used-tipper-trucks-for-sale"]),
    (r"drop[\s-]?sides?", ["dropside-vans", "used-dropside-trucks-uk"]),
    (r"refrigerated|fridge|chiller|reefer", ["refrigerated-vans", "refrigerated-truck"]),
    (r"box", ["box-vans", "box-truck"]),
    (r"chassis(?:[\s-]?cabs?)?", ["chassis-vans", "chassis-cab"]),
    (r"crew(?:[\s-]?cabs?)?", ["crew-vans"]),
    (r"panel", ["panel-van"]),
    (r"parcel", ["parcel-vans"]),
    (r"cranes?", ["crane-trucks", "cherry-picker-vans"]),
    (r"tractor(?:\s+units?)?|artics?", ["tractor-trucks"]),
    (r"flat[\s-]?beds?", ["flatbed-truck"]),
    (r"tankers?", ["tanker-trucks"]),
    (r"grab(?:\s+loaders?)?", ["grab-loader-trucks"]),
    (r"hook[\s-]?loaders?", ["hook-loader-trucks"]),
    (r"skip[\s-]?loaders?", ["skip-loader"]),
    (r"gritters?", ["gritter-trucks"]),
    (r"refuse|bin\s+lorr(?:y|ies)", ["refuse-trucks"]),
    (r"livestock|cattle", ["livestock-truck"]),
    (r"concrete|mixers?", ["concrete-trucks"]),
    (r"(?:vehicle|car)\s+transporters?|transporters?", ["vehicle-transporter"]),
    (r"brick\s+carriers?", ["brick-carrier-trucks"]),
]

# Display names for category slugs (as named on the site).
CATEGORY_LABELS = {
    "box-vans": "box vans", "chassis-vans": "chassis vans", "cherry-picker-vans": "crane & cherry picker vans",
    "crew-vans": "crew vans", "dropside-vans": "dropside vans", "used-luton-vans-for-sale": "Luton vans",
    "panel-van": "panel vans", "parcel-vans": "parcel vans", "pickup-trucks": "pickups",
    "refrigerated-vans": "refrigerated vans", "tipper-vans": "tipper vans",
    "box-truck": "box trucks", "brick-carrier-trucks": "brick carrier trucks", "chassis-cab": "chassis cabs",
    "cherry-picker-trucks": "cherry picker trucks", "concrete-trucks": "concrete trucks",
    "crane-trucks": "crane trucks", "used-curtain-side-trucks-for-sale": "curtain side trucks",
    "flatbed-truck": "flatbed trucks", "grab-loader-trucks": "grab loader trucks",
    "gritter-trucks": "gritters", "hook-loader-trucks": "hook loaders", "livestock-truck": "livestock trucks",
    "refrigerated-truck": "refrigerated trucks", "refuse-trucks": "refuse trucks", "skip-loader": "skip loaders",
    "tanker-trucks": "tankers", "used-tipper-trucks-for-sale": "tipper trucks", "tractor-trucks": "tractor units",
    "used-dropside-trucks-uk": "dropside trucks", "vehicle-transporter": "vehicle transporters",
}

VAN_CATEGORY_SLUGS = {
    "box-vans", "chassis-vans", "cherry-picker-vans", "crew-vans", "dropside-vans",
    "used-luton-vans-for-sale", "panel-van", "parcel-vans", "pickup-trucks",
    "refrigerated-vans", "tipper-vans",
}

FUEL_KEYWORDS = [
    (r"diesel", "diesel"),
    (r"petrol", "petrol"),
    (r"electric|ev|bev", "electric"),
    (r"hybrid|phev", "hybrid"),
]

GEARBOX_KEYWORDS = [
    (r"semi[\s-]?auto(?:matic)?", "semi-automatic"),  # before plain "auto"
    (r"auto(?:matic)?|auto\s+box", "automatic"),
    (r"manual", "manual"),
]

# A money/number token: "£15,000", "15k", "£15.5k", "15000"
_NUM = r"£?\s*(\d{1,3}(?:,\d{3})+|\d+(?:\.\d+)?)\s*(k|thousand|m)?"
_UNDER = r"(?:under|below|less\s+than|max(?:imum)?|up\s+to|no\s+more\s+than|<=?|cheaper\s+than)"
_OVER = r"(?:over|above|more\s+than|min(?:imum)?|at\s+least|from|>=?|starting\s+at)"
_MILES = r"\s*(?:miles|mi|mileage)\b"
# Words that end an unrecognised place name ("near Truro under £10k").
_STOPWORDS = (
    r"under|below|over|above|with|for|and|or|max|min|from|between|that|which|"
    r"automatic|auto|manual|diesel|petrol|electric|vans?|trucks?|cheap|please|newer|older"
)


def _lookup(keywords: list[tuple[str, object]], text: str) -> list:
    """Every value whose keyword pattern appears in `text`."""
    text = f" {text.lower()} "
    return [value for pattern, value in keywords if re.search(rf"\b(?:{pattern})\b", text)]


def category_slugs(text: str) -> list[str]:
    """Body-type word(s) or a slug -> category slugs. [] if unrecognised."""
    all_slugs = {s for _, slugs in CATEGORY_KEYWORDS for s in slugs}
    if text.strip().lower() in all_slugs:
        return [text.strip().lower()]
    out: list[str] = []
    for slugs in _lookup(CATEGORY_KEYWORDS, text.replace("-", " ")):
        out.extend(s for s in slugs if s not in out)
    return out


def normalise_fuel(text: str) -> str | None:
    hits = _lookup(FUEL_KEYWORDS, text)
    return hits[0] if hits else None


def normalise_gearbox(text: str) -> str | None:
    hits = _lookup(GEARBOX_KEYWORDS, text)
    return hits[0] if hits else None


def _to_number(digits: str, suffix: str | None) -> float:
    value = float(digits.replace(",", ""))
    if suffix in ("k", "thousand"):
        value *= 1_000
    elif suffix == "m":
        value *= 1_000_000
    return value


def _place_pattern() -> str:
    names = sorted([*UK_PLACES, *PLACE_ALIASES], key=len, reverse=True)  # longest first
    return "|".join(re.escape(n) for n in names)


class _Text:
    """Lower-cased query that blanks out spans as rules consume them."""

    def __init__(self, text: str):
        self.s = " " + text.lower() + " "

    def take(self, pattern: str) -> re.Match | None:
        m = re.search(pattern, self.s)
        if m:
            self.s = self.s[: m.start()] + " " * (m.end() - m.start()) + self.s[m.end():]
        return m


def parse_query(text: str, limit: int = 10) -> SearchFilters:
    t = _Text(text)
    f = SearchFilters(limit=limit)
    places = _place_pattern()

    # --- location: "within 30 miles of Leeds", "near Bristol", "in Cardiff"
    m = t.take(rf"\bwithin\s+{_NUM}{_MILES}\s+(?:of|from)\s+({places})\b")
    if m:
        f.radius_miles = _to_number(m.group(1), m.group(2))
        f.near = m.group(3)
    else:
        m = t.take(rf"\b(?:near|around|close\s+to|in|by|nr\.?)\s+({places})\b")
        if m:
            f.near = m.group(1)
    if f.near:
        f.near = PLACE_ALIASES.get(f.near, f.near)
        m = t.take(rf"\b(?:within|in\s+a)\s+{_NUM}{_MILES}(?:\s+radius)?")
        if m:
            f.radius_miles = _to_number(m.group(1), m.group(2))
    else:
        # A place we don't know: "near Narnia", "within 20 miles of Truro".
        # ("in X" is not checked — too ambiguous: "in white", "in good condition".)
        m = t.take(
            rf"\b(?:near|close\s+to|around|within\s+{_NUM}{_MILES}\s+(?:of|from))\s+"
            rf"([a-z][a-z'\-]*(?:\s+[a-z][a-z'\-]*){{0,2}}?)"
            rf"(?=\s*(?:[,.;!?]|$|\b(?:{_STOPWORDS})\b))"
        )
        if m:
            f.unknown_place = m.group(3)  # groups 1-2 are the optional radius

    # --- mileage (before price, so "under 80k miles" isn't read as a price)
    m = t.take(rf"\b{_UNDER}\s+{_NUM}{_MILES}")
    if m:
        f.max_mileage = int(_to_number(m.group(1), m.group(2)))

    # --- year: "2019 or newer", "2019+", "from 2019", "newer than 2018"
    m = t.take(r"\b(?:newer\s+than|after)\s+((?:19|20)\d{2})\b")
    if m:
        f.min_year = int(m.group(1)) + 1
    else:
        m = (t.take(r"\b((?:19|20)\d{2})\s*(?:\+|or\s+(?:newer|later|above)|onwards?|and\s+(?:newer|later|up))")
             or t.take(r"\b(?:from|since|at\s+least)\s+((?:19|20)\d{2})\b(?!\s*,?\d)"))
        if m:
            f.min_year = int(m.group(1))

    # --- price: "between £10k and £20k", "£10k-£20k", "under £15,000", "over 5k"
    m = t.take(rf"\bbetween\s+{_NUM}\s+(?:and|to|-)\s+{_NUM}") or t.take(rf"{_NUM}\s*(?:-|to)\s*{_NUM}(?!{_MILES})")
    if m:
        f.min_price = _to_number(m.group(1), m.group(2))
        f.max_price = _to_number(m.group(3), m.group(4) or m.group(2))
    else:
        m = t.take(rf"\b{_UNDER}\s+{_NUM}(?!{_MILES})")
        if m:
            f.max_price = _to_number(m.group(1), m.group(2))
        m = t.take(rf"\b{_OVER}\s+{_NUM}(?!{_MILES})")
        if m:
            f.min_price = _to_number(m.group(1), m.group(2))

    # --- categories (before type words, so "pickup truck" doesn't mean type=truck)
    for pattern, slugs in CATEGORY_KEYWORDS:
        if t.take(rf"\b(?:{pattern})\b"):
            f.category.extend(s for s in slugs if s not in f.category)

    # --- fuel / gearbox
    for pattern, value in FUEL_KEYWORDS:
        if t.take(rf"\b(?:{pattern})\b"):
            f.fuel = value
            break
    for pattern, value in GEARBOX_KEYWORDS:
        if t.take(rf"\b(?:{pattern})\b"):
            f.gearbox = value
            break

    # --- vehicle type
    is_van = t.take(r"\bvans?\b") is not None
    is_truck = t.take(r"\b(?:trucks?|lorr(?:y|ies)|hgvs?|wagons?)\b") is not None
    if is_van != is_truck:  # only set when unambiguous
        f.type = "van" if is_van else "truck"

    return f
