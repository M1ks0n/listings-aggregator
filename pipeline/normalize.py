"""Turn raw scraper output from each portal into one common listing shape."""
import re
import unicodedata

PORTAL_ORDER = {"otodom": 0, "olx": 1, "adresowo": 2, "nol": 3, "gratka": 4}
PORTAL_NAMES = {"otodom": "Otodom", "olx": "OLX", "adresowo": "Adresowo",
                "nol": "Nieruchomosci-online", "gratka": "Gratka"}


def plain(s):
    """Lowercase, strip Polish diacritics."""
    s = (s or "").replace("ł", "l").replace("Ł", "L")
    s = unicodedata.normalize("NFKD", s)
    return "".join(c for c in s if not unicodedata.combining(c)).lower()


def num(x):
    if x is None:
        return None
    if isinstance(x, (int, float)):
        return float(x)
    m = re.search(r"\d+(?:[.,]\d+)?", str(x).replace("\xa0", "").replace(" ", ""))
    return float(m.group(0).replace(",", ".")) if m else None


def floor_of(x):
    """0 = ground floor, -1 = basement, None = unknown."""
    if x is None or x == "":
        return None
    if isinstance(x, (int, float)):
        return int(x)
    s = plain(str(x))
    if "parter" in s or "ground" in s:
        return 0
    if "suteren" in s or "cellar" in s or "basement" in s:
        return -1
    m = re.search(r"\d+", s)
    return int(m.group(0)) if m else None


def market_of(x):
    s = plain(str(x or ""))
    if "wt" in s or "second" in s:
        return "wtorny"
    if "pierw" in s or "prim" in s:
        return "pierwotny"
    return None


def year_of(x):
    try:
        y = int(x)
    except (TypeError, ValueError):
        return None
    return y if 1800 <= y <= 2035 else None


def ddmmyyyy(s):
    m = re.match(r"(\d{2})\.(\d{2})\.(\d{4})", s or "")
    return f"{m.group(3)}-{m.group(2)}-{m.group(1)}" if m else None


def _base(portal, offer_id, url):
    return {"id": f"{portal}:{offer_id}", "portal": portal, "url": url,
            "area_rounded": False, "rooms_min": False, "geo_exact": True,
            "prev_price": None, "agency": None, "street": None, "district_raw": None,
            "posted_at": None, "image_url": None, "image_count": None, "loc_text": ""}


def from_otodom(r):
    d = _base("otodom", r.get("id") or r["propertyUrl"].rsplit("-", 1)[-1], r["propertyUrl"])
    d.update(title=r.get("title"), price=num(r.get("price")), area=num(r.get("area")),
             rooms=int(num(r.get("rooms")) or 0) or None, floor=floor_of(r.get("floor")),
             total_floors=r.get("totalFloors"), build_year=year_of(r.get("buildYear")),
             market=market_of(r.get("market")), is_private=r.get("sellerType") == "private",
             agency=(r.get("agencyName") or "").strip() or None,
             district_raw=" / ".join(x for x in [r.get("district"), r.get("subdistrict")] if x),
             street=r.get("street"), lat=r.get("latitude"), lon=r.get("longitude"),
             posted_at=r.get("dateCreated"), image_url=r.get("mainImage"),
             image_count=r.get("imageCount"))
    d["loc_text"] = " ".join(str(x) for x in [d["district_raw"], d["street"], d["title"]] if x)
    return d


def from_gratka(r):
    url = r["propertyUrl"]
    d = _base("gratka", r.get("id") or url.rstrip("/").rsplit("/", 1)[-1], url)
    m = re.search(r"mieszkanie-krakow-([a-z0-9-]+?)(?:/|$)", url)
    slug = m.group(1).replace("-", " ") if m else ""
    fl = r.get("floorFormatted") or ""
    fm = re.search(r"(\d+)(?:\s*/\s*(\d+))?", fl)
    agency = (r.get("agencyName") or "").strip() or None
    d.update(title=r.get("title"), price=num(r.get("price")), area=num(r.get("area")),
             rooms=int(num(r.get("numberOfRooms")) or 0) or None,
             floor=0 if "parter" in fl.lower() else (int(fm.group(1)) if fm else None),
             total_floors=int(fm.group(2)) if fm and fm.group(2) else None,
             build_year=year_of(r.get("buildYear")), market=market_of(r.get("marketType")),
             is_private=r.get("sellerType") == "private" and not agency, agency=agency,
             district_raw=slug, street=r.get("street"), lat=r.get("latitude"),
             lon=r.get("longitude"), posted_at=ddmmyyyy(r.get("addedAt")),
             image_url=r.get("mainImage"), image_count=r.get("imageCount"))
    d["loc_text"] = " ".join(str(x) for x in [slug, d["street"], d["title"]] if x)
    return d


