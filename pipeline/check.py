"""Free daily check of known listing pages: current price, and whether the listing is still up.

Every portal puts the price (and mostly the availability) in the page's structured data
(JSON-LD); Otodom and OLX also keep an explicit status in the page state. A listing counts as
ended on a 404/410, on a redirect to another page, or when the page says it is no longer offered.
A page that cannot be read or understood changes nothing (it is checked again in the next run).

Each run checks up to CHECK_PER_RUN listings that were not checked in the last MIN_AGE_HOURS,
so with four runs a day every active listing is read about once a day.

Photo addresses are refreshed from the same pages: Otodom signs them and changes the key from time
to time (on 23.12.2026 every older address stopped working), OLX replaces the files when an ad is edited.
Gratka does the same when an agency uploads the photos again, and serves a "BRAK ZDJĘĆ" picture (with
status 200) under the old addresses.
"""
import datetime as dt
import json
import re
import time
import urllib.error
import urllib.request

from sources import offer_key

CHECK_PER_RUN = 200
MIN_AGE_HOURS = 20
RECHECK_ENDED_DAYS = 14  # ended listings are still read for a while, in case they come back
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
      "Chrome/131.0 Safari/537.36")


def _num(x):
    try:
        return float(str(x).replace(" ", "").replace(",", "."))
    except (TypeError, ValueError):
        return None


def _offers(node, out):
    """All schema.org Offer objects in a JSON-LD tree, in document order."""
    if isinstance(node, dict):
        if node.get("@type") == "Offer":
            out.append(node)
        for v in node.values():
            _offers(v, out)
    elif isinstance(node, list):
        for v in node:
            _offers(v, out)
    return out


def parse_page(portal, url, status, final_url, html):
    """Returns (state, price): state 'active', 'ended' or None (could not tell)."""
    if status in (404, 410):
        return "ended", None
    if status != 200 or not html:
        return None, None
    if final_url and offer_key(portal, final_url.split("#")[0]) != offer_key(portal, url):
        return "ended", None  # sent somewhere else, e.g. to a search page
    if portal == "otodom":
        m = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', html, re.S)
        if m:
            ad = (json.loads(m.group(1)).get("props", {}).get("pageProps", {}) or {}).get("ad") or {}
            if ad:
                if ad.get("shouldShowExpiredAdPage") or (ad.get("status") or "active").lower() != "active":
                    return "ended", None
                return "active", _num((ad.get("target") or {}).get("Price"))
    if portal == "olx":
        m = re.search(r'\\"isActive\\":(true|false)', html)
        if m and m.group(1) == "false":
            return "ended", None
    if portal == "gratka" and "To ogłoszenie nie jest już dostępne" in html:
        return "ended", None  # the page of a removed listing still answers 200
    offers = []
    for m in re.finditer(r'<script[^>]*application/ld\+json[^>]*>(.*?)</script>', html, re.S):
        try:
            _offers(json.loads(m.group(1)), offers)
        except ValueError:
            continue
    for o in offers:
        price = _num(o.get("price"))
        avail = str(o.get("availability") or "")
        if avail and not avail.endswith("InStock"):
            return "ended", None
        if price:
            return "active", price
    return None, None


def page_photos(portal, html):
    """Current photo addresses on a listing page (Otodom, OLX and Gratka), in page order; [] when not found."""
    if not html:
        return []
    if portal == "otodom":
        m = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', html, re.S)
        if not m:
            return []
        ad = (json.loads(m.group(1)).get("props", {}).get("pageProps", {}) or {}).get("ad") or {}
        urls = [(i or {}).get("large") or (i or {}).get("url") for i in ad.get("images") or []]
    elif portal == "olx":
        main = []
        for m in re.finditer(r'<script[^>]*application/ld\+json[^>]*>(.*?)</script>', html, re.S):
            try:
                d = json.loads(m.group(1))
            except ValueError:
                continue
            if isinstance(d, dict) and d.get("@type") == "Product":
                main = d.get("image") or []
                main = [main] if isinstance(main, str) else main
                break
        if not main:
            return []
        urls = main  # the structured data may hold only some photos, the page state has all of them
        for m in re.finditer(r'\\"photos\\":\[(.*?)\]', html):
            try:
                found = json.loads("[" + json.loads('"' + m.group(1) + '"') + "]")
            except ValueError:
                continue
            if found and all(isinstance(u, str) for u in found) and _file(found[0]) == _file(main[0]):
                urls = found
                break
        urls = [u.split(";s=")[0] + ";s=800x600" for u in urls if isinstance(u, str)]
    elif portal == "gratka":
        urls = []
        for m in re.finditer(r'<script[^>]*application/ld\+json[^>]*>(.*?)</script>', html, re.S):
            try:
                _images(json.loads(m.group(1)), urls)
            except ValueError:
                continue
        # the structured data links the 600 px copies, the scraper saves the 900 px ones
        urls = [u.replace("/3x2_m:", "/3x2_l:") for u in urls if isinstance(u, str) and "/thumb/" in u]
    else:
        return []
    return list(dict.fromkeys(u for u in urls if isinstance(u, str) and u.startswith("https://")))


