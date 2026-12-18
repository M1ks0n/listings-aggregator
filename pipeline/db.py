"""Minimal Supabase REST client (server side, uses the secret key)."""
import json
import urllib.parse
import urllib.request

LISTING_COLUMNS = [
    "id", "portal", "url", "title", "price", "prev_price", "area", "area_rounded", "rooms",
    "rooms_min", "floor", "total_floors", "build_year", "market", "is_private", "agency",
    "district_raw", "street", "lat", "lon", "geo_exact", "location_status", "location_label",
    "reject_reason", "image_url", "image_count", "posted_at", "first_seen", "last_seen",
    "cluster_id", "loc_text", "manual", "status", "ended_at", "checked_at",
]


class Supabase:
    def __init__(self, url, key):
        self.base = url.rstrip("/") + "/rest/v1/"
        self.headers = {"apikey": key, "Content-Type": "application/json"}
        if not key.startswith("sb_"):
            self.headers["Authorization"] = f"Bearer {key}"

    def _req(self, method, path, body=None, extra=None):
        headers = dict(self.headers, **(extra or {}))
        data = json.dumps(body, default=str).encode() if body is not None else None
        req = urllib.request.Request(self.base + path, data=data, method=method, headers=headers)
        with urllib.request.urlopen(req, timeout=120) as resp:
            raw = resp.read().decode()
            return json.loads(raw) if raw else None

    def select_all(self, table, columns="*", page=1000):
        rows, start = [], 0
        while True:
            chunk = self._req("GET", f"{table}?select={columns}&order={'id' if table == 'listings' else 'cluster_id'}",
                              extra={"Range-Unit": "items", "Range": f"{start}-{start + page - 1}"})
            rows += chunk or []
            if not chunk or len(chunk) < page:
                return rows
            start += page

    def upsert(self, table, rows, conflict, batch=500):
        for i in range(0, len(rows), batch):
            self._req("POST", f"{table}?on_conflict={conflict}", rows[i:i + batch],
                      extra={"Prefer": "resolution=merge-duplicates,return=minimal"})

    def delete_where(self, table, filter_qs):
        self._req("DELETE", f"{table}?{filter_qs}", extra={"Prefer": "return=minimal"})

    def insert(self, table, rows):
        self._req("POST", table, rows, extra={"Prefer": "return=minimal"})

    def last_run_at(self, portal):
        rows = self._req("GET", "runs?select=started_at&portal=eq." + urllib.parse.quote(portal)
                         + "&ok=eq.true&order=started_at.desc&limit=1")
        return rows[0]["started_at"] if rows else None


def details_row(d, now):
    det = d.get("_details") or {}
    return {"listing_id": d["id"], "description": det.get("description"), "images": det.get("images") or [],
            "features": det.get("features") or [], "rent": det.get("rent"), "updated_at": now}


def listing_row(d):
    row = {k: d.get(k) for k in LISTING_COLUMNS}
    row["manual"] = bool(d.get("manual"))
    row["status"] = d.get("status") or "active"
    return row
