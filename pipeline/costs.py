"""Read extra costs (commission, storage room, parking) out of listing descriptions with Gemini.

Usage:
  python pipeline/costs.py                      # fill listing_details.costs for listings that lack it
  python pipeline/costs.py --test --ids a,b,c   # write results to cost_tests instead (model comparison)

Environment: SUPABASE_URL, SUPABASE_SECRET_KEY, GEMINI_API_KEY,
             COST_MODELS (comma separated, default gemini-3.5-flash-lite), COST_LIMIT (default 40)
"""
import argparse
import datetime as dt
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from db import Supabase  # noqa: E402

STATUS = ["w_cenie", "obowiazkowa_doplata", "opcjonalna_doplata", "brak", "nie_wiadomo"]
ITEM = {
    "type": "OBJECT",
    "properties": {
        "status": {"type": "STRING", "enum": STATUS},
        "price_pln": {"type": "NUMBER", "nullable": True},
        "quote": {"type": "STRING", "nullable": True},
    },
    "required": ["status"],
}
SCHEMA = {
    "type": "OBJECT",
    "properties": {
        "commission": {
            "type": "OBJECT",
            "properties": {
                "status": {"type": "STRING", "enum": ["brak", "do_zaplaty", "nie_wiadomo"]},
                "percent": {"type": "NUMBER", "nullable": True},
                "amount_pln": {"type": "NUMBER", "nullable": True},
                "quote": {"type": "STRING", "nullable": True},
            },
            "required": ["status"],
        },
        "storage": dict(ITEM, properties=dict(ITEM["properties"], kind={"type": "STRING", "enum": ["komorka", "piwnica", "nie_dotyczy"]})),
        "parking": dict(ITEM, properties=dict(ITEM["properties"], kind={"type": "STRING", "enum": ["garaz", "miejsce_postojowe", "parking_dla_mieszkancow", "nie_dotyczy"]})),
        "public_parking": {"type": "STRING", "nullable": True},
        "joint_price": {"type": "BOOLEAN"},
        "other": {
            "type": "ARRAY",
            "items": {
                "type": "OBJECT",
                "properties": {
                    "label": {"type": "STRING"},
                    "price_pln": {"type": "NUMBER", "nullable": True},
                    "total_price_pln": {"type": "NUMBER", "nullable": True},
                    "required": {"type": "BOOLEAN"},
                    "quote": {"type": "STRING", "nullable": True},
                },
                "required": ["label", "required"],
            },
        },
    },
    "required": ["commission", "storage", "parking", "public_parking", "joint_price", "other"],
}

