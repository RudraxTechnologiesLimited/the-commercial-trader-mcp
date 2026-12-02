# Commercial Trader for ChatGPT

A ChatGPT app that lets people search used vans and trucks for sale on
[The Commercial Trader](https://thecommercialtrader.com) in plain English, see
the results as image cards, and compare listings side by side.

It is an MCP server built on the OpenAI Apps SDK (Python, FastMCP). On startup
it loads listings from the site's public WordPress API, keeps them in memory,
and serves an HTML widget that ChatGPT renders inline.

## Run it

Requires Python 3.11+ and [ngrok](https://ngrok.com/download).

**One-time setup** (from the project root):

```bash
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
```

**Terminal 1: start the server** (port 8000):

```bash
cd commercialtrader-app
source venv/bin/activate
python -m server.main
```

Startup fetches the full catalogue (about 4,000 listings) from the live site,
which takes about 1.5–2 minutes. Wait for these lines:

```
Loaded 2418 vans and 1568 trucks (live)
Uvicorn running on http://127.0.0.1:8000
```

If the site is unreachable, the server falls back to `data/listings.json` and
prints `(cache)` instead of `(live)`.

**Terminal 2: expose it over HTTPS:**

```bash
ngrok http 8000 --host-header=rewrite
```

Copy the `https://….ngrok-free.app` forwarding URL. Keep `--host-header=rewrite`:
without it, the server rejects tunnelled requests with `421 Misdirected Request`.
The alternative is `MCP_ALLOWED_HOSTS=<your-ngrok-host> python -m server.main`.

## Add it to ChatGPT

1. Go to **chatgpt.com/plugins**, click **+**, then **Add custom MCP server**.
2. Name it (e.g. *Commercial Trader*). For the URL, enter your ngrok URL with
   `/mcp` on the end, e.g. `https://abc123.ngrok-free.app/mcp`. Choose no
   authentication.
3. Accept the warning and create it.
4. In a new chat, enable the app and ask a question (see the demo questions below).

**Refresh the connector** (the **Refresh** action on the connection) whenever you:

- restart ngrok on a free plan, because the URL changes, so update it as well;
- change a tool or the widget, because ChatGPT caches them;
- restart the server after the listings changed, because the list of allowed
  image hosts is built at startup.

## Tools

### `search_listings`

Searches vans and trucks and shows up to 6 listing cards. Each card has the
image, price (or *POA*), title, year / mileage / location, the distance when a
place was given, and a **View listing** button that opens the real page.

ChatGPT passes the user's words in `query`, which is parsed into filters. It can
also set structured fields, which override the parsed values: `type`,
`min_price`, `max_price`, `category`, `min_year`, `max_mileage`, `fuel`,
`gearbox`, `near`, `radius_miles` and `limit`.

- A place that isn't recognised gets a "location not recognised" reply listing
  some supported cities. The search does not run without it.
- No matches gets a friendly "no listings found" reply.

### `compare_listings`

Takes 2–3 listing ids from a search and shows them in a side-by-side table:
price, title, year, mileage, fuel, gearbox and location, in aligned rows.
Unknown ids are skipped with a note. In practice users just say "compare the
first two", and ChatGPT picks the ids from the previous search.

## Demo questions

Each of these returns a full row of 6 cards with the current data:

**Vans**
- Panel vans under £20,000 near London
- Automatic vans 2020 or newer
- Diesel vans under 60k miles near Leeds
- Manual vans between £8k and £15k near Sheffield
- Crew vans near Cardiff
- Pickups near Birmingham
- Refrigerated vans near Manchester

**Trucks**
- Trucks under £30,000 near Bristol
- Tractor units near Manchester
- Curtain side trucks near Birmingham
- Trucks 2018 or newer near Glasgow

**Follow-ups after a search**
- Compare the first two
- Compare the first three
- Which of these has the lowest mileage?

For the best-looking demo, use the van questions. Van listings usually have
mileage, fuel and gearbox. Most truck listings leave those blank, so truck cards
and comparisons show more "—".

## How it works

```
data/listings.json   saved copy of the last successful fetch (startup fallback)
server/
  main.py            MCP server: tools, widget resource, startup data load
  fetch.py           pulls and normalises listings from the site API
  search.py          filtering, distance ranking (haversine), UK city list
  nlp.py             turns "Luton vans under £15k near Bristol" into filters
components/
  listing-cards.html the widget: card row and comparison table
scripts/
  test_search.py     run example queries against data/listings.json
```

- **Data:** `fetch.py` pages through every van and truck on the site. It skips listings with
  no image, a "no image" placeholder, or no price (unless the price is *POA*).
  Truck mileages under 1,000 are treated as unknown, because many sellers enter
  thousands of km. Run `python -m server.fetch` to refresh `data/listings.json`
  by hand. A GitHub Actions workflow (`fetch-data.yml`) also refreshes it daily
  and deploys it to the server.
- **Location:** distances are measured from about 40 major UK towns and cities
  (see `UK_PLACES` in `search.py`). "near X", "around X", "in X" and "within
  N miles of X" are understood.
- **Filters:** when a filter is set, listings with that field unknown are
  excluded. *POA* listings are excluded whenever a maximum price is set.
- **Testing without ChatGPT:** `python scripts/test_search.py "your query"`.

## Known limitations

- Fetching the full catalogue makes startup slow (about 1.5–2 minutes) when
  the live site is reachable. Each page of 100 listings takes about 2–3 seconds.
- Places outside the built-in city list aren't recognised.
- Images come from many dealer hosts. If a new host appears after the connector
  was last refreshed, its images won't load until you refresh again.
- The `mcp` package is pinned below version 2 (`mcp<2`), because the Apps SDK
  examples use the v1 `FastMCP` API.
