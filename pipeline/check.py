"""Free daily check of known listing pages: current price, and whether the listing is still up.

Every portal puts the price (and mostly the availability) in the page's structured data
(JSON-LD); Otodom and OLX also keep an explicit status in the page state. A listing counts as
ended on a 404/410, on a redirect to another page, or when the page says it is no longer offered.
A page that cannot be read or understood changes nothing (it is checked again in the next run).

Each run checks up to CHECK_PER_RUN listings that were not checked in the last MIN_AGE_HOURS,
so with four runs a day every active listing is read about once a day.
"""
import datetime as dt
import json
import re
import time
import urllib.error
import urllib.request

from sources import offer_key

CHECK_PER_RUN = 120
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


def fetch_page(url, timeout_s=30):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "text/html,application/xhtml+xml",
                                               "Accept-Language": "pl-PL,pl;q=0.9"})
    try:
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            return resp.status, resp.geturl(), resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, url, ""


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
    """[(listing, state, price)] for the listings due; per-portal sanity check against site errors."""
    results = []
    for l in due(listings, now):
        try:
            state, price = parse_page(l["portal"], l["url"], *fetch_page(l["url"]))
        except Exception as e:  # network trouble or an unexpected page: try again next run
            print(f"check {l['id']}: {type(e).__name__}: {str(e)[:100]}")
            state, price = None, None
        results.append((l, state, price))
        time.sleep(pause_s)
    # if a portal suddenly "ends" most of what was read, it is more likely a block or a site change
    for portal in {l["portal"] for l, _, _ in results}:
        mine = [r for r in results if r[0]["portal"] == portal]
        ended = sum(1 for _, s, _ in mine if s == "ended")
        if len(mine) >= 6 and ended > len(mine) / 2:
            print(f"check {portal}: {ended} of {len(mine)} look ended, ignored as a likely block")
            results = [(l, None if l["portal"] == portal and s == "ended" else s, p) for l, s, p in results]
    return results