PROMPT = """Jesteś asystentem osoby kupującej mieszkanie. Z ogłoszenia poniżej wyciągnij TYLKO koszty i dodatki, które ogłoszenie podaje wprost. Nie zgaduj.

Zasady:
- commission (prowizja dla pośrednika płacona przez kupującego): "brak" tylko gdy ogłoszenie mówi wprost, że kupujący nie płaci prowizji (np. "bez prowizji", "0% prowizji", "oferta bezpośrednia, bez pośredników"); "do_zaplaty" gdy pisze, że kupujący płaci prowizję (podaj procent lub kwotę, jeśli są); w innym wypadku "nie_wiadomo". Formułki biura o jego prowizji lub wynagrodzeniu (np. "Nasza prowizja zawiera...", "Biuro pobiera prowizję", "prowizja biura", "wynagrodzenie pośrednika") oznaczają "do_zaplaty", także bez kwoty, chyba że ogłoszenie wyraźnie pisze, że kupujący prowizji nie płaci. Prowizja banku lub kredytu to nie jest prowizja pośrednika. Sam fakt, że wystawia agencja, bez żadnej wzmianki o prowizji, to "nie_wiadomo".
- storage (komórka lokatorska lub piwnica przypisana do mieszkania) i parking: status "w_cenie" gdy jest wliczony w cenę mieszkania; "obowiazkowa_doplata" tylko gdy ogłoszenie pisze wprost, że trzeba go dokupić (np. "obowiązkowo", "obligatoryjnie", "sprzedaż tylko razem z"); "opcjonalna_doplata" gdy można go dokupić albo podana jest osobna cena bez informacji, że zakup jest obowiązkowy; "brak" tylko gdy ogłoszenie mówi wprost, że go nie ma; "nie_wiadomo" gdy ogłoszenie o nim nie wspomina albo nie wiadomo, czy jest w cenie. Brak wzmianki to "nie_wiadomo", nigdy "brak". Gdy jest dopłata, podaj price_pln (kwota w złotych, "40 tys." = 40000).
- joint_price: true tylko wtedy, gdy ogłoszenie podaje JEDNĄ łączną kwotę za miejsce postojowe razem z piwnicą lub komórką (np. "miejsce w garażu i piwnica płatne łącznie 40 000 zł"); wpisz wtedy tę samą kwotę w price_pln obu pozycji, zostanie policzona raz. Gdy każda pozycja ma własną cenę albo płatna jest tylko jedna, joint_price = false.
- "w_cenie" także wtedy, gdy ogłoszenie pisze, że piwnica, komórka lub miejsce postojowe przynależy do mieszkania, jest do niego przypisane albo jest do dyspozycji, i nie podaje za to osobnej ceny.
- kind: rodzaj tego, o czym pisze ogłoszenie. Piwnica to zawsze "piwnica", komórka lokatorska to zawsze "komorka" (nie zamieniaj ich). Gdy ogłoszenie wspomina o piwnicy, komórce lub miejscu postojowym, podaj kind także przy statusie "nie_wiadomo". "nie_dotyczy" tylko wtedy, gdy ogłoszenie w ogóle o tym nie wspomina albo pisze, że tego nie ma.
- parking to WYŁĄCZNIE miejsce przypisane do mieszkania albo dostępne tylko dla mieszkańców: miejsce w garażu lub hali garażowej (kind "garaz"), własne miejsce postojowe na zewnątrz (kind "miejsce_postojowe"), parking osiedlowy za szlabanem lub bramą tylko dla mieszkańców bez przypisanego miejsca (kind "parking_dla_mieszkancow"). Parking na zamkniętym lub ogrodzonym terenie, za szlabanem albo za bramą na pilota to zawsze "parking_dla_mieszkancow", nawet gdy ogłoszenie nazywa go "ogólnodostępnym dla mieszkańców"; status "w_cenie", jeśli ogłoszenie nie podaje za niego opłaty, a public_parking zostaje wtedy null. Ogólnodostępne miejsca pod blokiem, przy ulicy, na osiedlu bez szlabanu, "łatwo zaparkować", "parking pod blokiem" bez informacji, że jest tylko dla mieszkańców, to NIE jest parking: zostaw parking jako "nie_wiadomo" (chyba że jest też prawdziwe miejsce) i opisz to krótko w public_parking (np. "ogólnodostępny parking pod blokiem"). Gdy nie ma takiej wzmianki, public_parking = null. Tytuł typu "mieszkanie z parkingiem" ani cecha z portalu typu "miejsce parkingowe" same nie wystarczają, liczy się opis.
- other: inne jednorazowe opłaty dla kupującego przy zakupie (np. ogródek za dopłatą, umeblowanie za dopłatą). Nie wpisuj czynszu ani mediów. Nie wpisuj podatku PCC (kupujących to nie dotyczy, to ich pierwsze mieszkanie). price_pln to WYŁĄCZNIE kwota dopłaty ponad cenę mieszkania z ogłoszenia. Gdy ogłoszenie podaje zamiast dopłaty CAŁKOWITĄ cenę mieszkania w innym wariancie (np. "cena z wykończeniem: 720 000 zł", "opcja pod klucz 750 tys.", "z umeblowaniem 800 000 zł"), wpisz tę kwotę w total_price_pln, a price_pln zostaw null; dopłata zostanie policzona jako różnica. Przy widełkach (np. "720 000 – 760 000 zł") podaj dolną kwotę. Nie wpisuj tu samej ceny mieszkania z ogłoszenia.
- quote: krótki dosłowny fragment ogłoszenia (do 15 słów), na którym się opierasz; null gdy brak.

Cena mieszkania z ogłoszenia: {price} zł.
Cechy z portalu: {features}

Opis ogłoszenia:
{description}
"""


def gemini(model, key, text, retries=4):
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    body = {"contents": [{"role": "user", "parts": [{"text": text}]}],
            "generationConfig": {"temperature": 0, "responseMimeType": "application/json",
                                 "responseSchema": SCHEMA}}
    for attempt in range(retries):
        req = urllib.request.Request(url, data=json.dumps(body).encode(), method="POST",
                                     headers={"Content-Type": "application/json", "x-goog-api-key": key})
        try:
            with urllib.request.urlopen(req, timeout=120) as resp:
                data = json.loads(resp.read().decode())
            parts = data["candidates"][0]["content"]["parts"]
            usage = data.get("usageMetadata", {})
            return json.loads("".join(p.get("text", "") for p in parts)), usage
        except urllib.error.HTTPError as e:
            msg = e.read().decode()[:300]
            if e.code in (429, 500, 503) and attempt < retries - 1:
                time.sleep(20 * (attempt + 1))
                continue
            raise RuntimeError(f"HTTP {e.code}: {msg}")
    raise RuntimeError("no answer")


def fix_variants(price, c):
    """Clean up "other": drop the PCC tax; a whole-apartment price of another variant (e.g. with finishing)
    becomes a surcharge over the listing price."""
    kept = []
    for o in c.get("other") or []:
        if re.search(r"\bPCC\b|podat\w* od czynno", f"{o.get('label')} {o.get('quote')}", re.I):
            continue  # the buyers pay no PCC tax (first home), so it is not an extra cost for them
        total = o.get("total_price_pln")
        if not total and o.get("price_pln") and o["price_pln"] >= price:
            # a "surcharge" as big as the apartment itself is the variant's full price put in the wrong field
            total = o["price_pln"]
        if total:
            if total <= price:
                continue  # the listing price itself repeated, nothing extra to pay
            o["total_price_pln"] = total
            o["price_pln"] = round(total - price)
        kept.append(o)
    c["other"] = kept
    return c


