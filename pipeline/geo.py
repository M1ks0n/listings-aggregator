"""Map data: how precise each listing's point is, one point per apartment, tram tracks.

Portals do not say how precise their coordinates are, so the level is estimated:
  exact  - a street is known (or the seller set a pin) and no other apartment sits on the same point
  approx - the point is the middle of a street / housing estate: drawn as a circle of `radius` metres
  area   - only the district (or just the city) is known: not drawn on the map
"""
import json
import math
import re
import urllib.parse
import urllib.request

from dedupe import street_key
from normalize import PORTAL_ORDER

RANK = {"exact": 0, "approx": 1, "area": 2}
OVERPASS = "https://overpass-api.de/api/interpreter"
# every tram track and stop in Krakow, also tracks under construction and lines OpenStreetMap
# marks as temporarily out of use (e.g. during a renovation; drawn like the other tracks)
TRAM_QUERY = """[out:json][timeout:90];
area["name"="Kraków"]["admin_level"="8"]->.a;
(way["railway"="tram"]["service"!~"yard|siding"](area.a);
 way["railway"="disused"]["disused"="tram"](area.a);
 way["disused:railway"="tram"](area.a);
 way["railway"="construction"]["construction"="tram"](area.a);
 node["railway"="tram_stop"](area.a););
out geom;"""


def _point(l):
    return round(l["lat"], 5), round(l["lon"], 5)


def mark_precision(listings):
    """Sets l['_geo'] = (level, radius in metres or None) on every listing."""
    by_point = {}
    for l in listings:
        if l.get("lat") is not None and l.get("lon") is not None:
            by_point.setdefault(_point(l), []).append(l)
    for l in listings:
        if l.get("_addr"):  # point found from the address in the description (address.py)
            l["_geo"] = l["_addr"]
            continue
        if l.get("lat") is None or l.get("lon") is None:
            l["_geo"] = ("area", None)
            continue
        here = by_point[_point(l)]
        flats = {m.get("cluster_id") or m["id"] for m in here}
        streets = {street_key(m.get("street")) for m in here if m.get("street")}
        has_street = bool(l.get("street"))
        if not l.get("geo_exact"):
            # OLX gives the middle of a neighbourhood; other portals fall back to the city centre
            l["_geo"] = ("approx", 1000) if l["portal"] == "olx" else ("area", None)
        elif not has_street and l["portal"] != "olx":
            l["_geo"] = ("approx", 700)   # middle of the named part of a district
        elif len(flats) >= 2:
            # several different apartments on one point: middle of a street or of an estate
            l["_geo"] = ("approx", 300 if len(streets) <= 1 else 600)
        else:
            l["_geo"] = ("exact", None)


def apartment_point(members):
    """Best point among the listings of one apartment: (lat, lon, level, radius)."""
    best = min(members, key=lambda m: (RANK[m["_geo"][0]], m["_geo"][1] or 0,
                                        PORTAL_ORDER.get(m["portal"], 9)))
    level, radius = best["_geo"]
    return best.get("lat"), best.get("lon"), level, radius


def add_points(clusters, listings):
    """Adds lat, lon, geo_precision and geo_radius to every apartment row."""
    mark_precision(listings)
    groups = {}
    for l in listings:
        groups.setdefault(l["cluster_id"], []).append(l)
    for c in clusters:
        c["lat"], c["lon"], c["geo_precision"], c["geo_radius"] = apartment_point(groups[c["cluster_id"]])


def _metres(lat1, lon1, lat2, lon2):
    """Distance in a straight line between two points, in metres."""
    p1, p2 = math.radians(lat1), math.radians(lat2)
    h = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lon2 - lon1) / 2) ** 2
    return 6371000 * 2 * math.asin(math.sqrt(h))


def add_tram_distance(clusters, trams):
    """Adds tram_m (metres in a straight line) and tram_stop (name of the nearest stop).

    Only for apartments with an exact point; for rough locations the number would be a guess.
    Without the tram layer nothing is set, so the values already stored stay as they are.
    """
    stops = [(f["geometry"]["coordinates"][1], f["geometry"]["coordinates"][0], f["properties"].get("name"))
             for f in (trams or {}).get("features", []) if f.get("properties", {}).get("kind") == "stop"]
    if not stops:
        return
    for c in clusters:
        c["tram_m"], c["tram_stop"] = None, None
        if c.get("geo_precision") != "exact" or c.get("lat") is None or c.get("lon") is None:
            continue
        dist, name = min(((_metres(c["lat"], c["lon"], la, lo), n) for la, lo, n in stops), key=lambda x: x[0])
        # stop names carry a platform number ("Rondo Mogilskie 02"), which says nothing to a reader
        c["tram_m"], c["tram_stop"] = int(round(dist)), re.sub(r"\s+\d{2}$", "", name or "") or None


def fetch_trams(timeout_s=120):
    """Tram tracks and stops from OpenStreetMap as a small GeoJSON (ODbL, (c) OpenStreetMap contributors)."""
    req = urllib.request.Request(OVERPASS, data=urllib.parse.urlencode({"data": TRAM_QUERY}).encode(),
                                 headers={"User-Agent": "listings-aggregator (private map of tram lines)"})
    with urllib.request.urlopen(req, timeout=timeout_s) as resp:
        data = json.loads(resp.read().decode())
    features, stops = [], {}
    for el in data.get("elements", []):
        tags = el.get("tags") or {}
        if el["type"] == "way" and el.get("geometry"):
            line = [[round(p["lon"], 5), round(p["lat"], 5)] for p in el["geometry"]]
            kind = "construction" if tags.get("railway") == "construction" else "track"
            features.append({"type": "Feature", "properties": {"kind": kind},
                             "geometry": {"type": "LineString", "coordinates": line}})
        elif el["type"] == "node" and tags.get("name"):
            stops.setdefault(tags["name"], []).append((el["lon"], el["lat"]))
    for name, pts in stops.items():  # one dot per stop name (platforms of one stop lie close together)
        groups = []
        for lon, lat in pts:
            for g in groups:
                if abs(g[0][0] - lon) < 0.003 and abs(g[0][1] - lat) < 0.002:
                    g.append((lon, lat))
                    break
            else:
                groups.append([(lon, lat)])
        for g in groups:
            features.append({"type": "Feature", "properties": {"kind": "stop", "name": name},
                             "geometry": {"type": "Point", "coordinates": [
                                 round(sum(p[0] for p in g) / len(g), 5),
                                 round(sum(p[1] for p in g) / len(g), 5)]}})
    if not any(f["properties"]["kind"] == "track" for f in features):
        raise RuntimeError("no tram tracks in the answer")
    return {"type": "FeatureCollection", "features": features}