def _images(node, out):
    """Addresses of all schema.org ImageObject photos in a JSON-LD tree, in document order."""
    if isinstance(node, dict):
        if node.get("@type") == "ImageObject":
            out.append(node.get("contentUrl") or node.get("url"))
        for v in node.values():
            _images(v, out)
    elif isinstance(node, list):
        for v in node:
            _images(v, out)
    return out


def _file(url):
    """The photo file behind an address, without the signature (Otodom) or the size (OLX, Gratka)."""
    part = re.split(r"/files/|/thumb/", str(url or ""))[-1].split("/")[0]
    return part.rsplit(".", 1)[0]


def new_photos(l, state, photos):
    """Photo addresses to save for a listing, or None when the saved ones are still right."""
    if not photos or photos[0] == l.get("image_url") and (state == "ended" or len(photos) == l.get("image_count")):
        return None
    # the page of an ended listing keeps only the first photo: use it only when the saved
    # addresses are dead, i.e. the same file now has another signature
    if state == "ended" and _file(photos[0]) != _file(l.get("image_url")):
        return None
    return photos if state in ("active", "ended") else None


def fetch_page(url, timeout_s=30):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "text/html,application/xhtml+xml",
                                               "Accept-Language": "pl-PL,pl;q=0.9"})
    try:
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            return resp.status, resp.geturl(), resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, url, e.read().decode("utf-8", "replace")


def due(listings, now, limit=CHECK_PER_RUN):
    """Listings to read in this run, the longest unchecked first."""
    def ts(s):
        return dt.datetime.fromisoformat(str(s).replace("Z", "+00:00")) if s else None
    out = []
    for l in listings:
        checked = ts(l.get("checked_at"))
        if checked and (now - checked).total_seconds() < MIN_AGE_HOURS * 3600:
            continue
        if l.get("status") == "ended":
            ended = ts(l.get("ended_at"))
            if ended and (now - ended).days > RECHECK_ENDED_DAYS:
                continue
        out.append(l)
    out.sort(key=lambda l: str(l.get("checked_at") or ""))
    return out[:limit]


def check_pages(listings, now, pause_s=0.7):
    """[(listing, state, price, photos)] for the listings due; per-portal sanity check against site errors."""
    results = []
    for l in due(listings, now):
        photos = []
        try:
            status, final_url, html = fetch_page(l["url"])
            state, price = parse_page(l["portal"], l["url"], status, final_url, html)
            if offer_key(l["portal"], (final_url or l["url"]).split("#")[0]) == offer_key(l["portal"], l["url"]):
                try:
                    photos = page_photos(l["portal"], html)
                except Exception as e:  # photos never spoil the price and status check
                    print(f"photos {l['id']}: {type(e).__name__}: {str(e)[:100]}")
        except Exception as e:  # network trouble or an unexpected page: try again next run
            print(f"check {l['id']}: {type(e).__name__}: {str(e)[:100]}")
            state, price = None, None
        results.append((l, state, price, photos))
        time.sleep(pause_s)
    # if a portal suddenly "ends" most of what was read, it is more likely a block or a site change
    for portal in {l["portal"] for l, *_ in results}:
        mine = [r for r in results if r[0]["portal"] == portal]
        ended = sum(1 for _, s, *_ in mine if s == "ended")
        if len(mine) >= 6 and ended > len(mine) / 2:
            print(f"check {portal}: {ended} of {len(mine)} look ended, ignored as a likely block")
            results = [(l, None if l["portal"] == portal and s == "ended" else s, p, ph) for l, s, p, ph in results]
    return results
