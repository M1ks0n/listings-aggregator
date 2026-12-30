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
    if not street and re.match(r"(ul|os|al|pl)\.", loc):
        street = loc.split(",")[0].strip()  # a single-listing scrape gives the street only inside the location
    has_street = bool(re.search(r"\b(ul|os|al|pl)\.", street))
    d.update(title=r.get("title"), price=num(r.get("price")), area=num(r.get("area")),
             area_rounded=True, rooms=int(num(r.get("numberOfRooms")) or 0) or None,
             floor=floor_of(r.get("floor")), total_floors=r.get("floorsInBuilding"),
             build_year=year_of(r.get("buildYear")), market=market_of(r.get("market")),
             is_private=r.get("sellerType") == "private", district_raw=m.group(1) if m else None,
             street=street if has_street else None, lat=r.get("latitude"), lon=r.get("longitude"),
             geo_exact=has_street, image_url=r.get("mainImage"),
             image_count=len(_own_photos(r.get("images"))) or r.get("imageCount"))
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


def _text(html):
    """Plain text from an HTML description, keeping paragraph and line breaks."""
    if not html:
        return None
    t = re.sub(r"(?i)<br\s*/?>|</p>|</li>|</h\d>", "\n", str(html))
    t = re.sub(r"<[^>]+>", " ", t)
    t = t.replace("&nbsp;", " ").replace("&amp;", "&").replace("&quot;", '"').replace("&#39;", "'")
    t = re.sub(r"[ \t\xa0]+", " ", t)
    t = re.sub(r"\s*\n\s*", "\n", t)
    return t.strip()[:20000] or None


def _imgs(xs, limit=60):
    out = []
    for x in xs or []:
        u = x if isinstance(x, str) else (x or {}).get("url")
        if u and u not in out:
            out.append(u)
    return out[:limit]


def _own_photos(xs):
    """Adresowo: the scraper returns every picture on the page, so the photos come in several sizes and
    with covers of similar offers. The address holds the listing's number, the photo and the size
    (.../43414e_c087_xbig-...): keep the photos of this listing only, each once, in the largest size."""
    size = {"xbig": 3, "big": 2, "small": 1}
    own, best, other = None, {}, []
    for u in _imgs(xs, None):
        m = re.search(r"/([0-9a-f]+)_([0-9a-f]+)_([a-z]+)(?:@2x)?[-.][^/]*$", u)
        if not m:
            other.append(u)
            continue
        own = own or m.group(1)  # the page starts with the listing's own gallery
        rank = size.get(m.group(3), 0)
        if m.group(1) == own and (m.group(2) not in best or rank > best[m.group(2)][0]):
            best[m.group(2)] = (rank, u)
    return [u for _, u in best.values()][:60] or other[:60]


def _list(*xs):
    out = []
    for x in xs:
        if isinstance(x, list):
            out += [str(v) if not isinstance(v, dict) else (str(v.get("label", "")) + ": " + str(v.get("value", ""))).strip(": ") for v in x]
        elif isinstance(x, dict):
            out += [f"{k}: {v}" for k, v in x.items()]
        elif x:
            out.append(str(x))
    return [v for v in out if v][:80]


def details_of(portal, r):
    """Description, photos and loose features for the details table (not used for matching)."""
    if portal == "olx":
        p = r.get("params") or {k.split(".", 1)[1]: v for k, v in r.items() if k.startswith("params.")}
        return {"description": _text(r.get("description")), "images": _imgs(r.get("photos")),
                "features": _list(p), "rent": None}
    if portal == "otodom":
        feats = _list(r.get("features"), r.get("additionalFeatures"),
                      *(f"{k}: {r[k]}" for k in ("parkingType", "condition", "ownershipType") if r.get(k)))
        return {"description": _text(r.get("description")), "images": _imgs(r.get("images")),
                "features": feats, "rent": num(r.get("rentPrice"))}
    if portal == "gratka":
        return {"description": _text(r.get("description")), "images": _imgs(r.get("images")),
                "features": _list(r.get("tags"), r.get("equipments"), r.get("facilities")), "rent": None}
    if portal == "adresowo":
        return {"description": _text(r.get("description")), "images": _own_photos(r.get("images")),
                "features": _list(r.get("features"), r.get("equipment"), r.get("attributes"),
                                  ("dodatkowe opłaty: " + str(r["extraCharges"])) if r.get("extraCharges") else None),
                "rent": None}
    if portal == "nol":
        return {"description": _text(r.get("description")), "images": _imgs(r.get("images")),
                "features": _list(r.get("amenities"), r.get("additionalProperties"),
                                  *(k for k in ("hasGarage", "hasParking") if r.get(k))), "rent": None}
    return {}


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
            try:
                d["_details"] = details_of(portal, r)
            except (KeyError, TypeError, ValueError):
                d["_details"] = {}
            out.append(d)
    return out
