"""MCP server entry point: registers tools and UI component resources.

Run from the project root:  python -m server.main

On startup, listings are fetched from the live API and cached in memory
(LISTINGS), falling back to data/listings.json if the fetch fails.
"""

import logging
import os
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import urlparse

import uvicorn
from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import CallToolResult, TextContent, ToolAnnotations
from pydantic import Field

from server.fetch import count_by_type, load_listings
from server.nlp import CATEGORY_LABELS, VAN_CATEGORY_SLUGS, category_slugs, normalise_fuel, normalise_gearbox, parse_query
from server.search import SearchFilters, resolve_place, search

logging.basicConfig(level=logging.INFO, format="%(message)s")
logging.getLogger("httpx").setLevel(logging.WARNING)  # hide per-request lines

# In-memory listing cache, loaded once at startup.
LISTINGS, LISTINGS_SOURCE = load_listings()
LISTINGS_BY_ID = {item["id"]: item for item in LISTINGS}
_counts = count_by_type(LISTINGS)
print(f"Loaded {_counts['van']} vans and {_counts['truck']} trucks ({LISTINGS_SOURCE})", flush=True)

ROOT = Path(__file__).resolve().parent.parent
# Bump the version whenever the widget HTML changes: ChatGPT caches by URI.
WIDGET_URI = "ui://widget/listing-cards-v4.html"
WIDGET_MIME = "text/html+skybridge"
WIDGET_HTML = (ROOT / "components" / "listing-cards.html").read_text(encoding="utf-8")

PORT = int(os.environ.get("PORT", "8000"))

# FastMCP enables DNS-rebinding protection on localhost, which rejects requests
# whose Host header isn't localhost (e.g. arriving via an ngrok tunnel).
# Either run ngrok with --host-header=rewrite, or list the tunnel hostname here:
#   MCP_ALLOWED_HOSTS=abc123.ngrok-free.app
_extra_hosts = [h.strip() for h in os.environ.get("MCP_ALLOWED_HOSTS", "").split(",") if h.strip()]

mcp = FastMCP(
    "commercialtrader",
    host="127.0.0.1",
    port=PORT,
    stateless_http=True,
    json_response=True,
    transport_security=TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=["127.0.0.1:*", "localhost:*", "[::1]:*", *_extra_hosts],
        allowed_origins=["http://127.0.0.1:*", "http://localhost:*", "http://[::1]:*"],
    ),
)

# The widget iframe runs under a strict CSP: image hosts must be listed in
# resource_domains or <img> loads are blocked. Listing images come from many
# dealer hosts, so the list is built from the data loaded at startup.
# ChatGPT caches this when the connector is added/refreshed — a host that first
# appears later won't render until the connector is refreshed.
_image_hosts = sorted(
    {"https://thecommercialtrader.com"}
    | {f"https://{urlparse(item['image']).netloc}" for item in LISTINGS if item.get("image")}
)

# redirect_domains lets window.openai.openExternal open listing pages directly.
WIDGET_META = {
    "openai/widgetDescription": "Cards showing commercial vehicle listings.",
    "openai/widgetPrefersBorder": True,
    "openai/widgetCSP": {
        "connect_domains": [],
        "resource_domains": _image_hosts,
        "redirect_domains": ["https://thecommercialtrader.com"],
    },
}


@mcp.resource(WIDGET_URI, name="listing-cards", mime_type=WIDGET_MIME, meta=WIDGET_META)
def listing_cards_widget() -> str:
    return WIDGET_HTML


# --- card formatting --------------------------------------------------------

MAX_RESULTS = 6


def _price_label(item: dict) -> str:
    return "POA" if item.get("price") is None else f"£{item['price']:,.0f}"


MISSING = "—"


def _card(item: dict) -> dict:
    """Display-ready card for the widget (keep structuredContent small).

    `specs` always has the same three slots so cards line up; unknown values are "—".
    """
    return {
        "id": item["id"],
        "title": item.get("title") or "Untitled listing",
        "price_label": _price_label(item),
        "specs": [
            ["Year", str(item["year"]) if item.get("year") else MISSING],
            ["Mileage", f"{item['mileage']:,}" if item.get("mileage") is not None else MISSING],
            ["Location", item.get("city") or item.get("region") or MISSING],
        ],
        "distance": f"{item['distance_miles']:.0f} miles away" if "distance_miles" in item else None,
        "image": item["image"],
        "url": item["url"],
    }


def _card_text(c: dict) -> str:
    """One-line summary of a card for the model."""
    bits = [f"{label} {value}" for label, value in c["specs"]]
    if c["distance"]:
        bits.append(c["distance"])
    return f"[id {c['id']}] {c['title']} — {c['price_label']} — {'; '.join(bits)} — {c['url']}"


