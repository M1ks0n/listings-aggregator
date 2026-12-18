"""Summary of the current search criteria for the page (the "i" next to the header).

The criteria live in the private config, so the summary goes to the database (map_layers, key
"criteria", readable only after login), never into the public code. Built on every full run:
  limits   - price cap and minimal area (as used by the filters), minimal price per m2
  portals  - which portals are fetched, with their search links
  area     - names of the locations picked in the Otodom search, grouped by district
Descriptions that the links cannot tell reliably (e.g. which sellers a portal shows) are kept by
hand under the key "criteria_notes" and are not touched here.
"""
import json
import re
import urllib.request

NAMES = {"otodom": "Otodom", "gratka": "Gratka", "olx": "OLX", "adresowo": "Adresowo", "nol": "Nieruchomosci-online"}


def otodom_locations(search_url, timeout_s=40):
    """[(district, [estates] or [] for the whole district)] picked in an Otodom search link."""
    url = search_url + ("&" if "?" in search_url else "?") + "limit=3"
    req = urllib.request.Request(url, headers={
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
                      "Chrome/131.0 Safari/537.36",
        "Accept": "text/html,application/xhtml+xml", "Accept-Language": "pl-PL,pl;q=0.9"})
    with urllib.request.urlopen(req, timeout=timeout_s) as resp:
        html = resp.read().decode("utf-8", "replace")
    m = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', html, re.S)
    data = json.loads(m.group(1))["props"]["pageProps"]["data"]["searchAds"] if m else {}
    groups = {}
    for loc in data.get("locationsObjects") or []:
        parts = [p.strip() for p in (loc.get("fullName") or loc.get("name") or "").split(",")]
        parts = [p for p in parts if p and p not in ("Kraków", "małopolskie")]
        if not parts:
            continue
        if len(parts) == 1:  # a whole district
            groups.setdefault(parts[0], set())
            groups[parts[0]].add(None)
        else:  # an estate, then its district
            groups.setdefault(parts[-1], set()).add(parts[0])
    out = []
    for district in sorted(groups):
        estates = groups[district]
        out.append({"district": district, "estates": [] if None in estates else sorted(estates)})
    return out


def build(cfg, max_price, min_area):
    portals = [{"portal": p, "name": NAMES.get(p, p), "url": c.get("url")}
               for p, c in cfg.get("portals", {}).items() if c.get("enabled", True)]
    area, area_note = None, None
    otodom = cfg.get("portals", {}).get("otodom", {}).get("url")
    if otodom:
        try:
            area = otodom_locations(otodom)
        except Exception as e:  # the rest of the summary is still worth saving
            area_note = f"{type(e).__name__}"
    return {"max_price": max_price, "min_area": min_area,
            "min_price_per_m2": cfg.get("min_price_per_m2", 7000),
            "portals": portals, "area": area, "area_error": area_note}


def save(db, cfg, max_price, min_area, now):
    """Never stops the run; when the area cannot be read, the last known list is kept."""
    try:
        summary = build(cfg, max_price, min_area)
        if summary["area"] is None:
            rows = db._req("GET", "map_layers?select=geojson&key=eq.criteria") or []
            if rows and rows[0]["geojson"].get("area"):
                summary["area"] = rows[0]["geojson"]["area"]
        db.upsert("map_layers", [{"key": "criteria", "geojson": summary, "updated_at": now.isoformat()}], "key")
        print(f"criteria saved ({len(summary['area'] or [])} districts)")
    except Exception as e:
        print(f"criteria not saved: {type(e).__name__}: {str(e)[:150]}")
