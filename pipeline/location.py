"""Decide whether a listing lies in the searched area: 'in', 'out' or 'unknown'.

When the area is drawn (map_layers 'area' in the database, one or more polygons), the
status comes from it: only a clearly outside apartment is 'out', every doubtful case
(rough point near the line, portal naming a district on the other side) stays 'unknown'.

Without a drawn area the private config decides (never in this file), e.g.
{
  "districts_in": ["<district>", ...],         # whole districts that are wanted
  "districts_out": ["<district>", ...],        # whole districts that are not
  "partial": {                                 # districts where only some parts are wanted
    "<district>": {"in": ["<name>", ...], "out": ["<name>", ...], "max_lon": 20.06}
  }
}
Inside a partial district the longest matching name wins, then the optional
longitude rule, otherwise the listing stays 'unknown'.
"""
import json
import math
from pathlib import Path

from normalize import plain

GEO = Path(__file__).resolve().parent.parent / "geo" / "krakow_districts.geojson"


def _rings(geom):
    if geom["type"] == "Polygon":
        return [geom["coordinates"]]
    return geom["coordinates"]


def _in_ring(x, y, ring):
    inside = False
    j = len(ring) - 1
    for i in range(len(ring)):
        xi, yi = ring[i]
        xj, yj = ring[j]
        if (yi > y) != (yj > y) and x < (xj - xi) * (y - yi) / (yj - yi) + xi:
            inside = not inside
        j = i
    return inside


def _in_polygon(x, y, polygon):
    if not _in_ring(x, y, polygon[0]):
        return False
    return not any(_in_ring(x, y, hole) for hole in polygon[1:])


KX, KY = 71500.0, 111200.0  # metres per degree of longitude / latitude around Krakow


def _polys(geom):
    return [geom["coordinates"]] if geom["type"] == "Polygon" else geom["coordinates"]


def _edge_m(x, y, polys):
    """Distance in metres from a point to the nearest edge of the polygons."""
    best = math.inf
    for poly in polys:
        for ring in poly:
            for (ax, ay), (bx, by) in zip(ring, ring[1:] + ring[:1]):
                ax, ay, bx, by = (ax - x) * KX, (ay - y) * KY, (bx - x) * KX, (by - y) * KY
                dx, dy = bx - ax, by - ay
                ln = dx * dx + dy * dy
                t = max(0.0, min(1.0, -(ax * dx + ay * dy) / ln)) if ln else 0.0
                best = min(best, math.hypot(ax + t * dx, ay + t * dy))
    return best


class Area:
    """The searched area drawn on the map (map_layers 'area'): one or more polygons."""

    def __init__(self, geojson):
        self.polys = [p for f in geojson["features"] for p in _polys(f["geometry"])]

    def inside(self, x, y):
        return any(_in_polygon(x, y, p) for p in self.polys)

    def edge_m(self, x, y):
        return _edge_m(x, y, self.polys)

    def relation(self, polys, tol=120):
        """'in', 'out' or 'partial' for a district; points within tol metres of an edge are ignored."""
        seen = set()
        for poly in polys:
            for x, y in poly[0]:
                if self.edge_m(x, y) > tol:
                    seen.add(self.inside(x, y))
        for poly in self.polys:
            for x, y in poly[0]:
                if any(_in_polygon(x, y, p) for p in polys) and _edge_m(x, y, polys) > tol:
                    seen.add("cut")
        if "cut" in seen or seen == {True, False}:
            return "partial"
        return "in" if seen == {True} else "out" if seen == {False} else "partial"