# Appended to the text the model reads (not shown in the widget) so ChatGPT
# doesn't pad results with vehicles from other sources or general knowledge.
GROUNDING_NOTE = (
    "Only present the listings returned by this tool. Do not add, invent, or "
    "supplement with vehicles from other sources or from general knowledge. If "
    "there are few results, offer to widen the search instead of adding others."
)


def _message_result(message: str, model_note: str | None = None, **extra) -> CallToolResult:
    """`message` is shown to the user; `model_note` is extra text for the model only."""
    text = f"{message}\n{model_note}" if model_note else message
    return CallToolResult(
        content=[TextContent(type="text", text=text)],
        structuredContent={"listings": [], "message": message, **extra},
    )


def _describe(f: SearchFilters) -> str:
    """Human-readable summary of the applied filters."""
    parts = [x for x in (f.fuel, f.gearbox) if x]
    if f.category:
        # Show only the labels for the chosen type ("tipper" maps to both van and truck slugs).
        slugs = [s for s in f.category if not f.type or (s in VAN_CATEGORY_SLUGS) == (f.type == "van")]
        parts.append(" / ".join(CATEGORY_LABELS.get(s, s) for s in slugs or f.category))
    else:
        parts.append({"van": "vans", "truck": "trucks"}.get(f.type or "", "vehicles"))
    if f.min_price is not None:
        parts.append(f"from £{f.min_price:,.0f}")
    if f.max_price is not None:
        parts.append(f"under £{f.max_price:,.0f}")
    if f.min_year:
        parts.append(f"{f.min_year} or newer")
    if f.max_mileage is not None:
        parts.append(f"under {f.max_mileage:,} miles")
    if f.near:
        where = f.near.title()
        parts.append(f"within {f.radius_miles:.0f} miles of {where}" if f.radius_miles else f"near {where}")
    return " ".join(parts)


SUPPORTED_PLACES_HINT = ", ".join(
    p.title() for p in ["london", "birmingham", "manchester", "leeds", "bristol", "glasgow", "cardiff", "liverpool"]
)


# --- tools --------------------------------------------------------------------

LISTING_TOOL_META = {"openai/outputTemplate": WIDGET_URI}


@mcp.tool(
    name="search_listings",
    title="Search vans and trucks",
    description=(
        "Search used commercial vans and trucks for sale on The Commercial Trader (UK) "
        "and show them as listing cards. Pass the user's request verbatim in `query`; "
        "also set any structured fields you are confident about — they override what "
        "is parsed from `query`. Prices are GBP. `near` must be a UK town/city."
    ),
    annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False, openWorldHint=False),
    meta={
        **LISTING_TOOL_META,
        "openai/toolInvocation/invoking": "Searching listings…",
        "openai/toolInvocation/invoked": "Found listings",
    },
)
def search_listings(
    query: Annotated[str | None, Field(description="The user's search in their own words, e.g. 'Luton vans under £15,000 near Bristol'.")] = None,
    type: Annotated[Literal["van", "truck"] | None, Field(description="Vehicle type.")] = None,
    min_price: Annotated[float | None, Field(description="Minimum price in GBP.")] = None,
    max_price: Annotated[float | None, Field(description="Maximum price in GBP. Excludes price-on-application (POA) listings.")] = None,
    category: Annotated[str | None, Field(description=(
        "Body type, e.g. luton, panel, tipper, dropside, box, refrigerated, crew, pickup, "
        "curtain side, tractor unit, flatbed, crane, tanker."))] = None,
    min_year: Annotated[int | None, Field(description="Oldest acceptable registration year.")] = None,
    max_mileage: Annotated[int | None, Field(description="Maximum mileage in miles.")] = None,
    fuel: Annotated[str | None, Field(description="diesel, petrol, electric or hybrid.")] = None,
    gearbox: Annotated[str | None, Field(description="manual, automatic or semi-automatic.")] = None,
    near: Annotated[str | None, Field(description="UK town or city to sort results by distance from.")] = None,
    radius_miles: Annotated[float | None, Field(description="Only show listings within this many miles of `near`.")] = None,
    limit: Annotated[int, Field(description=f"Number of results, 1-{MAX_RESULTS}.")] = MAX_RESULTS,
) -> CallToolResult:
    # Parse the free text first, then let explicit arguments override it.
    f = parse_query(query or "")
    f.limit = max(1, min(limit, MAX_RESULTS))
    if type:
        f.type = type
    if min_price is not None:
        f.min_price = min_price
    if max_price is not None:
        f.max_price = max_price
    if min_year is not None:
        f.min_year = min_year
    if max_mileage is not None:
        f.max_mileage = max_mileage
    if radius_miles is not None:
        f.radius_miles = radius_miles
    if category:
        slugs = category_slugs(category)
        if not slugs:
            return _message_result(
                f"I don't recognise the body type '{category}'. Try e.g. Luton, panel, tipper, "
                "dropside, box, refrigerated, curtain side or tractor unit."
            )
        f.category = slugs
    if fuel:
        f.fuel = normalise_fuel(fuel) or fuel.lower()
    if gearbox:
        f.gearbox = normalise_gearbox(gearbox) or gearbox.lower()
    if near:
        if resolve_place(near):
            f.near, f.unknown_place = near.lower(), None
        else:
            f.unknown_place = near

    if f.unknown_place:
        return _message_result(
            f"Sorry, I don't recognise '{f.unknown_place.title()}' as a location yet. "
            f"Try a major UK city such as {SUPPORTED_PLACES_HINT}.",
            unknown_place=f.unknown_place,
        )

    results = search(LISTINGS, f)
    summary = _describe(f)
    if not results:
        return _message_result(
            f"No listings found for {summary}. Try a higher price, a wider area, or fewer filters.",
            model_note=GROUNDING_NOTE,
            filters=summary,
        )

    cards = [_card(r) for r in results]
    lines = [f"Showing {len(cards)} listing(s) for {summary}:"]
    lines += [
        f"{i}. {_card_text(c)}" for i, c in enumerate(cards, 1)
    ]
    lines.append("Use these ids with compare_listings to compare listings side by side.")
    lines.append(GROUNDING_NOTE)
    return CallToolResult(
        content=[TextContent(type="text", text="\n".join(lines))],
        structuredContent={"listings": cards, "filters": summary},
    )


