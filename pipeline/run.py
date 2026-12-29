"""Fetch new listings, classify, deduplicate and store everything in Supabase.

Environment:
  SEARCH_CONFIG         private JSON with searches, limits and the wanted area (GitHub secret)
  APIFY_TOKEN           Apify API token (GitHub secret)
  SUPABASE_URL          project URL (GitHub secret)
  SUPABASE_SECRET_KEY   server-side key (GitHub secret)
  MAX_ITEMS_OVERRIDE    optional, one number for every portal (first fill, manual runs)
  PORTALS               optional, comma separated subset of portals to fetch
  LOCAL_INPUT_DIR       optional, read <portal>.json files instead of calling Apify (tests)

Links added by hand on the page (manual_adds) are fetched in every run; PORTALS=manual fetches only them.

Full runs also read the pages of known listings for free (check.py): price changes, listings gone from
the portal and listings back again go to price_history, next to "added" for every new listing.

List mode (Otodom, Gratka, Adresowo, Nieruchomosci-online): the results page is read directly
(free) and the scraper is paid only for listings that are not in the database yet; when the page
cannot be read, the portal is fetched the usual way. "list_check": false in a portal's config
switches it off, "max_new" caps the paid listings per run (default 40, Nieruchomosci-online 15).

Catch-up: when every listing a portal returned was new (so more new ones were probably
left out), the same run fetches that portal once more with "catchup_items" (default 40).
"""
import datetime as dt
import json
import os
import re
import sys
import urllib.parse
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import address  # noqa: E402
from db import Supabase, details_row, listing_row  # noqa: E402
from check import check_pages, new_photos  # noqa: E402
import criteria  # noqa: E402
from dedupe import build_clusters, cluster  # noqa: E402
from geo import add_points, add_tram_distance, fetch_trams, mark_precision  # noqa: E402
from location import Locator  # noqa: E402
from manual import fetch_manual  # noqa: E402
from normalize import normalize  # noqa: E402
from sources import LIST_PORTALS, actor_input, estimate_cost, listed_offers, offer_key, run_actor  # noqa: E402

MAX_TRIES = 3  # how many runs may ask the scraper for a listed link that never comes back usable


def parse_ts(s):
    if not s:
        return None
    return dt.datetime.fromisoformat(str(s).replace("Z", "+00:00"))


def search_limits(cfg):
    """Price cap and minimal area: from the config, else read from the search links in it."""
    max_price, min_area = cfg.get("max_price"), cfg.get("min_area")
    urls = " ".join(urllib.parse.unquote(str(p.get("url", ""))) for p in cfg.get("portals", {}).values())
    if not max_price:
        m = re.search(r"filter_float_price:to\]=(\d+)", urls)
        max_price = float(m.group(1)) if m else None
    if not min_area:
        m = re.search(r"filter_float_m:from\]=(\d+)", urls)
        min_area = float(m.group(1)) if m else None
    return max_price, min_area


def refresh_trams(db, now, max_age_days=7):
    """Tram tracks for the map, refreshed weekly; a failure never stops the run."""
    try:
        rows = db._req("GET", "map_layers?select=updated_at&key=eq.trams")
        if rows and (now - parse_ts(rows[0]["updated_at"])).days < max_age_days:
            return
        db.upsert("map_layers", [{"key": "trams", "geojson": fetch_trams(), "updated_at": now.isoformat()}], "key")
        print("tram tracks refreshed")
    except Exception as e:
        print(f"tram tracks not refreshed: {type(e).__name__}: {str(e)[:150]}")


