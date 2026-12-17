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


def listed_offers(search_url, timeout_s=40):
    """Free check of the Nieruchomosci-online results page: [(offer id, listing url)] in page order.

    The page shows promoted offers first, then the list from the newest, and after the real
    results it appends similar offers from outside the search; the counter ("36 ogłoszeń")
    tells where the real results end.
    """
    req = urllib.request.Request(search_url, headers={
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
                      "Chrome/131.0 Safari/537.36",
        "Accept": "text/html,application/xhtml+xml", "Accept-Language": "pl-PL,pl;q=0.9"})
    with urllib.request.urlopen(req, timeout=timeout_s) as resp:
        html = resp.read().decode("utf-8", "replace")
    offers, seen = [], set()
    for m in re.finditer(r'https://[a-z0-9-]+\.nieruchomosci-online\.pl/[^"\'<>\s?#]+/(\d{6,9})\.html', html):
        if m.group(1) not in seen:
            seen.add(m.group(1))
            offers.append((m.group(1), m.group(0)))
    if not offers:
        raise RuntimeError("no offers found on the results page")
    count = re.search(r">\s*(\d+)\s+ogłosze", html)
    return offers[:int(count.group(1))] if count else offers


def estimate_cost(portal, n_items):
    return round(PRICE_PER_RESULT.get(portal, 0.0025) * n_items + 0.005, 4)
