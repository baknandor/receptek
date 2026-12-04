#!/usr/bin/env python3
"""Receptgyűjtő — a hiányzó receptek összeszedése offline használatra.

Az index.html-ben sok recept csak egy link: nincs benne hozzávaló és elkészítés.
Ez a program kigyűjti ezeket, végigmegy rajtuk, kiszedi a recept szövegét, majd
visszaírja az index.html-be, hogy internet nélkül is olvasható legyen.

Használat a repó gyökeréből, ebben a sorrendben:

    python3 gyujto/receptgyujto.py allapot      # mi van most a fájlban
    python3 gyujto/receptgyujto.py linkek       # a hiányzó receptek és linkjeik
    python3 gyujto/receptgyujto.py gyujt        # letöltés + kinyerés (ez tart sokáig)
    python3 gyujto/receptgyujto.py beolvaszt    # visszaírás az index.html-be

Hasznos még:

    python3 gyujto/receptgyujto.py teszt <url>          # egy oldal kipróbálása
    python3 gyujto/receptgyujto.py gyujt --azonosito 23,24 --frissit
    python3 gyujto/receptgyujto.py gyujt --bongeszo     # ha az oldal blokkolja a letöltést
    python3 gyujto/receptgyujto.py gyujt --kepek        # a fotókat is letölti
    python3 gyujto/receptgyujto.py kezi-sablon          # a kézzel pótolandókhoz

FONTOS: a beolvasztás alapból NEM írja át a recept címét és kategóriáját —
azokat kézzel rendeztük (lásd eszkozok/javitasok.json). Csak a hozzávalókat,
az elkészítést és a fotót tölti ki. A forrásoldal címét a jelentésben látod,
és a --cim-frissites kapcsolóval kérheted az átvételét.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import mimetypes
import random
import re
import shutil
import sys
import time
import urllib.robotparser
from datetime import datetime
from pathlib import Path
from urllib.parse import quote, urlparse

try:
    import requests
except ImportError:
    sys.exit("Hiányzik a 'requests' csomag. Telepítsd: pip install -r gyujto/requirements.txt")

sys.path.insert(0, str(Path(__file__).resolve().parent))
import parserek  # noqa: E402

GYOKER = Path(__file__).resolve().parent.parent
SCRIPT_DIR = Path(__file__).resolve().parent
INDEX_HTML = GYOKER / "index.html"
ADAT = SCRIPT_DIR / "adat"
CACHE = ADAT / "cache"
KEPEK = ADAT / "kepek"
HIANYZO_JSON = ADAT / "hianyzo_receptek.json"
HIANYZO_MD = ADAT / "hianyzo_receptek.md"
LINKEK_TXT = ADAT / "linkek.txt"
BEGYUJTOTT_JSON = ADAT / "begyujtott.json"
KEZI_JSON = ADAT / "kezi_receptek.json"
JELENTES_MD = ADAT / "jelentes.md"

# Ezek nem receptek, hanem receptlistára mutató cikkek — alapból kihagyjuk.
GYUJTO_KATEGORIA = "Ötletek, gyűjtemények"

FEJLECEK = {
    "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                   "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "hu-HU,hu;q=0.9,en-US;q=0.6,en;q=0.4",
}


# --- index.html kezelése ---------------------------------------------------


def receptek_betolt(html: str):
    t = re.search(r"const\s+RECIPES\s*=\s*", html)
    if not t:
        sys.exit("Nem találom a 'const RECIPES = [...]' részt az index.html-ben.")
    receptek, veg = json.JSONDecoder().raw_decode(html, t.end())
    while veg < len(html) and html[veg] in " \n\r\t;":
        veg += 1
    return receptek, t.start(), veg


def receptek_kiir(html: str, receptek: list[dict]) -> str:
    _, kezdet, veg = receptek_betolt(html)
    html = html[:kezdet] + "const RECIPES = " + json.dumps(receptek, ensure_ascii=False) + ";\n" + html[veg:]
    offline = sum(1 for r in receptek if r.get("offline"))
    return re.sub(r'(<div class="sub" id="sub">)[^<]*(</div>)',
                  rf"\g<1>{len(receptek)} recept &middot; {offline} teljes szöveggel (offline)\g<2>",
                  html, count=1)


def hianyos_e(r: dict) -> bool:
    return not (r.get("ingredients") or r.get("steps"))


def olvas_index():
    if not INDEX_HTML.exists():
        sys.exit(f"Nincs meg az index.html itt: {INDEX_HTML}")
    html = INDEX_HTML.read_text(encoding="utf-8")
    return html, receptek_betolt(html)[0]


# --- letöltés --------------------------------------------------------------


class Letolto:
    """HTTP letöltés cache-sel, udvarias várakozással, böngésző- és archívum-tartalékkal."""

    def __init__(self, delay=2.5, frissit=False, bongeszo=False, wayback=True,
                 robots="figyelmeztet", idokorlat=30):
        self.delay, self.frissit, self.bongeszo_kert = delay, frissit, bongeszo
        self.wayback, self.robots_mod, self.idokorlat = wayback, robots, idokorlat
        self.utolso: dict[str, float] = {}
        self.robots_cache: dict[str, object] = {}
        self._bongeszo = self._playwright = None
        self.session = requests.Session()
        self.session.headers.update(FEJLECEK)

    def _var(self, host: str) -> None:
        if (utolso := self.utolso.get(host)) is not None:
            marad = self.delay + random.uniform(0, self.delay * 0.4) - (time.time() - utolso)
            if marad > 0:
                time.sleep(marad)
        self.utolso[host] = time.time()

    def _cache_fajl(self, url: str) -> Path:
        return CACHE / (hashlib.sha1(url.encode("utf-8")).hexdigest() + ".html")

    def robots_engedi(self, url: str) -> bool:
        if self.robots_mod == "ki":
            return True
        host = urlparse(url).netloc
        if host not in self.robots_cache:
            rp = urllib.robotparser.RobotFileParser()
            rp.set_url(f"{urlparse(url).scheme}://{host}/robots.txt")
            try:
                rp.read()
            except Exception:
                rp = None
            self.robots_cache[host] = rp
        rp = self.robots_cache[host]
        try:
            return rp.can_fetch(FEJLECEK["User-Agent"], url) if rp else True
        except Exception:
            return True

    def _bongeszovel(self, url: str):
        try:
            if self._bongeszo is None:
                from playwright.sync_api import sync_playwright
                self._playwright = sync_playwright().start()
                self._bongeszo = self._playwright.chromium.launch(headless=True)
            oldal = self._bongeszo.new_page(user_agent=FEJLECEK["User-Agent"], locale="hu-HU")
            oldal.goto(url, timeout=self.idokorlat * 1000, wait_until="domcontentloaded")
            try:
                oldal.wait_for_load_state("networkidle", timeout=8000)
            except Exception:
                pass
            tartalom = oldal.content()
            oldal.close()
            return tartalom
        except ImportError:
            print("   ! A --bongeszo módhoz: pip install playwright && playwright install chromium")
        except Exception as hiba:
            print(f"   ! böngésző hiba: {hiba}")
        return None

    def _wayback_url(self, url: str):
        try:
            valasz = self.session.get(
                f"https://archive.org/wayback/available?url={quote(url, safe='')}",
                timeout=self.idokorlat)
            pillanat = valasz.json().get("archived_snapshots", {}).get("closest", {})
            if pillanat.get("available") and pillanat.get("url"):
                return pillanat["url"]
        except Exception:
            pass
        return None

    def zar(self):
        try:
            if self._bongeszo:
                self._bongeszo.close()
            if self._playwright:
                self._playwright.stop()
        except Exception:
            pass

    def letolt(self, url: str):
        """(html, tényleges_url, megjegyzés) — a html None, ha nem sikerült."""
        cache_fajl = self._cache_fajl(url)
        if cache_fajl.exists() and not self.frissit:
            return cache_fajl.read_text(encoding="utf-8", errors="replace"), url, "cache"

        if not self.robots_engedi(url):
            if self.robots_mod == "kihagy":
                return None, url, "robots.txt tiltja"
            print("   ! a robots.txt tiltja (folytatom, mert --robots=figyelmeztet)")

        hiba = ""
        self._var(urlparse(url).netloc)
        for probalkozas in range(3):
            try:
                valasz = self.session.get(url, timeout=self.idokorlat, allow_redirects=True)
                if valasz.status_code == 200 and valasz.text.strip():
                    valasz.encoding = valasz.encoding or valasz.apparent_encoding
                    cache_fajl.write_text(valasz.text, encoding="utf-8")
                    return valasz.text, valasz.url, "közvetlen"
                hiba = f"HTTP {valasz.status_code}"
                if valasz.status_code in (401, 403, 404, 429):
                    break           # itt az újrapróbálkozás nem segít
            except requests.RequestException as e:
                hiba = type(e).__name__
            time.sleep(2 ** probalkozas)

        if self.bongeszo_kert:
            print(f"   → böngészővel újrapróbálom ({hiba})")
            if (tartalom := self._bongeszovel(url)):
                cache_fajl.write_text(tartalom, encoding="utf-8")
                return tartalom, url, "böngésző"

        if self.wayback and (archiv := self._wayback_url(url)):
            print("   → archívumból (web.archive.org)")
            self._var("web.archive.org")
            try:
                valasz = self.session.get(archiv, timeout=self.idokorlat * 2)
                if valasz.status_code == 200 and valasz.text.strip():
                    cache_fajl.write_text(valasz.text, encoding="utf-8")
                    return valasz.text, archiv, "archívum"
            except requests.RequestException as e:
                hiba = f"archívum: {type(e).__name__}"

        return None, url, hiba or "ismeretlen hiba"

    def kep_letolt(self, url: str, azonosito: int) -> str:
        if not url or url.startswith("data:"):
            return ""
        try:
            self._var(urlparse(url).netloc)
            valasz = self.session.get(url, timeout=self.idokorlat)
            if valasz.status_code != 200 or not valasz.content:
                return ""
            tipus = valasz.headers.get("Content-Type", "").split(";")[0].strip()
            kit = mimetypes.guess_extension(tipus) or Path(urlparse(url).path).suffix or ".jpg"
            KEPEK.mkdir(parents=True, exist_ok=True)
            fajl = KEPEK / f"{azonosito}{'.jpg' if kit == '.jpe' else kit}"
            fajl.write_bytes(valasz.content)
            return str(fajl.relative_to(SCRIPT_DIR))
        except Exception:
            return ""


# --- parancsok -------------------------------------------------------------


def parancs_allapot(args):
    _, receptek = olvas_index()
    hianyzo = [r for r in receptek if hianyos_e(r)]
    print(f"index.html: {len(receptek)} recept")
    print(f"  teljes (offline olvasható): {len(receptek) - len(hianyzo)}")
    print(f"  hiányzó (csak link):        {len(hianyzo)}")
    from collections import Counter
    for forras, db in Counter(r.get("source") or "?" for r in hianyzo).most_common():
        print(f"    {db:3d}  {forras}")
    if BEGYUJTOTT_JSON.exists():
        b = json.loads(BEGYUJTOTT_JSON.read_text(encoding="utf-8"))
        print(f"\nbegyujtott.json: {len(b)} feldolgozva, "
              f"ebből {sum(1 for r in b.values() if r.get('siker'))} sikeres")


def _celok(receptek, args):
    if args.azonosito:
        kert = {int(x) for x in re.split(r"[,\s]+", args.azonosito) if x.strip()}
        celok = [r for r in receptek if r["id"] in kert]
    else:
        celok = [r for r in receptek if r.get("url") and (args.mind or hianyos_e(r))]
        if not args.gyujtocikkekkel:
            celok = [r for r in celok if r.get("category") != GYUJTO_KATEGORIA]
    return celok[: args.limit] if args.limit else celok


def parancs_linkek(args):
    _, receptek = olvas_index()
    hianyzo = sorted((r for r in receptek if hianyos_e(r)),
                     key=lambda r: (r.get("source") or "", r["id"]))
    ADAT.mkdir(parents=True, exist_ok=True)
    kimenet = [{k: r.get(k, "") for k in ("id", "title", "category", "source", "url", "status")}
               for r in hianyzo]
    HIANYZO_JSON.write_text(json.dumps(kimenet, ensure_ascii=False, indent=2), encoding="utf-8")

    sorok = [f"# Hiányzó receptek ({len(kimenet)} db)", "",
             f"Kigyűjtve: {datetime.now():%Y-%m-%d %H:%M}", ""]
    aktualis = None
    for r in kimenet:
        if r["source"] != aktualis:
            aktualis = r["source"]
            sorok += ["", f"## {aktualis or 'ismeretlen forrás'}", ""]
        link = f"<{r['url']}>" if r["url"] else "*(nincs link)*"
        sorok.append(f"- **{r['id']}. {r['title']}** — {r['category']} — {link}")
    HIANYZO_MD.write_text("\n".join(sorok) + "\n", encoding="utf-8")
    LINKEK_TXT.write_text("\n".join(r["url"] for r in kimenet if r["url"]) + "\n", encoding="utf-8")

    print(f"{len(kimenet)} hiányzó recept, ebből {sum(1 for r in kimenet if r['url'])} db-nak van linkje.")
    for p in (HIANYZO_JSON, HIANYZO_MD, LINKEK_TXT):
        print(f"  → {p.relative_to(GYOKER)}")


def parancs_gyujt(args):
    _, receptek = olvas_index()
    celok = _celok(receptek, args)
    if not celok:
        print("Nincs mit gyűjteni.")
        return

    ADAT.mkdir(parents=True, exist_ok=True)
    CACHE.mkdir(parents=True, exist_ok=True)
    begyujtott = json.loads(BEGYUJTOTT_JSON.read_text(encoding="utf-8")) if BEGYUJTOTT_JSON.exists() else {}
    letolto = Letolto(args.delay, args.frissit, args.bongeszo, not args.nincs_archivum,
                      args.robots, args.idokorlat)

    print(f"{len(celok)} recept begyűjtése indul (várakozás kérések közt: {args.delay}s)\n")
    sikeres = 0
    try:
        for sorszam, recept in enumerate(celok, 1):
            kulcs = str(recept["id"])
            if begyujtott.get(kulcs, {}).get("siker") and not args.frissit:
                print(f"[{sorszam}/{len(celok)}] {recept['title']} — már megvan, kihagyom")
                sikeres += 1
                continue
            print(f"[{sorszam}/{len(celok)}] {recept['title']}\n   {recept['url']}")
            html, tenyleges_url, megjegyzes = letolto.letolt(recept["url"])
            if not html:
                print(f"   ✗ nem sikerült: {megjegyzes}")
                begyujtott[kulcs] = {"id": recept["id"], "title": recept["title"],
                                     "url": recept["url"], "siker": False, "hiba": megjegyzes,
                                     "idopont": datetime.now().isoformat(timespec="seconds")}
            else:
                e = parserek.kinyer(html, tenyleges_url)
                rendben = bool(e["ingredients"]) and bool(e["steps"])
                jel = "✓" if rendben else ("~" if (e["ingredients"] or e["steps"]) else "✗")
                print(f"   {jel} {len(e['ingredients'])} hozzávaló, {len(e['steps'])} lépés "
                      f"[{e['modszer']}, {megjegyzes}]")
                if e["title"] and e["title"].lower() != recept["title"].lower():
                    print(f"   ℹ a forrásoldal címe: „{e['title']}”")
                begyujtott[kulcs] = {
                    "id": recept["id"], "title": recept["title"], "url": recept["url"],
                    "vegso_url": tenyleges_url, "forras_cim": e["title"],
                    "ingredients": e["ingredients"], "steps": e["steps"], "image": e["image"],
                    "modszer": e["modszer"], "letoltes": megjegyzes, "siker": rendben,
                    "reszleges": bool(e["ingredients"] or e["steps"]) and not rendben,
                    "idopont": datetime.now().isoformat(timespec="seconds")}
                if args.kepek and e["image"]:
                    begyujtott[kulcs]["kep_fajl"] = letolto.kep_letolt(e["image"], recept["id"])
                sikeres += int(rendben)
            BEGYUJTOTT_JSON.write_text(json.dumps(begyujtott, ensure_ascii=False, indent=1),
                                       encoding="utf-8")
    except KeyboardInterrupt:
        print("\nMegszakítva — az eddigi eredmény elmentve, a parancs újraindítható.")
    finally:
        letolto.zar()

    _jelentes_ir(begyujtott)
    print(f"\nKész: {sikeres}/{len(celok)} teljes recept.")
    print(f"  → {BEGYUJTOTT_JSON.relative_to(GYOKER)}\n  → {JELENTES_MD.relative_to(GYOKER)}")
    print("  Beolvasztás: python3 gyujto/receptgyujto.py beolvaszt")


def _jelentes_ir(begyujtott: dict):
    teljes = [r for r in begyujtott.values() if r.get("siker")]
    reszleges = [r for r in begyujtott.values() if r.get("reszleges")]
    rossz = [r for r in begyujtott.values() if not r.get("siker") and not r.get("reszleges")]
    sorok = ["# Begyűjtési jelentés", "", f"Készült: {datetime.now():%Y-%m-%d %H:%M}", "",
             f"- teljes (hozzávaló + elkészítés): **{len(teljes)}**",
             f"- részleges (csak az egyik): **{len(reszleges)}**",
             f"- sikertelen: **{len(rossz)}**", ""]
    eltero = [r for r in teljes if r.get("forras_cim")
              and r["forras_cim"].lower() != (r.get("title") or "").lower()]
    if eltero:
        sorok += ["## Ahol a forrásoldal címe más, mint a miénk", "",
                  "(A beolvasztás nem írja át a címet. Ha valamelyiket át akarod venni, "
                  "a `--cim-frissites` kapcsolóval teheted, vagy kézzel.)", ""]
        sorok += [f"- **{r['id']}.** nálunk: „{r['title']}” — forrás: „{r['forras_cim']}”"
                  for r in sorted(eltero, key=lambda x: x["id"])]
        sorok.append("")
    for felirat, tetelek in (("Részleges", reszleges), ("Sikertelen", rossz)):
        if tetelek:
            sorok += [f"## {felirat}", ""]
            for r in sorted(tetelek, key=lambda x: x["id"]):
                reszlet = r.get("hiba") or (f"{len(r.get('ingredients', []))} hozzávaló / "
                                            f"{len(r.get('steps', []))} lépés")
                sorok.append(f"- **{r['id']}. {r['title']}** — {reszlet} — <{r['url']}>")
            sorok.append("")
    if reszleges or rossz:
        sorok += ["Kézi pótlás: `python3 gyujto/receptgyujto.py kezi-sablon`, majd a "
                  "`gyujto/adat/kezi_receptek.json` kitöltése és `beolvaszt`.", ""]
    JELENTES_MD.write_text("\n".join(sorok), encoding="utf-8")


def _kep_adaturi(rekord: dict, max_kb: int) -> str:
    if not (fajl_ut := rekord.get("kep_fajl")):
        return ""
    fajl = SCRIPT_DIR / fajl_ut
    if not fajl.exists():
        return ""
    adat = fajl.read_bytes()
    if len(adat) > max_kb * 1024:
        try:                      # ha van Pillow, kicsinyítünk, hogy beférjen
            import io
            from PIL import Image
            kep = Image.open(io.BytesIO(adat))
            kep.thumbnail((700, 700))
            puffer = io.BytesIO()
            kep.convert("RGB").save(puffer, format="JPEG", quality=72, optimize=True)
            adat = puffer.getvalue()
        except Exception:
            return ""
        if len(adat) > max_kb * 1024:
            return ""
        return "data:image/jpeg;base64," + base64.b64encode(adat).decode("ascii")
    tipus = mimetypes.guess_type(fajl.name)[0] or "image/jpeg"
    return f"data:{tipus};base64," + base64.b64encode(adat).decode("ascii")


def parancs_beolvaszt(args):
    html, receptek = olvas_index()
    if not BEGYUJTOTT_JSON.exists() and not KEZI_JSON.exists():
        sys.exit("Nincs begyűjtött adat. Előbb: python3 gyujto/receptgyujto.py gyujt")

    begyujtott = json.loads(BEGYUJTOTT_JSON.read_text(encoding="utf-8")) if BEGYUJTOTT_JSON.exists() else {}
    if KEZI_JSON.exists():        # a kézi adat felülírja a letöltöttet
        for kulcs, ertek in json.loads(KEZI_JSON.read_text(encoding="utf-8")).items():
            if ertek.get("ingredients") or ertek.get("steps"):
                begyujtott[str(kulcs)] = {**begyujtott.get(str(kulcs), {}), **ertek,
                                          "siker": True, "modszer": "kézi"}

    frissitve = kihagyva = 0
    for recept in receptek:
        rekord = begyujtott.get(str(recept["id"]))
        if not rekord:
            continue
        hozzavalok, lepesek = rekord.get("ingredients") or [], rekord.get("steps") or []
        if not (hozzavalok or lepesek):
            continue
        if not hianyos_e(recept) and not args.felulir:
            kihagyva += 1
            continue
        if not (hozzavalok and lepesek) and not args.reszlegeset_is:
            kihagyva += 1
            continue

        recept["ingredients"], recept["steps"] = hozzavalok, lepesek
        recept["offline"] = True
        recept["status"] = "full"          # a mező a tartalmat jelöli: full / link / dead
        if args.cim_frissites and rekord.get("forras_cim"):
            recept["title"] = rekord["forras_cim"]
        if "web.archive.org" in (rekord.get("vegso_url") or ""):
            megj = (recept.get("note") or "").strip()
            kiegeszites = "A szöveg a webarchívum mentéséből származik."
            if kiegeszites not in megj:
                recept["note"] = (megj + " " + kiegeszites).strip()
        if args.kep_beagyaz and (adaturi := _kep_adaturi(rekord, args.max_kep_kb)):
            recept["image"] = adaturi
        elif rekord.get("image") and not recept.get("image"):
            recept["image"] = rekord["image"]
        frissitve += 1

    shutil.copy2(INDEX_HTML, INDEX_HTML.with_suffix(".html.bak"))
    INDEX_HTML.write_text(receptek_kiir(html, receptek), encoding="utf-8")
    offline = sum(1 for r in receptek if r.get("offline"))
    print(f"{frissitve} recept frissítve, {kihagyva} kihagyva.")
    print(f"Az index.html-ben most {offline}/{len(receptek)} recept olvasható offline.")
    print("Biztonsági mentés: index.html.bak")
    print("Érdemes utána: python3 eszkozok/ellenoriz.py")


def parancs_kezi_sablon(args):
    _, receptek = olvas_index()
    begyujtott = json.loads(BEGYUJTOTT_JSON.read_text(encoding="utf-8")) if BEGYUJTOTT_JSON.exists() else {}
    meglevo = json.loads(KEZI_JSON.read_text(encoding="utf-8")) if KEZI_JSON.exists() else {}
    sablon = {}
    for r in receptek:
        if not hianyos_e(r) or r.get("category") == GYUJTO_KATEGORIA:
            continue
        rekord = begyujtott.get(str(r["id"])) or {}
        if rekord.get("siker"):
            continue
        sablon[str(r["id"])] = meglevo.get(str(r["id"])) or {
            "title": r.get("title", ""), "url": r.get("url", ""),
            "ingredients": rekord.get("ingredients", []), "steps": rekord.get("steps", [])}
    ADAT.mkdir(parents=True, exist_ok=True)
    KEZI_JSON.write_text(json.dumps(sablon, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"{len(sablon)} recept vár kézi kitöltésre: {KEZI_JSON.relative_to(GYOKER)}")


def parancs_teszt(args):
    letolto = Letolto(0, args.frissit, args.bongeszo, not args.nincs_archivum,
                      args.robots, args.idokorlat)
    try:
        html, tenyleges_url, megjegyzes = letolto.letolt(args.url)
    finally:
        letolto.zar()
    if not html:
        sys.exit(f"Nem sikerült letölteni: {megjegyzes}")
    e = parserek.kinyer(html, tenyleges_url)
    print(f"Letöltés: {megjegyzes}  |  parser: {e['modszer']}")
    print(f"Cím:  {e['title']}\nKép:  {e['image']}")
    print(f"\nHozzávalók ({len(e['ingredients'])}):")
    for x in e["ingredients"]:
        print("  -", x)
    print(f"\nElkészítés ({len(e['steps'])}):")
    for i, x in enumerate(e["steps"], 1):
        print(f"  {i}. {x}")


# --- CLI -------------------------------------------------------------------


def main(argv=None):
    p = argparse.ArgumentParser(
        description="Receptgyűjtő: a hiányzó receptek összeszedése offline használatra.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__.split("Használat")[-1])
    alp = p.add_subparsers(dest="parancs", required=True)

    def halozat(sp):
        sp.add_argument("--delay", type=float, default=2.5,
                        help="várakozás a kérések közt másodpercben (alap: 2.5)")
        sp.add_argument("--idokorlat", type=int, default=30, help="letöltési időkorlát (mp)")
        sp.add_argument("--frissit", action="store_true", help="a cache megkerülése")
        sp.add_argument("--bongeszo", action="store_true",
                        help="ha a sima letöltés nem megy, Playwright böngészővel próbálja")
        sp.add_argument("--nincs-archivum", action="store_true",
                        help="ne próbálkozzon a web.archive.org mentésével")
        sp.add_argument("--robots", choices=["figyelmeztet", "kihagy", "ki"], default="figyelmeztet",
                        help="mi legyen, ha a robots.txt tiltja (alap: figyelmeztet)")

    sp = alp.add_parser("allapot", help="mennyi recept teljes és mennyi hiányzik")
    sp.set_defaults(func=parancs_allapot)

    sp = alp.add_parser("linkek", help="hiányzó receptek és linkjeik kigyűjtése")
    sp.set_defaults(func=parancs_linkek)

    sp = alp.add_parser("gyujt", help="receptek letöltése és kinyerése")
    sp.add_argument("--azonosito", help="csak ezek az id-k, vesszővel (pl. 23,24)")
    sp.add_argument("--mind", action="store_true", help="a már meglévőket is gyűjtse újra")
    sp.add_argument("--limit", type=int, help="csak az első N recept")
    sp.add_argument("--kepek", action="store_true", help="a fotókat is töltse le")
    sp.add_argument("--gyujtocikkekkel", action="store_true",
                    help=f"a(z) „{GYUJTO_KATEGORIA}” kategóriát is próbálja (alapból kihagyja)")
    halozat(sp)
    sp.set_defaults(func=parancs_gyujt)

    sp = alp.add_parser("beolvaszt", help="a begyűjtött adat visszaírása az index.html-be")
    sp.add_argument("--felulir", action="store_true",
                    help="a már meglévő (kézzel írt) recepteket is írja felül")
    sp.add_argument("--reszlegeset-is", action="store_true",
                    help="a hiányos (csak hozzávaló vagy csak lépés) recepteket is írja be")
    sp.add_argument("--cim-frissites", action="store_true",
                    help="vegye át a forrásoldal címét (alapból a mi címünk marad)")
    sp.add_argument("--kep-beagyaz", action="store_true",
                    help="a letöltött fotók beágyazása az index.html-be (offline kép)")
    sp.add_argument("--max-kep-kb", type=int, default=250,
                    help="beágyazott kép maximális mérete kB-ban (alap: 250)")
    sp.set_defaults(func=parancs_beolvaszt)

    sp = alp.add_parser("kezi-sablon", help="sablon a kézzel pótolandó receptekhez")
    sp.set_defaults(func=parancs_kezi_sablon)

    sp = alp.add_parser("teszt", help="egy URL kipróbálása (parser hangoláshoz)")
    sp.add_argument("url")
    halozat(sp)
    sp.set_defaults(func=parancs_teszt)

    args = p.parse_args(argv)
    args.func(args)


if __name__ == "__main__":
    main()