MAX_COMPARE = 3


def _compare_column(item: dict) -> dict:
    """One column of the comparison table; every field is a display string."""
    return {
        "id": item["id"],
        "image": item["image"],
        "url": item["url"],
        "title": item.get("title") or "Untitled listing",
        "price": _price_label(item),
        "year": str(item["year"]) if item.get("year") else MISSING,
        "mileage": f"{item['mileage']:,} miles" if item.get("mileage") is not None else MISSING,
        "fuel": item.get("fuel") or MISSING,
        "gearbox": item.get("gearbox") or MISSING,
        "location": ", ".join(dict.fromkeys(x for x in (item.get("city"), item.get("region")) if x)) or MISSING,
    }


def _parse_id(raw: int | str) -> int | str:
    try:
        return int(str(raw).strip().lstrip("#"))
    except ValueError:
        return str(raw).strip()


@mcp.tool(
    name="compare_listings",
    title="Compare listings",
    description=(
        "Compare 2-3 vans/trucks side by side (price, year, mileage, fuel, gearbox, location). "
        "Pass listing ids from a previous search_listings result — e.g. for 'compare the "
        "first two', pass the ids of results 1 and 2."
    ),
    annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False, openWorldHint=False),
    meta={
        **LISTING_TOOL_META,
        "openai/toolInvocation/invoking": "Comparing listings…",
        "openai/toolInvocation/invoked": "Compared listings",
    },
)
def compare_listings(
    ids: Annotated[list[int | str], Field(description=f"2-{MAX_COMPARE} listing ids from search_listings results.")],
) -> CallToolResult:
    wanted = list(dict.fromkeys(_parse_id(i) for i in ids))  # dedupe, keep order
    extra = wanted[MAX_COMPARE:]
    wanted = wanted[:MAX_COMPARE]
    found = [LISTINGS_BY_ID[i] for i in wanted if i in LISTINGS_BY_ID]
    missing = [i for i in wanted if i not in LISTINGS_BY_ID]

    notes = []
    if missing:
        notes.append(f"Not found (skipped): {', '.join(map(str, missing))}.")
    if extra:
        notes.append(f"Only {MAX_COMPARE} listings can be compared; ignored {', '.join(map(str, extra))}.")

    if len(found) < 2:
        shown = f" Only found {found[0]['id']}." if found else ""
        return _message_result(
            " ".join(notes + [f"Need at least two valid listing ids to compare.{shown} "
                              "Run a search first and use the ids from its results."]),
            view="compare",
        )

    columns = [_compare_column(item) for item in found]
    if notes:
        notes.append(f"Comparing {', '.join(str(c['id']) for c in columns)}.")
    note = " ".join(notes) or None

    rows = [("Price", "price"), ("Year", "year"), ("Mileage", "mileage"), ("Fuel", "fuel"),
            ("Gearbox", "gearbox"), ("Location", "location")]
    lines = [f"Comparing {len(columns)} listings:"]
    for c in columns:
        lines.append(f"- [id {c['id']}] {c['title']}: " + "; ".join(f"{label} {c[key]}" for label, key in rows)
                     + f"; {c['url']}")
    if note:
        lines.insert(0, note)
    lines.append(GROUNDING_NOTE)

    return CallToolResult(
        content=[TextContent(type="text", text="\n".join(lines))],
        structuredContent={"view": "compare", "columns": columns, "message": note},
    )


app = mcp.streamable_http_app()  # serves MCP at /mcp

if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=PORT)