class Locator:
    def __init__(self, cfg, area=None):
        fc = json.loads(GEO.read_text(encoding="utf-8"))
        self.districts = [(f["properties"]["name"], _rings(f["geometry"])) for f in fc["features"]]
        self.names = {plain(n): n for n, _ in self.districts}
        self.cfg = cfg or {}
        self.d_in = {plain(x) for x in self.cfg.get("districts_in", [])}
        self.d_out = {plain(x) for x in self.cfg.get("districts_out", [])}
        self.partial = {plain(k): v for k, v in self.cfg.get("partial", {}).items()}
        self.area = Area(area) if area and area.get("features") else None
        self.district_rel = {n: self.area.relation(p) for n, p in self.districts} if self.area else {}

    def district_at(self, lat, lon):
        if lat is None or lon is None:
            return None
        for name, polys in self.districts:
            if any(_in_polygon(lon, lat, p) for p in polys):
                return name
        return "poza Krakowem"

    def district_from_text(self, text):
        t = plain(text).replace("-", " ")
        best = None
        for key, name in self.names.items():
            if key.replace("-", " ") in t and (best is None or len(key) > len(best[0])):
                best = (key, name)
        return best[1] if best else None

    def classify(self, listing):
        """Returns (status, label). If the coordinates and the portal's own district name
        lead to different answers (typical near a district border), the result is 'unknown'."""
        if self.area:
            return self._classify_area(listing)
        status, label = self._classify(listing)
        named = self.district_from_text(listing.get("district_raw") or "")
        if named and label and named != label and label != "poza Krakowem":
            alt, _ = self._classify(dict(listing, geo_exact=False, district_raw=named))
            if alt != status:
                return "unknown", f"{label} / {named}"
        return status, label

    def _classify(self, listing):
        district = None
        if listing.get("geo_exact"):
            district = self.district_at(listing.get("lat"), listing.get("lon"))
        if not district or district == "poza Krakowem":
            # coordinates missing, rough, or just outside the city line: trust a named district
            named = self.district_from_text(listing.get("district_raw") or "") \
                or self.district_from_text(listing.get("loc_text") or "")
            district = named or district
        if not district:
            return "unknown", None
        if district == "poza Krakowem":
            return "out", district
        key = plain(district)
        if not self.cfg:
            return "unknown", district
        if key in self.d_in:
            return "in", district
        if key in self.d_out:
            return "out", district
        rule = self.partial.get(key)
        if not rule:
            return "out", district
        # a portal that names the part of the district (Otodom: "District / Part") decides directly
        raw = listing.get("district_raw") or ""
        sub = plain(raw.split(" / ", 1)[1]) if " / " in raw else ""
        if sub:
            if any(plain(n) == sub for n in rule.get("in", [])):
                return "in", district
            if any(plain(n) == sub for n in rule.get("out", [])):
                return "out", district
        # otherwise look for part names in the text, with the district's own name removed
        text = plain(" ".join(str(x) for x in [raw, listing.get("loc_text")] if x))
        if "-" in key or " " in key:  # a two-part district name would otherwise match its own parts
            for variant in {key, key.replace("-", " "), key.replace("-", " - ")}:
                text = text.replace(variant, " ")
        hits = [(len(plain(n)), "in") for n in rule.get("in", []) if plain(n) != key and plain(n) in text]
        hits += [(len(plain(n)), "out") for n in rule.get("out", []) if plain(n) in text]
        if hits:
            hits.sort(reverse=True)
            return hits[0][1], district
        max_lon = rule.get("max_lon")
        if max_lon is not None and listing.get("geo_exact") and listing.get("lon") is not None:
            return ("in" if listing["lon"] <= max_lon else "out"), district
        return "unknown", district

    def _classify_area(self, listing):
        """Status from the drawn area. Only a clearly outside apartment is 'out'; whenever the
        point, its precision and the district named by the portal disagree, it stays 'unknown'.
        listing['_geo'] = (level, radius) comes from geo.mark_precision."""
        level, radius = listing.get("_geo") or (("exact", None) if listing.get("geo_exact") else ("area", None))
        named = self.district_from_text(listing.get("district_raw") or "") \
            or self.district_from_text(listing.get("loc_text") or "")
        named_rel = self.district_rel.get(named)
        lat, lon = listing.get("lat"), listing.get("lon")
        if level in ("exact", "approx") and lat is not None and lon is not None:
            label = self.district_at(lat, lon)
            if label == "poza Krakowem" and named:
                label = named
            inside, edge = self.area.inside(lon, lat), self.area.edge_m(lon, lat)
            if level == "approx":
                r = radius or 500
                if edge <= r:
                    return "unknown", label          # the circle crosses the line
                if inside:
                    return ("unknown" if named_rel == "out" else "in"), label
                return ("unknown" if named_rel == "in" else "out"), label
            if inside:
                return ("unknown" if named_rel == "out" else "in"), label
            if edge <= 150 and named_rel != "out":
                return "unknown", label              # just outside the line, portal names a district that reaches in
            return ("unknown" if named_rel == "in" else "out"), label
        if named_rel in ("in", "out"):
            return named_rel, named
        return "unknown", named
