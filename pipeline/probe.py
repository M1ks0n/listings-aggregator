"""One-off test: can the search result pages be read for free from where the pipeline runs?

Run by starting the fetch workflow with portals = "probe". Nothing is scraped or paid for;
one row per portal goes to `runs` with ok=false (so it never counts as a fetch) and the outcome in `note`.
"""
import datetime as dt
import gzip
import json
import re
import urllib.error
import urllib.request

HEADERS = {
    "plain": {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
                      "Chrome/131.0 Safari/537.36",
        "Accept": "text/html,application/xhtml+xml", "Accept-Language": "pl-PL,pl;q=0.9"},
    "full": {
        "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) "
                      "Chrome/131.0.0.0 Safari/537.36",
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
        "Accept-Language": "pl-PL,pl;q=0.9,en-US;q=0.8,en;q=0.7", "Accept-Encoding": "gzip",
        "Cache-Control": "max-age=0", "Upgrade-Insecure-Requests": "1",
        "Sec-Fetch-Dest": "document", "Sec-Fetch-Mode": "navigate", "Sec-Fetch-Site": "none", "Sec-Fetch-User": "?1",
        "sec-ch-ua": '"Google Chrome";v="131", "Chromium";v="131", "Not_A Brand";v="24"',
        "sec-ch-ua-mobile": "?0", "sec-ch-ua-platform": '"macOS"'},
}


def offer_ids(portal, html):
    if portal == "otodom":
        m = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', html, re.S)
        if not m:
            return []
        try:
            items = json.loads(m.group(1))["props"]["pageProps"]["data"]["searchAds"]["items"]
        except (KeyError, TypeError, ValueError):
            return []
        return [str(i["id"]) for i in items if i.get("id")]
    if portal == "gratka":
        return list(dict.fromkeys(re.findall(r'/nieruchomosci/[^"\s\\]+/ob/(\d+)', html)))
    if portal == "adresowo":
        return list(dict.fromkeys(re.findall(r'href="(/o/[^"]+)"', html)))
    return []


def read(url, headers):
    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=40) as resp:
            raw, status = resp.read(), resp.status
            if resp.headers.get("Content-Encoding") == "gzip":
                raw = gzip.decompress(raw)
    except urllib.error.HTTPError as e:
        raw, status = e.read(), e.code
    except Exception as e:  # network errors are a result too
        return f"{type(e).__name__}: {str(e)[:80]}", ""
    return status, raw.decode("utf-8", "replace")


def probe(cfg, db):
    known = {"otodom": set(), "gratka": set(), "adresowo": set()}
    for r in db.select_all("listings", "id,portal,url"):
        if r["portal"] == "otodom":
            known["otodom"].add(r["id"].split(":", 1)[1])
        elif r["portal"] == "gratka":
            m = re.search(r"/ob/(\d+)", r["url"] or "")
            if m:
                known["gratka"].add(m.group(1))
        elif r["portal"] == "adresowo":
            known["adresowo"].add((r["url"] or "").split("adresowo.pl", 1)[-1])
    now = dt.datetime.now(dt.timezone.utc).isoformat()
    rows = []
    for portal in ("otodom", "gratka", "adresowo"):
        url = (cfg.get("portals", {}).get(portal) or {}).get("url")
        if not url:
            continue
        parts = []
        for name, headers in HEADERS.items():
            status, html = read(url, headers)
            ids = offer_ids(portal, html)
            parts.append(f"{name}: HTTP {status}, {len(html)} znakow, ofert {len(ids)}, "
                         f"w bazie {sum(1 for i in ids if i in known[portal])}")
        note = "test odczytu listy z GitHub Actions (nie liczy sie jako pobranie); " + "; ".join(parts)
        print(portal, note)
        rows.append({"portal": portal, "started_at": now, "ok": False, "fetched": 0, "new_listings": 0,
                     "est_cost_usd": 0, "note": note})
    if rows:
        db.insert("runs", rows)