def from_olx(r):
    d = _base("olx", r.get("id") or r["url"], r["url"])
    p = r.get("params") or {}
    if not p:  # flattened form "params.m"
        p = {k.split(".", 1)[1]: v for k, v in r.items() if k.startswith("params.")}
    rooms_txt = str(p.get("rooms") or "")
    photos = r.get("photos") or []
    img = photos[0] if photos and isinstance(photos[0], str) else (
        (photos[0] or {}).get("url") if photos else None)
    d.update(title=r.get("title"), price=num(r.get("price")), prev_price=num(r.get("previousPrice")),
             area=num(p.get("m")), rooms=4 if "4" in rooms_txt else (int(num(rooms_txt) or 0) or None),
             rooms_min="4" in rooms_txt, floor=floor_of(p.get("floor_select")), total_floors=None,
             build_year=None, market=market_of(p.get("market")), is_private=not r.get("isBusiness"),
             district_raw=r.get("district"), lat=r.get("lat"), lon=r.get("lon"),
             geo_exact=bool(r.get("locationExact")), posted_at=r.get("createdAt"),
             image_url=img, image_count=len(photos) or None)
    d["loc_text"] = " ".join(str(x) for x in [d["district_raw"], d["title"]] if x)
    return d


def from_adresowo(r):
    d = _base("adresowo", r.get("offerId") or r.get("id") or r["propertyUrl"], r["propertyUrl"])
    loc = r.get("location") or ""
    m = re.search(r"Kraków ([^,]+)", loc)
    street = r.get("street") or ""
    has_street = bool(re.search(r"\b(ul|os|al|pl)\.", street))
    d.update(title=r.get("title"), price=num(r.get("price")), area=num(r.get("area")),
             area_rounded=True, rooms=int(num(r.get("numberOfRooms")) or 0) or None,
             floor=floor_of(r.get("floor")), total_floors=r.get("floorsInBuilding"),
             build_year=year_of(r.get("buildYear")), market=market_of(r.get("market")),
             is_private=r.get("sellerType") == "private", district_raw=m.group(1) if m else None,
             street=street if has_street else None, lat=r.get("latitude"), lon=r.get("longitude"),
             geo_exact=has_street, image_url=r.get("mainImage"), image_count=r.get("imageCount"))
    d["loc_text"] = " ".join(str(x) for x in [loc, d["title"]] if x)
    return d


def from_nol(r):
    url = r["propertyUrl"].split("?")[0]
    d = _base("nol", r.get("offerId") or r.get("id") or url, url)
    d.update(title=r.get("title"), price=num(r.get("price")), area=num(r.get("area")),
             rooms=int(num(r.get("numberOfRooms")) or 0) or None, floor=floor_of(r.get("floor")),
             total_floors=r.get("totalFloors") or None, build_year=year_of(r.get("buildYear")),
             market=market_of(r.get("marketType")), is_private=r.get("sellerType") == "private",
             agency=(r.get("agencyName") or "").strip() or None, street=r.get("street"),
             lat=r.get("latitude"), lon=r.get("longitude"), geo_exact=bool(r.get("street")),
             image_url=r.get("mainImage"), image_count=r.get("imageCount"))
    d["loc_text"] = " ".join(str(x) for x in [d["street"], d["title"]] if x)
    return d


NORMALIZERS = {"otodom": from_otodom, "gratka": from_gratka, "olx": from_olx,
               "adresowo": from_adresowo, "nol": from_nol}


def normalize(portal, rows):
    out = []
    for r in rows:
        try:
            d = NORMALIZERS[portal](r)
        except (KeyError, TypeError, ValueError):
            continue
        if d.get("price") and d.get("area"):
            out.append(d)
    return out
