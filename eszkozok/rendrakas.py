#!/usr/bin/env python3
"""A receptadatok rendbetétele az index.html-ben.

Két dolgot csinál:
  1. alkalmazza az eszkozok/javitasok.json tételeit (cím, kategória, link, megjegyzés),
  2. egységesíti a `status` mezőt a tényleges tartalom alapján:
       full  = van hozzávaló és/vagy elkészítés
       dead  = nincs szöveg, és a link már nem él (a megjegyzés is ezt mondja)
       link  = nincs szöveg, de a link él
     (A régi "fetch" / "blocked" értékek a begyűjtés technikai állapotát jelölték,
      a megjelenítés sosem használta őket.)

Futtatás a repó gyökeréből:  python3 eszkozok/rendrakas.py [--szaraz]
A --szaraz csak kiírja, mi változna, és nem ír fájlba.
"""
import json
import re
import shutil
import sys
from pathlib import Path

GYOKER = Path(__file__).resolve().parent.parent
INDEX = GYOKER / "index.html"
JAVITASOK = Path(__file__).resolve().parent / "javitasok.json"
NAPLO = Path(__file__).resolve().parent / "valtozasok.md"


def receptek_betolt(html):
    t = re.search(r"const\s+RECIPES\s*=\s*", html)
    if not t:
        sys.exit("Nem találom a RECIPES tömböt az index.html-ben.")
    receptek, veg = json.JSONDecoder().raw_decode(html, t.end())
    while veg < len(html) and html[veg] in " \n\r\t;":
        veg += 1
    return receptek, t.start(), veg


def status_szerint(r):
    if r.get("ingredients") or r.get("steps"):
        return "full"
    if "nem érhető el" in (r.get("note") or "") or r.get("status") == "dead":
        return "dead"
    return "link"


def main():
    szaraz = "--szaraz" in sys.argv
    html = INDEX.read_text(encoding="utf-8")
    receptek, kezdet, veg = receptek_betolt(html)
    adat = json.loads(JAVITASOK.read_text(encoding="utf-8"))
    index = {r["id"]: r for r in receptek}

    naplo = ["# Változások", "", "## Javítások a javitasok.json alapján", ""]
    valtozott = 0

    for tetel in adat["javitasok"]:
        r = index.get(tetel["id"])
        if r is None:
            print(f"  ! nincs ilyen id: {tetel['id']} — kihagyva")
            continue
        sorok = []
        for mezo, uj in tetel.get("uj", {}).items():
            regi = r.get(mezo)
            if regi == uj:
                continue
            sorok.append(f"`{mezo}`: „{regi}” → **„{uj}”**" if not isinstance(uj, list)
                         else f"`{mezo}`: {len(regi or [])} elem → {len(uj)} elem")
            if not szaraz:
                r[mezo] = uj
        if "note" in tetel and (r.get("note") or "") != tetel["note"]:
            sorok.append("megjegyzés cserélve")
            if not szaraz:
                r["note"] = tetel["note"]
        if "note_hozzafuz" in tetel:
            meglevo = (r.get("note") or "").strip()
            # csak akkor fűzzük hozzá, ha még nincs benne — a script többször is futtatható
            uj_note = meglevo if tetel["note_hozzafuz"] in meglevo else \
                (meglevo + " " + tetel["note_hozzafuz"]).strip()
            if uj_note != meglevo:
                sorok.append("megjegyzés kiegészítve")
                if not szaraz:
                    r["note"] = uj_note
        if sorok:
            valtozott += 1
            naplo.append(f"- **{tetel['id']}. {r['title']}** — {'; '.join(sorok)}  \n  _{tetel['indok']}_")

    # törlések (összevont vagy fölösleges tételek)
    if adat.get("torlesek"):
        naplo += ["", "## Törlések", ""]
        for tetel in adat["torlesek"]:
            r = index.get(tetel["id"])
            if r is None:
                continue
            naplo.append(f"- **{tetel['id']}. {r['title']}** törölve  \n  _{tetel['indok']}_")
            print(f"  törölve: {tetel['id']}. {r['title']}")
            if not szaraz:
                del index[tetel["id"]]
        receptek = [r for r in receptek if r["id"] in index]

    # status egységesítése
    naplo += ["", "## A `status` mező egységesítése", ""]
    szamlalo = {}
    status_valtozott = 0
    for r in receptek:
        uj = status_szerint(r)
        szamlalo[uj] = szamlalo.get(uj, 0) + 1
        if r.get("status") != uj:
            status_valtozott += 1
            if not szaraz:
                r["status"] = uj
    naplo.append(f"- {status_valtozott} recept státusza frissült a tényleges tartalom alapján")
    naplo.append(f"- az új eloszlás: " + ", ".join(f"`{k}`: {v}" for k, v in sorted(szamlalo.items())))

    print(f"{valtozott} recept adatai javítva, {status_valtozott} státusz egységesítve.")
    if szaraz:
        print("(száraz futás — nem írtam fájlba)")
        print("\n".join(naplo))
        return

    # EMOJI kiegészítése az új kategóriákkal
    for kat, emoji in adat.get("uj_kategoria_emoji", {}).items():
        if f"'{kat}'" not in html:
            html = html.replace(
                "const EMOJI={'Levesek':'🍜'",
                f"const EMOJI={{'{kat}':'{emoji}','Levesek':'🍜'", 1)
            naplo.append(f"- új kategória ikonja: {emoji} {kat}")

    # az EMOJI-csere után újra megkeressük a tömb helyét, hogy a pozíciók stimmeljenek
    _, kezdet, veg = receptek_betolt(html)
    # az index a betöltött objektumokat tartja, és a javítások ezeken történtek
    uj_tomb = "const RECIPES = " + json.dumps(list(index.values()), ensure_ascii=False) + ";\n"
    html = html[:kezdet] + uj_tomb + html[veg:]

    offline = sum(1 for r in index.values() if r.get("offline"))
    html = re.sub(r'(<div class="sub" id="sub">)[^<]*(</div>)',
                  rf"\g<1>{len(index)} recept &middot; {offline} teljes szöveggel (offline)\g<2>",
                  html, count=1)

    shutil.copy2(INDEX, INDEX.with_suffix(".html.bak"))
    INDEX.write_text(html, encoding="utf-8")
    NAPLO.write_text("\n".join(naplo) + "\n", encoding="utf-8")
    print(f"index.html frissítve (mentés: {INDEX.with_suffix('.html.bak').name}), napló: {NAPLO.relative_to(GYOKER)}")


if __name__ == "__main__":
    main()
