"""Group listings of the same apartment across portals and build one row per apartment."""
import math
import re

from normalize import PORTAL_ORDER, plain


def street_key(s):
    s = plain(s or "")
    s = re.sub(r"\b(ul|os|osiedle|al|aleja|pl|dr|prof|gen|bp|ks|plk|pil)\b\.?", " ", s)
    words = [w for w in re.sub(r"[^a-z ]", " ", s).split() if len(w) > 3]
    return words[-1] if words else ""


def _dist_m(a, b):
    if None in (a.get("lat"), a.get("lon"), b.get("lat"), b.get("lon")):
        return None
    return math.hypot((a["lon"] - b["lon"]) * 71500, (a["lat"] - b["lat"]) * 111200)


def _compatible(a, b, key):
    if a.get(key) is None or b.get(key) is None:
        return True
    if key == "rooms" and (a.get("rooms_min") or b.get("rooms_min")):
        return min(a["rooms"], b["rooms"]) >= 4
    return a[key] == b[key]


def _same_known(a, b, key):
    return a.get(key) is not None and a.get(key) == b.get(key)


def same_apartment(a, b):
    """'sure', 'likely' or None."""
    if a["portal"] == b["portal"]:
        return None
    rounded = a.get("area_rounded") or b.get("area_rounded")
    da = abs(float(a["area"]) - float(b["area"]))
    if da > 1.0:
        return None
    # agencies sometimes round the area themselves (51.43 vs 51): above 0.35 m2 the pair
    # needs the same price and a location match, unless the portal is known to round
    loose = da > 0.35 and not rounded
    if not _compatible(a, b, "floor") or not _compatible(a, b, "rooms"):
        return None
    pa, pb = float(a["price"]), float(b["price"])
    dp = abs(pa - pb) / max(pa, pb)
    geo = a.get("geo_exact") and b.get("geo_exact")
    d = _dist_m(a, b) if geo else None
    # a street or estate read from a description, without a building, does not count (address.py)
    loose_street = a.get("_street_loose") or b.get("_street_loose")
    same_street = bool(not loose_street and street_key(a.get("street")) and street_key(a.get("street")) == street_key(b.get("street")))
    near = same_street or (d is not None and d < 150)
    if dp == 0:
        if loose and not near:
            return None
        if d is not None and d > 1500 and not same_street:
            # some portals give only a rough point; accept when the building matches too
            if not (da <= 0.05 and _same_known(a, b, "floor") and _same_known(a, b, "total_floors")
                    and _same_known(a, b, "build_year")):
                return None
        return "sure"
    if loose:
        return None
    if dp <= 0.08 and da <= 0.05 and not rounded and near:
        return "likely"
    # owner's listing on a portal that rounds the area vs an agency listing with another price
    if (rounded and dp <= 0.05 and da <= 0.5 and same_street
            and bool(a.get("is_private")) != bool(b.get("is_private"))
            and _same_known(a, b, "floor") and _same_known(a, b, "total_floors")
            and _same_known(a, b, "rooms")):
        return "likely"
    return None


def cluster(listings):
    """Returns {listing_id: cluster_id}. Cluster id = smallest listing id in the group."""
    parent = {l["id"]: l["id"] for l in listings}

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a, b):
        ra, rb = find(a["id"]), find(b["id"])
        if ra != rb:
            parent[max(ra, rb)] = min(ra, rb)

    # bucket by whole square metres; area tolerance is at most 1 m2, so only
    # the same and the next bucket need comparing
    buckets = {}
    for l in listings:
        buckets.setdefault(int(float(l["area"])), []).append(l)
    for key, group in buckets.items():
        for i, a in enumerate(group):
            for b in group[i + 1:]:
                if same_apartment(a, b):
                    union(a, b)
        for a in group:
            for b in buckets.get(key + 1, []):
                if same_apartment(a, b):
                    union(a, b)
    return {i: find(i) for i in parent}


def lead_order(l):
    # listings still up first, so an apartment shows the price of a live listing
    return (l.get("status") == "ended", not l.get("is_private"), PORTAL_ORDER.get(l["portal"], 9), l.get("first_seen") or "")


def build_clusters(listings, assignment, min_price_per_m2=7000, max_price=None, min_area=None):
    groups = {}
    for l in listings:
        groups.setdefault(assignment[l["id"]], []).append(l)
    rows = []
    for cid, members in groups.items():
        members.sort(key=lead_order)
        lead = members[0]
        years = sorted({m["build_year"] for m in members if m.get("build_year")})
        year = years[-1] if years else None
        floors = [m["floor"] for m in members if m.get("floor") is not None]
        markets = {m["market"] for m in members if m.get("market")}
        # location: when portals disagree (one says in, another out) keep it as unknown
        decided = [m for m in members if m.get("location_status") in ("in", "out")]
        statuses = {m["location_status"] for m in decided}
        loc_status = statuses.pop() if len(statuses) == 1 else "unknown"
        exact = [m for m in decided if m.get("geo_exact")]
        loc_src = (exact or decided or [lead])[0]
        unrounded = [m for m in members if not m.get("area_rounded")]
        area = float((unrounded[0] if unrounded else lead)["area"])
        prices = [float(m["price"]) for m in members]
        reason = None
        if all(m.get("status") == "ended" for m in members):
            reason = "nieaktualne"  # every listing of the apartment is gone from the portals
        elif floors and min(floors) <= 0:
            reason = "parter"
        elif loc_status == "out":
            reason = "poza obszarem"
        elif (max_price and min(prices) > max_price) or (min_area and area < min_area):
            reason = "poza filtrem"  # portals sometimes pad the results with offers outside the search
        elif float(lead["price"]) / area < min_price_per_m2:
            reason = "podejrzana cena za m2"
        posted = sorted(str(m["posted_at"]) for m in members if m.get("posted_at"))
        rows.append({
            "cluster_id": cid,
            "lead_listing_id": lead["id"],
            "member_count": len(members),
            "portals": sorted({m["portal"] for m in members}, key=lambda p: PORTAL_ORDER.get(p, 9)),
            "has_private": any(m.get("is_private") for m in members),
            "has_agency": any(not m.get("is_private") for m in members),
            "price": float(lead["price"]),
            "price_min": min(prices),
            "price_max": max(prices),
            "area": round(area, 2),
            "rooms": next((m["rooms"] for m in members if m.get("rooms") and not m.get("rooms_min")), lead.get("rooms")),
            "floor": floors[0] if floors else None,
            "total_floors": next((m["total_floors"] for m in members if m.get("total_floors")), None),
            "build_year": year,
            "year_tag": "1995+" if year and year >= 1995 else ("starsze" if year else "rok nieznany"),
            "year_conflict": len(years) > 1,
            "market": "pierwotny" if markets == {"pierwotny"} else ("wtorny" if "wtorny" in markets else None),
            "location_status": loc_status,
            "location_label": loc_src.get("location_label"),
            "reject_reason": reason,
            "image_url": next((m["image_url"] for m in members if m.get("image_url")), None),
            "first_seen": min(str(m["first_seen"]) for m in members if m.get("first_seen")),
            "posted_at": posted[0] if posted else None,
            "manual": any(m.get("manual") for m in members),
        })
    return rows