def fix_joint(c):
    """One amount quoted for the parking place and the storage room together is counted once (kept on parking)."""
    st, pk = c.get("storage") or {}, c.get("parking") or {}
    paid = ("obowiazkowa_doplata", "opcjonalna_doplata")
    same = st.get("price_pln") and st.get("price_pln") == pk.get("price_pln")
    worded = re.search(r"łączn|razem", f"{st.get('quote')} {pk.get('quote')}", re.I)
    if same and st.get("status") in paid and pk.get("status") in paid and (c.get("joint_price") or worded):
        st["joint"] = True
    else:
        st.pop("joint", None)
    c.pop("joint_price", None)
    return c


def gross(price, c):
    """Price if everything paid for is bought: commission + every priced extra (required or optional)."""
    total, unknown = float(price), False
    com = c.get("commission") or {}
    if com.get("status") == "do_zaplaty":
        if com.get("amount_pln"):
            total += com["amount_pln"]
        elif com.get("percent"):
            total += price * com["percent"] / 100
        else:
            unknown = True
    for k in ("storage", "parking"):
        it = c.get(k) or {}
        if it.get("status") in ("obowiazkowa_doplata", "opcjonalna_doplata"):
            if it.get("joint"):
                continue  # its amount is already counted with the parking place
            if it.get("price_pln"):
                total += it["price_pln"]
            else:
                unknown = True
    for o in c.get("other") or []:
        if o.get("price_pln"):
            total += o["price_pln"]
    return round(total), unknown


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--test", action="store_true")
    ap.add_argument("--ids", default="")
    a = ap.parse_args()
    db = Supabase(os.environ["SUPABASE_URL"], os.environ["SUPABASE_SECRET_KEY"])
    key = os.environ["GEMINI_API_KEY"]
    models = [m.strip() for m in os.environ.get("COST_MODELS", "gemini-3.5-flash-lite").split(",") if m.strip()]
    limit = int(os.environ.get("COST_LIMIT", "40"))
    gap = float(os.environ.get("COST_GAP_SECONDS", "7"))

    if a.ids:
        ids = [i.strip() for i in a.ids.split(",") if i.strip()]
        q = "listing_id=in.(" + ",".join(urllib.parse.quote(f'"{i}"') for i in ids) + ")"
    else:
        q = "costs=is.null&description=not.is.null&order=updated_at.desc&limit=" + str(limit)
    rows = db._req("GET", "listing_details?select=listing_id,description,features&" + q) or []
    prices, private = {}, set()
    if rows:
        idq = ",".join(urllib.parse.quote(f'"{r["listing_id"]}"') for r in rows)
        found = db._req("GET", f"listings?select=id,price,is_private&id=in.({idq})") or []
        prices = {r["id"]: r["price"] for r in found}
        private = {r["id"] for r in found if r.get("is_private")}
    print(f"{len(rows)} listings, models: {models}")

    for model in models:
        for r in rows:
            price = prices.get(r["listing_id"])
            text = PROMPT.format(price=price, features=", ".join(r.get("features") or [])[:1500],
                                 description=(r.get("description") or "")[:12000])
            t0 = time.time()
            try:
                out, usage = gemini(model, key, text)
                err = None
            except Exception as e:
                out, usage, err = None, {}, str(e)[:300]
            ms = int((time.time() - t0) * 1000)
            if out and r["listing_id"] in private and (out.get("commission") or {}).get("status") == "nie_wiadomo":
                # an owner's own listing with no word about a commission: nothing to pay
                out["commission"] = {"status": "brak", "percent": None, "amount_pln": None, "quote": None}
            if out and price:
                fix_variants(price, out)
                fix_joint(out)
                out["gross_pln"], out["gross_incomplete"] = gross(price, out)
            now = dt.datetime.now(dt.timezone.utc).isoformat()
            if a.test:
                db.insert("cost_tests", [{"listing_id": r["listing_id"], "model": model, "result": out,
                                          "error": err, "ms": ms, "tokens_in": usage.get("promptTokenCount"),
                                          "tokens_out": usage.get("candidatesTokenCount")}])
            elif out:
                db._req("PATCH", "listing_details?listing_id=eq." + urllib.parse.quote(r["listing_id"]),
                        {"costs": out, "costs_model": model, "costs_at": now},
                        extra={"Prefer": "return=minimal"})
            print(model, r["listing_id"], ms, "ms", "ERR " + err if err else json.dumps(out, ensure_ascii=False)[:200])
            time.sleep(gap)


if __name__ == "__main__":
    main()
