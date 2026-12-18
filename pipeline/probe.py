"""Free check: read the result pages and count listed offers that are not in the database.

Run by starting the fetch workflow with portals = "probe". Nothing is scraped or paid for;
one row per portal goes to `runs` with ok=false (so it never counts as a fetch) and the outcome in `note`.
"""
import datetime as dt

from sources import LIST_PORTALS, listed_offers, offer_key


def probe(cfg, db):
    existing = db.select_all("listings", "id,portal,url")
    now = dt.datetime.now(dt.timezone.utc).isoformat()
    rows = []
    for portal in LIST_PORTALS:
        url = (cfg.get("portals", {}).get(portal) or {}).get("url")
        if not url:
            continue
        have = {offer_key(portal, r["url"]) for r in existing if r["portal"] == portal}
        try:
            listed = listed_offers(portal, url)
            note = f"ofert na liscie {len(listed)}, w bazie {sum(1 for o in listed if o[0] in have)}"
        except Exception as e:
            note = f"lista niedostepna ({type(e).__name__}: {str(e)[:80]})"
        note = "test odczytu listy (nie liczy sie jako pobranie): " + note
        print(portal, note)
        rows.append({"portal": portal, "started_at": now, "ok": False, "fetched": 0, "new_listings": 0,
                     "est_cost_usd": 0, "note": note})
    if rows:
        db.insert("runs", rows)