def main():
    cfg = json.loads(os.environ["SEARCH_CONFIG"])
    if os.environ.get("OTODOM_URL") and "otodom" in cfg.get("portals", {}):
        cfg["portals"]["otodom"]["url"] = os.environ["OTODOM_URL"]  # search link kept as its own secret
    db = Supabase(os.environ["SUPABASE_URL"], os.environ["SUPABASE_SECRET_KEY"])
    token = os.environ.get("APIFY_TOKEN")
    local_dir = os.environ.get("LOCAL_INPUT_DIR")
    override = int(os.environ["MAX_ITEMS_OVERRIDE"]) if os.environ.get("MAX_ITEMS_OVERRIDE") else None
    only = {p.strip() for p in os.environ.get("PORTALS", "").split(",") if p.strip()}
    if only == {"probe"}:  # free test of reading the result pages, nothing is scraped
        from probe import probe
        probe(cfg, db)
        return
    now = dt.datetime.now(dt.timezone.utc)
    run_started = now.isoformat()

    existing = {r["id"]: r for r in db.select_all("listings")}
    print(f"listings in database: {len(existing)}")

    tries, missed = {}, []
    try:
        tries = {(r["portal"], r["key"]): r["tries"] for r in db._req("GET", "list_tries?select=portal,key,tries") or []}
    except Exception as e:
        print(f"list_tries not loaded: {type(e).__name__}: {str(e)[:120]}")

    run_log, touched, details = [], {}, []
    for portal, pcfg in cfg["portals"].items():
        if only and portal not in only or not pcfg.get("enabled", True):
            continue
        max_items = override or pcfg.get("max_items", 20)
        note, ok, list_mode, asked = None, True, False, []
        try:
            raw = None
            if local_dir:
                raw = json.loads((Path(local_dir) / f"{portal}.json").read_text(encoding="utf-8"))
            elif portal in LIST_PORTALS and pcfg.get("list_check", True) and not override:
                try:
                    listed = listed_offers(portal, pcfg["url"])
                    have = {offer_key(portal, r["url"]) for r in existing.values() if r["portal"] == portal}
                    fresh = [o for o in listed if o[0] not in have and tries.get((portal, o[0]), 0) < MAX_TRIES]
                    fresh = fresh[:pcfg.get("max_new", 15 if portal == "nol" else 40)]
                    raw = run_actor(token, pcfg["actor"],
                                    {"startUrls": [{"url": u} for _, u, _ in fresh], "maxItems": 2 * len(fresh),
                                     "extractDetails": True},
                                    round(estimate_cost(portal, len(fresh)) * 2, 3)) if fresh else []
                    raw = [r for r in raw if not r.get("noResults")]  # Gratka adds an empty "search" item
                    if portal == "adresowo":  # keep the numeric ids that the search mode gave so far
                        ids = {k: pid for k, _, pid in fresh if pid}
                        for r in raw:
                            pid = ids.get(offer_key(portal, r.get("propertyUrl")))
                            if pid:
                                r["offerId"] = pid
                    list_mode, note = True, f"lista: {len(listed)} ofert, nowych {len(fresh)}"
                    asked = [k for k, _, _ in fresh]
                    if have and not any(o[0] in have for o in listed):
                        note += "; mozliwa luka: zadna oferta z listy nie byla znana"
                except Exception as e:
                    raw, note = None, f"lista niedostepna ({type(e).__name__}: {str(e)[:80]}), pobrano zwykla droga"
            if raw is None:
                last = parse_ts(db.last_run_at(portal)) if portal == "olx" else None
                inp = actor_input(portal, pcfg, max_items, last)
                cap = pcfg.get("max_charge_usd", round(estimate_cost(portal, max_items) * 1.5, 3))
                raw = run_actor(token, pcfg["actor"], inp, cap)
        except Exception as e:  # keep going with the other portals
            raw, ok, note = [], False, f"blad: {type(e).__name__}: {str(e)[:200]}"
        rows = normalize(portal, raw)
        if list_mode and asked:  # links the scraper gave nothing usable for: after MAX_TRIES they are left alone
            got = {offer_key(portal, r["url"]) for r in rows}
            missed += [{"portal": portal, "key": k, "tries": tries.get((portal, k), 0) + 1, "last_try": run_started}
                       for k in asked if k not in got]
        new = [r for r in rows if r["id"] not in existing]
        known_from_portal = any(r["portal"] == portal for r in existing.values())
        fetched, cost = len(raw), (0 if local_dir or (list_mode and not raw) else estimate_cost(portal, len(raw)))

        def all_new():
            return (ok and portal != "olx" and not list_mode and rows and len(raw) >= max_items
                    and not (len(rows) - len(new)) and known_from_portal)

        catchup = pcfg.get("catchup_items", 40)
        if all_new() and not local_dir and not override and catchup > max_items:
            try:
                inp = actor_input(portal, pcfg, catchup)
                raw = run_actor(token, pcfg["actor"], inp, round(estimate_cost(portal, catchup) * 1.5, 3))
                rows = normalize(portal, raw)
                new = [r for r in rows if r["id"] not in existing]
                fetched, cost = fetched + len(raw), cost + estimate_cost(portal, len(raw))
                note = f"dobrano: wszystkie {max_items} byly nowe, pobrano ponownie {len(raw)}"
                max_items = catchup
            except Exception as e:
                note = f"dobieranie nieudane: {type(e).__name__}: {str(e)[:150]}"
        if all_new():
            note = ((note + "; nadal ") if note and note.startswith("dobrano") else "") + \
                "mozliwa luka: wszystkie pobrane oferty byly nowe, warto zwiekszyc max_items lub catchup_items"
        for r in rows:
            old = existing.get(r["id"])
            if old:
                merged = dict(old)
                merged.update({k: v for k, v in r.items() if v is not None})
                if old.get("price") is not None and float(old["price"]) != float(r["price"]):
                    merged["prev_price"] = old["price"]
                merged["first_seen"] = old["first_seen"]
            else:
                merged = dict(r, first_seen=run_started)
            merged["last_seen"] = run_started
            touched[r["id"]] = merged
        details += [details_row(r, run_started) for r in rows]
        run_log.append({"portal": portal, "fetched": fetched, "new_listings": len(new),
                        "est_cost_usd": round(cost, 4),
                        "note": note, "ok": ok, "started_at": run_started})
        print(f"{portal}: fetched {fetched}, usable {len(rows)}, new {len(new)}" + (f" | {note}" if note else ""))

    if not local_dir and (not only or "manual" in only):
        rows, log = fetch_manual(db, cfg, token, existing, run_started)
        for r in rows:
            if r["id"] in touched:  # the same listing came from a search in this run
                touched[r["id"]]["manual"] = True
                continue
            if r["id"] in existing:  # known under a link that looked different
                touched[r["id"]] = dict(existing[r["id"]], manual=True)
                continue
            touched[r["id"]] = dict(r, first_seen=run_started, last_seen=run_started)
            details.append(details_row(r, run_started))
        if only == {"manual"}:  # a run of the queue alone is not a full fetch: keep "new since" where it was
            for e in log:
                e["ok"] = False
        run_log += log

    # copies, so that the comparison with "existing" below notices new clusters and locations
    all_listings = {k: dict(v) for k, v in existing.items()}
    all_listings.update(touched)
    listings = list(all_listings.values())

    events = []  # rows for price_history

    def event(l, kind, price, at=run_started):
        events.append({"listing_id": l["id"], "at": str(at), "event": kind, "price": price, "source": "tracker"})

    def moved(a, b):
        return a is not None and b is not None and abs(float(a) - float(b)) >= 1

    for l in listings:
        old = existing.get(l["id"])
        if not old:
            event(l, "added", l.get("price"), l.get("posted_at") or l.get("first_seen") or run_started)
        elif l["id"] in touched:  # seen again in a search or in the queue
            l["checked_at"] = run_started
            if moved(old.get("price"), l.get("price")):
                event(l, "price", l["price"])
            if old.get("status") == "ended":
                l["status"], l["ended_at"] = "active", None
                event(l, "resumed", l.get("price"))
    if not local_dir and not only:
        try:
            checked = check_pages([l for l in listings if l["id"] in existing and l["id"] not in touched], now)
            counts, photo_rows = {}, []
            for l, state, price, photos in checked:
                l["checked_at"] = run_started
                counts[state] = counts.get(state, 0) + 1
                photos = new_photos(l, state, photos)
                if photos:
                    l["image_url"], l["image_count"] = photos[0], len(photos)
                    photo_rows.append({"listing_id": l["id"], "images": photos})
                if state == "ended" and l.get("status") != "ended":
                    l["status"], l["ended_at"] = "ended", run_started
                    event(l, "ended", l.get("price"))
                elif state == "active":
                    if l.get("status") == "ended":
                        l["status"], l["ended_at"] = "active", None
                        event(l, "resumed", price or l.get("price"))
                    if moved(l.get("price"), price):
                        l["prev_price"], l["price"] = l["price"], price
                        event(l, "price", price)
            if photo_rows:  # only the photos: descriptions and costs in the same rows stay as they are
                db.upsert("listing_details", photo_rows, "listing_id", batch=100)
            if checked:
                run_log.append({"portal": "check", "fetched": len(checked), "new_listings": 0, "est_cost_usd": 0,
                                "note": ", ".join(f"{k or 'nieczytelne'}: {v}" for k, v in sorted(counts.items(), key=str))
                                + f"; zdarzen: {sum(1 for e in events if e['event'] != 'added')}"
                                + f"; odswiezone zdjecia: {len(photo_rows)}",
                                "ok": False, "started_at": run_started})
        except Exception as e:
            print(f"page check failed: {type(e).__name__}: {str(e)[:150]}")

    area = None
    try:
        rows = db._req("GET", "map_layers?select=geojson&key=eq.area")
        area = rows[0]["geojson"] if rows else None
    except Exception as e:
        print(f"area not loaded, using the district lists: {type(e).__name__}: {str(e)[:120]}")
    locator = Locator(cfg.get("location"), area)
    try:  # street or estate named only in the description: better than the portal's rough point
        address.apply(listings, address.load(db, run_started), locator.district_at)
    except Exception as e:
        print(f"described addresses not used: {type(e).__name__}: {str(e)[:150]}")
    mark_precision(listings)
    for l in listings:
        status, label = locator.classify(l)
        l["location_status"], l["location_label"] = status, label
        l["reject_reason"] = "parter" if l.get("floor") is not None and l["floor"] <= 0 else None

    assignment = cluster(listings)
    for l in listings:
        l["cluster_id"] = assignment[l["id"]]

    changed = []
    for l in listings:
        old = existing.get(l["id"])
        row = listing_row(l)
        if not old or any(str(old.get(k)) != str(row.get(k)) for k in row):
            changed.append(row)
    db.upsert("listings", changed, "id")
    db.upsert("listing_details", list({d["listing_id"]: d for d in details}.values()), "listing_id", batch=100)
    if events:
        try:
            db.upsert("price_history", list({(e["listing_id"], e["at"], e["event"]): e for e in events}.values()),
                      "listing_id,at,event")
        except Exception as e:
            print(f"price_history not saved: {type(e).__name__}: {str(e)[:150]}")

    max_price, min_area = search_limits(cfg)
    if not local_dir:  # summary of the criteria for the page, behind login
        criteria.save(db, cfg, max_price, min_area, now)
    clusters = build_clusters(listings, assignment, cfg.get("min_price_per_m2", 7000), max_price, min_area)
    add_points(clusters, listings)
    try:  # distance to the nearest tram stop, from the tram layer kept for the map
        rows = db._req("GET", "map_layers?select=geojson&key=eq.trams")
        add_tram_distance(clusters, rows[0]["geojson"] if rows else None)
    except Exception as e:
        print(f"tram distance not counted: {type(e).__name__}: {str(e)[:120]}")
    for c in clusters:
        c["updated_at"] = run_started
    db.upsert("clusters", clusters, "cluster_id")
    db.delete_where("clusters", "updated_at=lt." + run_started.replace("+", "%2B"))
    if run_log:
        db.insert("runs", run_log)
    if missed:
        try:
            db.upsert("list_tries", missed, "portal,key")
        except Exception as e:
            print(f"list_tries not saved: {type(e).__name__}: {str(e)[:120]}")
    refresh_trams(db, now)

    visible = sum(1 for c in clusters if not c["reject_reason"])
    print(f"saved {len(changed)} listing rows, {len(clusters)} apartments ({visible} visible)")
    print(f"estimated Apify cost of this run: {sum(r['est_cost_usd'] for r in run_log):.3f} USD")


if __name__ == "__main__":
    main()
