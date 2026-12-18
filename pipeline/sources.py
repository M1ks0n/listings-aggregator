"""Run the Apify scrapers. Searches, limits and actor names come from the private config."""
import datetime as dt
import json
import re
import urllib.request

PRICE_PER_RESULT = {"otodom": 0.002, "gratka": 0.002, "adresowo": 0.002, "nol": 0.0025, "olx": 0.001}


def actor_input(portal, cfg, max_items, last_run_at=None):
    if portal == "olx":
        inp = {"mode": "urls", "country": "pl", "startUrls": [{"url": cfg["url"]}],
               "maxItems": max_items, "includePhones": False}
        if last_run_at:
            hours = (dt.datetime.now(dt.timezone.utc) - last_run_at).total_seconds() / 3600
            hours = int(hours + cfg.get("overlap_hours", 3)) + 1
            inp["postedAfter"] = f"{min(hours, 24 * 14)}h"
        else:
            inp["postedAfter"] = cfg.get("first_posted_after", "2 days")
        return inp
    return {"startUrls": [{"url": cfg["url"]}], "maxItems": max_items, "extractDetails": True}


def run_actor(token, actor, inp, max_charge_usd, timeout_s=300):
    url = (f"https://api.apify.com/v2/acts/{actor.replace('/', '~')}/run-sync-get-dataset-items"
           f"?timeout={timeout_s}&maxTotalChargeUsd={max_charge_usd}&clean=true&format=json")
    req = urllib.request.Request(url, data=json.dumps(inp).encode(), method="POST",
                                 headers={"Content-Type": "application/json",
                                          "Authorization": f"Bearer {token}"})
    with urllib.request.urlopen(req, timeout=timeout_s + 60) as resp:
        return json.loads(resp.read().decode())


LIST_PORTALS = ("nol", "otodom", "gratka", "adresowo")  # portals whose results page is read for free


def offer_key(portal, url):
    """The part of a listing link that stays the same when its title changes (None when unknown)."""
    path = (url or "").split("?")[0].split("#")[0].rstrip("/")
    pattern = {"otodom": r"-(ID[0-9A-Za-z]+)$", "gratka": r"/o[bi]/(\d+)$", "adresowo": r"-([a-z0-9]+)$",
               "nol": r"/(\d{6,9})\.html$", "olx": r"-(ID[0-9A-Za-z]+)\.html$"}.get(portal)
    m = re.search(pattern, path) if pattern else None
    return m.group(1) if m else None


HOSTS = {"otodom.pl": "otodom", "olx.pl": "olx", "gratka.pl": "gratka", "adresowo.pl": "adresowo",
         "nieruchomosci-online.pl": "nol"}


def portal_of(url):
    """Portal of a listing link (None for other sites)."""
    m = re.match(r"https://([a-z0-9-]+\.)*([a-z0-9-]+\.pl)/", (url or "").strip().lower())
    return HOSTS.get(m.group(2)) if m else None


def listed_offers(portal, search_url, timeout_s=40):
    """Free read of a portal's results page: [(key, listing url, id on the portal or None)] in page order.

    Nieruchomosci-online shows promoted offers first, then the list from the newest, and after the real
    results it appends similar offers from outside the search; the counter ("36 ogłoszeń") tells where
    the real results end. Otodom keeps the results as JSON in the page (72 per page when asked), Gratka
    adds one promoted offer at the end of a page, Adresowo cards carry the numeric id the scraper uses
    in search mode (a single-listing scrape returns only the code from the link).
    """
    if portal == "otodom" and "limit=" not in search_url:
        search_url += ("&" if "?" in search_url else "?") + "limit=72"
    req = urllib.request.Request(search_url, headers={
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
                      "Chrome/131.0 Safari/537.36",
        "Accept": "text/html,application/xhtml+xml", "Accept-Language": "pl-PL,pl;q=0.9"})
    with urllib.request.urlopen(req, timeout=timeout_s) as resp:
        html = resp.read().decode("utf-8", "replace")
    found = []  # (listing url, id on the portal)
    if portal == "nol":
        found = [(m.group(0), None) for m in re.finditer(
            r'https://[a-z0-9-]+\.nieruchomosci-online\.pl/[^"\'<>\s?#]+/\d{6,9}\.html', html)]
    elif portal == "otodom":
        m = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', html, re.S)
        items = json.loads(m.group(1))["props"]["pageProps"]["data"]["searchAds"]["items"] if m else []
        found = [(f"https://www.otodom.pl/pl/oferta/{i['slug']}", None) for i in items if i.get("slug")]
    elif portal == "gratka":
        found = [(m.group(0), None) for m in re.finditer(
            r'https://gratka\.pl/nieruchomosci/[^"\'<>\s\\?#]+/o[bi]/\d+', html)]
    elif portal == "adresowo":
        cards = list(re.finditer(r'data-offer-card[^>]*data-id="(\d+)"', html))
        for n, c in enumerate(cards):
            end = cards[n + 1].start() if n + 1 < len(cards) else len(html)
            m = re.search(r'href="(/o/[^"?#]+)"', html[c.start():end])
            if m:
                found.append(("https://adresowo.pl" + m.group(1), c.group(1)))
    offers, seen = [], set()
    for url, pid in found:
        key = offer_key(portal, url)
        if key and key not in seen:
            seen.add(key)
            offers.append((key, url, pid))
    if not offers:
        raise RuntimeError("no offers found on the results page")
    if portal == "nol":
        count = re.search(r">\s*(\d+)\s+ogłosze", html)
        return offers[:int(count.group(1))] if count else offers
    return offers


def estimate_cost(portal, n_items):
    return round(PRICE_PER_RESULT.get(portal, 0.0025) * n_items + 0.005, 4)
