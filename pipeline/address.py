"""Address of the apartment read from the listing text; it goes before the address given by the portal.

OLX never gives a street and puts the point somewhere in the district the seller picked, which can
be wrong. costs.py asks the model for the address together with the extra costs (from_model) and
saves it in described_addresses; run.py turns it into a point with OpenStreetMap's free search
(Nominatim, at most one request per second) and uses it instead of the portal's point (apply).

A house number found on the map gives an exact point; a street or estate alone gives a circle.
When the text names just the street the portal gives too, the portal's point stays (it is finer).
A street too long for a circle to say anything only gets its name, the point stays as it was.
"""
import json
import math
import re
import time
import urllib.parse
import urllib.request

from dedupe import _dist_m, street_key
from normalize import plain

SEARCH = "https://nominatim.openstreetmap.org/search?"
MAX_RADIUS, MIN_RADIUS, PER_RUN = 1200, 200, 60


def from_model(listing_id, title, description, portal_street, out, model):
    """Takes the address fields out of the model's answer; returns a table row or None.
    The quote must really be in the listing and mention the street, else the address is dropped."""
    street, number, quote = (str(out.pop(k, None) or "").strip()
                             for k in ("address_street", "address_number", "address_quote"))
    if not street or not quote:
        return None
    text = _flat(f"{title or ''} {description or ''}")
    key = street_key(street) or plain(street)
    if _flat(quote) not in text or key[:4] not in _flat(quote):
        return None
    if number and not re.search(r"\d", number) or number and _flat(number) not in _flat(quote):
        number = ""
    return {"listing_id": listing_id, "street": street, "number": number or None, "quote": quote[:300],
            "portal_street": portal_street,
            "source": model, "lat": None, "lon": None, "radius": None, "geocoded_at": None}


def _flat(s):
    return re.sub(r"\s+", " ", plain(str(s))).strip()


def _ask(q, **extra):
    url = SEARCH + urllib.parse.urlencode({"format": "jsonv2", "addressdetails": 1, "countrycodes": "pl", "q": q, **extra})
    req = urllib.request.Request(url, headers={"User-Agent": "listings-aggregator (private, github.com/M1ks0n)",
                                               "Accept-Language": "pl"})
    for attempt in range(3):
        time.sleep(1.1 + 5 * attempt)
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                found = json.loads(resp.read().decode())
            break
        except Exception:
            if attempt == 2:
                raise
    return [r for r in found if (r.get("address") or {}).get("city") == "Kraków"]


def geocode(street, number=None):
    """(lat, lon, radius): radius None = the building itself; (None, None, None) = no useful point."""
    name = re.sub(r"^ul\.?\s+", "", street)
    name = re.sub(r"^os\.?\s+", "osiedle ", name)
    name = re.sub(r"^al\.?\s+", "aleja ", name)
    if number:
        for r in _ask(f"{name} {number}, Kraków"):
            if plain(r["address"].get("house_number") or "").replace(" ", "") == plain(number).replace(" ", ""):
                return float(r["lat"]), float(r["lon"]), None
    key = street_key(street) or plain(name)
    boxes, dot, estate = [], None, name.startswith("osiedle ")
    for r in _ask(f"{name}, Kraków", dedupe=0, limit=40):
        if key not in plain(r.get("name") or ""):
            continue
        if estate and r.get("category") == "place" and r.get("osm_type") == "node":
            dot = float(r["lat"]), float(r["lon"]), 500  # an estate marked with a single point, its box means nothing
        elif r.get("category") in (("highway", "place", "landuse", "boundary") if estate else ("highway",)):
            boxes.append([float(x) for x in r["boundingbox"]])
    if not boxes:
        return dot or (None, None, None)
    s, n = min(b[0] for b in boxes), max(b[1] for b in boxes)
    w, e = min(b[2] for b in boxes), max(b[3] for b in boxes)
    radius = math.hypot((n - s) * 111200, (e - w) * 71500) / 2
    if radius > MAX_RADIUS:
        return dot or (None, None, None)
    return round((s + n) / 2, 6), round((w + e) / 2, 6), max(MIN_RADIUS, int(math.ceil(radius / 50) * 50))


def load(db, now):
    """All saved addresses, {listing_id: row}; the new ones are looked up on the map first."""
    rows = db._req("GET", "described_addresses?select=*") or []
    done = []
    for r in [r for r in rows if not r.get("geocoded_at")][:PER_RUN]:
        try:
            r["lat"], r["lon"], r["radius"] = geocode(r["street"], r.get("number"))
        except Exception as e:  # the search did not answer: try again in the next run
            print(f"address {r['listing_id']}: {type(e).__name__}: {str(e)[:100]}")
            continue
        r["geocoded_at"] = now
        done.append(r)
    if done:
        db.upsert("described_addresses", done, "listing_id")
        print(f"addresses from descriptions looked up: {len(done)}, "
              f"with a building: {sum(1 for r in done if r['lat'] and not r['radius'])}")
    return {r["listing_id"]: r for r in rows}


def apply(listings, rows, district_at):
    """Puts the described address into the listings (in every run, as a new fetch brings the portal's point back)."""
    for l in listings:
        r = rows.get(l["id"])
        if not r:
            continue
        shown = r["street"] + (f" {r['number']}" if r.get("number") else "")
        portal = r.get("portal_street")
        building = r.get("lat") is not None and not r.get("radius")
        if portal and street_key(portal) == street_key(r["street"]) and not building:
            continue  # both name the same street and the portal's point is finer than a circle
        l["street"] = shown
        l["_street_loose"] = not building  # too weak to join two listings as one apartment
        if r.get("lat") is None:
            if portal:  # another street than the portal's, but no point for it: do not trust the pin
                l["_addr"] = ("approx", MAX_RADIUS)
            continue
        if r.get("radius") and l.get("geo_exact") and (portal or l["portal"] == "olx"):
            d = _dist_m(l, r)  # a pin inside the circle agrees with the text and is finer, keep it
            if d is not None and d <= r["radius"]:
                continue
        l["lat"], l["lon"], l["geo_exact"] = r["lat"], r["lon"], not r.get("radius")
        l["_addr"] = ("approx", r["radius"]) if r.get("radius") else ("exact", None)
        district = district_at(r["lat"], r["lon"])
        if district and district != "poza Krakowem":
            l["district_raw"] = district
