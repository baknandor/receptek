#!/usr/bin/env python3
"""Receptadatok ellenőrzése — mi nem stimmel az index.html-ben.

Semmit nem ír át, csak kiírja, mit talált. Futtatás a repó gyökeréből:

    python3 eszkozok/ellenoriz.py

Érdemes lefuttatni, miután új recepteket vittél fel, vagy ha valami gyanúsat látsz.
"""
import json
import re
import sys
import unicodedata
from collections import Counter, defaultdict
from pathlib import Path
from urllib.parse import urlparse

INDEX = Path(__file__).resolve().parent.parent / "index.html"
GYUJTO_KATEGORIA = "Ötletek, gyűjtemények"


def receptek():
    html = INDEX.read_text(encoding="utf-8")
    t = re.search(r"const\s+RECIPES\s*=\s*", html)
    if not t:
        sys.exit("Nem találom a RECIPES tömböt az index.html-ben.")
    return json.JSONDecoder().raw_decode(html, t.end())[0]


def ekezettelen(s):
    return "".join(c for c in unicodedata.normalize("NFD", s.lower())
                   if unicodedata.category(c) != "Mn")


def szavak(s, minimum=4):
    return {w for w in re.findall(r"[a-z]{%d,}" % minimum, ekezettelen(s))}


def teljes(r):
    return bool(r.get("ingredients")) or bool(r.get("steps"))


def cim(c):
    print(f"\n--- {c} ---")


def main():
    R = receptek()
    gond = 0
    print(f"{len(R)} recept az index.html-ben "
          f"({sum(1 for r in R if teljes(r))} teljes szöveggel)")

    # 1. azonos címek
    cimek = defaultdict(list)
    for r in R:
        cimek[ekezettelen(r["title"]).strip()].append(r)
    dupe = {k: v for k, v in cimek.items() if len(v) > 1}
    cim(f"Azonos című receptek ({len(dupe)})")
    for v in dupe.values():
        gond += 1
        print(f"  „{v[0]['title']}”")
        for r in v:
            print(f"      id {r['id']:3d} | {r['category'][:24]:24s} | "
                  f"{'teljes' if teljes(r) else 'üres  '} | {r.get('url','')[:64] or '(nincs link)'}")
    if not dupe:
        print("  nincs")

    # 2. ugyanaz a link többször
    urlek = defaultdict(list)
    for r in R:
        if r.get("url"):
            urlek[r["url"].rstrip("/").lower()].append(r["id"])
    tobbszor = {u: i for u, i in urlek.items() if len(i) > 1}
    cim(f"Ugyanarra a linkre mutató receptek ({len(tobbszor)})")
    for u, i in tobbszor.items():
        gond += 1
        print(f"  {i} -> {u}")
    if not tobbszor:
        print("  nincs")

    # 3. a cím és a link más ételről szól
    cim("A cím és a link nem ugyanarról szól")
    gyanus = []
    for r in R:
        if not r.get("url") or r["category"] == GYUJTO_KATEGORIA:
            continue
        link_sz = szavak(re.sub(r"[-/_.]", " ", urlparse(r["url"]).path))
        cim_sz = szavak(r["title"])
        if not link_sz or not cim_sz:
            continue
        # tőegyezés is elég: „zoldborsoleves” ~ „zoldborso”
        if not any(a.startswith(b[:5]) or b.startswith(a[:5]) for a in link_sz for b in cim_sz):
            gyanus.append(r)
    for r in gyanus:
        gond += 1
        print(f"  id {r['id']:3d} | „{r['title']}” -> {r['url'][:70]}")
    if not gyanus:
        print("  nincs")

    # 4. mezők következetessége
    cim("A mezők következetessége")
    baj = [r for r in R if bool(r.get("offline")) != teljes(r)]
    nem_full = [r for r in R if teljes(r) and r.get("status") != "full"]
    ures_full = [r for r in R if not teljes(r) and r.get("status") == "full"]
    fel = [r for r in R if bool(r.get("ingredients")) != bool(r.get("steps"))]
    ismeretlen = [r for r in R if r.get("status") not in ("full", "link", "dead", "stub")]
    for felirat, tetelek in (
        ("az `offline` nem a tartalmat tükrözi", baj),
        ("van szövege, de a státusza nem `full`", nem_full),
        ("`full` státusz szöveg nélkül", ures_full),
        ("csak hozzávaló VAGY csak elkészítés", fel),
        ("ismeretlen státuszérték", ismeretlen),
    ):
        jel = "  ✓" if not tetelek else "  ✗"
        print(f"{jel} {felirat}: {len(tetelek)} {[r['id'] for r in tetelek][:15] if tetelek else ''}")
        gond += len(tetelek)
    print("  státuszok:", dict(Counter(r.get("status") for r in R)))

    # 5. kategóriák
    cim("Kategóriák")
    for c, n in Counter(r["category"] for r in R).most_common():
        print(f"  {n:3d}  {c}")

    # 6. gyanús címek és linkek
    cim("Gyanús címek")
    talalt = False
    for r in R:
        okok = []
        t = r["title"].strip()
        if re.match(r"^\d+\s+\w+\s+\w+", t) and r["category"] != GYUJTO_KATEGORIA:
            okok.append("több receptet felsoroló cikk lehet")
        if ekezettelen(t) in ("desszert", "leves, foetel", "egyeb", "recept"):
            okok.append("helykitöltő cím")
        if "helyett" in t.lower() or len(t) < 4:
            okok.append("inkább megjegyzés, mint cím")
        if okok:
            talalt = True
            gond += 1
            print(f"  id {r['id']:3d} | „{t}” -> {', '.join(okok)}")
    if not talalt:
        print("  nincs")

    cim("Gyanús linkek")
    talalt = False
    for r in R:
        u = r.get("url", "")
        if not u:
            continue
        host = urlparse(u).netloc
        if host.startswith("wwww") or " " in u or not re.match(r"^[\w.-]+\.[a-z]{2,}$", host):
            talalt = True
            gond += 1
            print(f"  id {r['id']:3d} | {u}")
    if not talalt:
        print("  nincs")

    print(f"\nÖsszesen {gond} megjegyzésre méltó tétel.")


if __name__ == "__main__":
    main()
