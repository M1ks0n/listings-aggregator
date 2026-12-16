# listings-aggregator

Collects property listings from several portals (through Apify scrapers), merges
copies of the same property into one entry and stores the result in Supabase for a
small private web page.

## How it works

1. `.github/workflows/fetch.yml` runs `pipeline/run.py` on a schedule.
2. The pipeline runs one scraper per portal, normalises the results
   (`pipeline/normalize.py`), decides whether each listing is inside the wanted
   area (`pipeline/location.py`), groups copies of the same property
   (`pipeline/dedupe.py`) and writes listings and grouped properties to Supabase.
3. The page reads the grouped properties; only signed-in, allowed users can read data.

## Configuration

Nothing personal lives in this repository. Searches, item limits and the wanted
area are passed in the `SEARCH_CONFIG` secret, together with `APIFY_TOKEN`,
`SUPABASE_URL` and `SUPABASE_SECRET_KEY`.

## Data sources

District boundaries in `geo/` © OpenStreetMap contributors, ODbL 1.0.
