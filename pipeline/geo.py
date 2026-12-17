"""Map data: how precise each listing's point is, one point per apartment, tram tracks.

Portals do not say how precise their coordinates are, so the level is estimated:
  exact  - a street is known (or the seller set a pin) and no other apartment sits on the same point
  approx - the point is the middle of a street / housing estate: drawn as a circle of `radius` metres
  area   - only the district (or just the city) is known: not drawn on the map
"""
import json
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
