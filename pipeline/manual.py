"""Listing links added by hand on the page (table manual_adds), fetched at the next run.

Each pending link is sent to its portal's scraper as a single-listing start URL. A link the scraper
gives nothing usable for is tried once more at the next run and then marked as failed (the listing
was most likely removed from the portal). Listings added this way get manual = true, so their
apartment stays visible on the page even when a filter would hide it.
"""
from normalize import normalize
from sources import estimate_cost, offer_key, portal_of, run_actor

MAX_PER_RUN = 20  # links fetched in one run, so a long queue cannot eat the monthly credits at once
MAX_TRIES = 2


def _input(portal, urls):
    if portal == "olx":
        return {"mode": "urls", "country": "pl", "startUrls": [{"url": u} for u in urls],
                "maxItems": 2 * len(urls), "includePhones": False}
    return {"startUrls": [{"url": u} for u in urls], "maxItems": 2 * len(urls), "extractDetails": True}


def fetch_manual(db, cfg, token, existing, now_iso):
    """Returns (rows, run_log entries); updates the queue rows in the database."""
    try:
        queue = db._req("GET", f"manual_adds?select=id,url,portal,key,tries&status=eq.pending"
                               f"&order=created_at&limit={MAX_PER_RUN}") or []
    except Exception as e:
        print(f"manual_adds not loaded: {type(e).__name__}: {str(e)[:120]}")
        return [], []
    if not queue:
        return [], []
    known = {(r["portal"], offer_key(r["portal"], r["url"])): r["id"] for r in existing.values()}
    updates, rows, log, by_portal = [], [], [], {}
    for q in queue:
        portal = portal_of(q["url"])
        key = offer_key(portal, q["url"]) if portal else None
        if not portal or not key:
            updates.append((q["id"], {"status": "failed", "note": "nieobslugiwany link", "done_at": now_iso}))
        elif (portal, key) in known:
            updates.append((q["id"], {"status": "done", "listing_id": known[(portal, key)],
                                      "note": "bylo juz w bazie", "done_at": now_iso}))
        else:
            by_portal.setdefault(portal, []).append((q, key))
    for portal, items in by_portal.items():
        pcfg = cfg.get("portals", {}).get(portal) or {}
        note, raw = None, []
        try:
            if not pcfg.get("actor"):
                raise RuntimeError("brak scrapera w konfiguracji")
            urls = [q["url"].strip().split("#")[0] for q, _ in items]
            raw = run_actor(token, pcfg["actor"], _input(portal, urls), round(estimate_cost(portal, len(urls)) * 3, 3))
            raw = [r for r in raw if not r.get("noResults")]
        except Exception as e:
            note = f"blad: {type(e).__name__}: {str(e)[:150]}"
        got = {}
        for r in normalize(portal, raw):
            r["manual"] = True
            got.setdefault(offer_key(portal, r["url"]), r)
        for q, key in items:
            r = got.get(key)
            if r:
                rows.append(r)
                updates.append((q["id"], {"status": "done", "listing_id": r["id"], "tries": q["tries"] + 1,
                                          "note": None, "done_at": now_iso}))
            else:
                tries = q["tries"] + 1
                failed = tries >= MAX_TRIES and not note  # a scraper error does not use up the tries
                updates.append((q["id"], {"tries": tries if not note else q["tries"],
                                          "status": "failed" if failed else "pending",
                                          "note": note or ("ogloszenie nie zostalo pobrane, moglo zostac usuniete z portalu"
                                                           if failed else "nie pobrano, ponowna proba przy kolejnym pobraniu"),
                                          "done_at": now_iso if failed else None}))
        log.append({"portal": "manual:" + portal, "fetched": len(raw), "new_listings": sum(1 for q, k in items if k in got),
                    "est_cost_usd": round(estimate_cost(portal, len(raw)), 4) if raw else 0,
                    "note": f"dodane recznie: {len(items)} linkow" + (f"; {note}" if note else ""),
                    "ok": note is None, "started_at": now_iso})
        print(f"manual {portal}: asked {len(items)}, got {sum(1 for q, k in items if k in got)}" + (f" | {note}" if note else ""))
    for qid, patch in updates:
        try:
            db._req("PATCH", f"manual_adds?id=eq.{qid}", patch, extra={"Prefer": "return=minimal"})
        except Exception as e:
            print(f"manual_adds {qid} not updated: {type(e).__name__}: {str(e)[:120]}")
    return rows, log
