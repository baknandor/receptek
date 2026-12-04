"""Recept-kinyerő logika.

Több stratégiát próbálunk sorban, és a legteljesebb eredményt tartjuk meg:

1. JSON-LD (schema.org/Recipe)  — a legtöbb mai receptoldal ezt küldi
2. Recept-plugin és oldal-specifikus CSS szelektorok (WPRM, Tasty Recipes, nosalty…)
3. Microdata (itemprop="recipeIngredient" stb.)
4. Heurisztika: a „Hozzávalók” / „Elkészítés” felirat utáni lista

Az eredmény mindig ugyanaz a szótár:
    {"title": str, "ingredients": [str], "steps": [str], "image": str, "modszer": str}
"""

from __future__ import annotations

import html as htmllib
import json
import re
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup

# --- zajszűrés -------------------------------------------------------------

SZEMET_MINTAK = [
    r"^\s*$",
    r"^(hozzávalók|elkészítés|elkészítése|leírás|lépések|instructions|ingredients)\s*:?\s*$",
    r"^(nyomtat|nyomtatás|megosztás|megosztom|kedvencekhez|hirdetés|reklám)\b",
    r"^(facebook|instagram|pinterest|twitter|tiktok|youtube)\b",
    r"cookie",
    r"^(kapcsolódó|hasonló) (recept|cikk)",
    r"^(előkészítés|elkészítési) idő\s*:",
    r"^\d+\s*(perc|óra|adag)\s*$",
    r"^(feliratkoz|hírlevél|iratkozz)",
    r"^(értékel|szavaz|csillag)",
]
SZEMET_RE = re.compile("|".join(SZEMET_MINTAK), re.I)

HOZZAVALO_FEJLEC_RE = re.compile(r"hozzával|alapanyag|amire szükség|ingredient", re.I)
ELKESZITES_FEJLEC_RE = re.compile(
    r"elkészít|elkészülés|hogyan készül|a készítés menete|lépés|instruction|method", re.I)
FEJLEC_TAGEK = ("h1", "h2", "h3", "h4", "h5", "h6")


def szoveg_tisztit(s: str) -> str:
    if not s:
        return ""
    s = htmllib.unescape(str(s))
    s = s.replace(" ", " ").replace("​", "").replace("\xad", "")
    s = re.sub(r"\s*\n\s*", " ", s)
    s = re.sub(r"[ \t]{2,}", " ", s)
    return s.strip(" \t\r\n·•-–—;,")


def html_szoveg(s: str) -> str:
    """JSON-LD mezőkben gyakran van HTML — abból csinálunk sima szöveget."""
    if not s:
        return ""
    if "<" in s and ">" in s:
        s = BeautifulSoup(s, "html.parser").get_text("\n")
    return s


def lista_tisztit(elemek, max_hossz: int = 600) -> list[str]:
    """Sorok tisztítása, szemét és duplikátum kidobása, sorrend megtartásával."""
    ki, latott = [], set()
    for e in elemek or []:
        t = szoveg_tisztit(e)
        if not t or len(t) < 2 or SZEMET_RE.search(t):
            continue
        t = re.sub(r"^\d{1,2}\s*[.)]\s+", "", t)   # „1. ” a lépés elejéről
        if len(t) > max_hossz:
            t = t[:max_hossz].rsplit(" ", 1)[0] + "…"
        if t.lower() in latott:
            continue
        latott.add(t.lower())
        ki.append(t)
    return ki


def _szoveg_lepesekre(szoveg: str) -> list[str]:
    szoveg = html_szoveg(szoveg)
    sorok = [s for s in re.split(r"\n+", szoveg) if s.strip()]
    if len(sorok) > 1:
        return sorok
    egy = sorok[0] if sorok else ""
    darabok = [d for d in re.split(r"(?:(?<=\.)|(?<=\s))\d{1,2}\s*[.)]\s+", egy) if len(d.strip()) > 15]
    return darabok if len(darabok) > 1 else ([egy] if egy.strip() else [])


# --- 1. JSON-LD ------------------------------------------------------------


def _jsonld_objektumok(adat):
    if isinstance(adat, list):
        for x in adat:
            yield from _jsonld_objektumok(x)
    elif isinstance(adat, dict):
        yield adat
        for kulcs in ("@graph", "mainEntity", "mainEntityOfPage", "itemListElement", "hasPart"):
            if kulcs in adat:
                yield from _jsonld_objektumok(adat[kulcs])


def _recept_e(obj: dict) -> bool:
    t = obj.get("@type") or obj.get("type")
    if isinstance(t, list):
        return any(str(x).lower() == "recipe" for x in t)
    return str(t).lower() == "recipe"


def _kep_url(ertek) -> str:
    if not ertek:
        return ""
    if isinstance(ertek, str):
        return ertek
    if isinstance(ertek, list):
        for e in ertek:
            if (u := _kep_url(e)):
                return u
        return ""
    if isinstance(ertek, dict):
        return _kep_url(ertek.get("url") or ertek.get("contentUrl") or "")
    return ""


def _lepesek_jsonld(ertek) -> list[str]:
    ki: list[str] = []
    if isinstance(ertek, str):
        ki.extend(_szoveg_lepesekre(ertek))
    elif isinstance(ertek, list):
        for e in ertek:
            ki.extend(_lepesek_jsonld(e))
    elif isinstance(ertek, dict):
        if str(ertek.get("@type", "")).lower() == "howtosection":
            nev = szoveg_tisztit(html_szoveg(ertek.get("name", "")))
            alap = _lepesek_jsonld(ertek.get("itemListElement") or ertek.get("steps") or [])
            if nev and alap:
                ki.append(nev + ":")
            ki.extend(alap)
        else:
            ki.extend(_szoveg_lepesekre(
                ertek.get("text") or ertek.get("name") or ertek.get("description") or ""))
    return ki


def parse_jsonld(soup: BeautifulSoup) -> dict | None:
    for tag in soup.find_all("script", type=re.compile(r"ld\+json", re.I)):
        nyers = tag.string or tag.get_text() or ""
        if not nyers.strip():
            continue
        try:
            adat = json.loads(nyers)
        except json.JSONDecodeError:
            try:   # néhány oldal hibás JSON-t küld (fölös vessző a végén)
                adat = json.loads(re.sub(r",\s*([}\]])", r"\1", nyers), strict=False)
            except json.JSONDecodeError:
                continue
        for obj in _jsonld_objektumok(adat):
            if not isinstance(obj, dict) or not _recept_e(obj):
                continue
            hozzavalok = obj.get("recipeIngredient") or obj.get("ingredients") or []
            if isinstance(hozzavalok, str):
                hozzavalok = _szoveg_lepesekre(hozzavalok)
            lepesek = _lepesek_jsonld(obj.get("recipeInstructions") or [])
            if hozzavalok or lepesek:
                return {
                    "title": szoveg_tisztit(html_szoveg(obj.get("name", ""))),
                    "ingredients": lista_tisztit(html_szoveg(h) for h in hozzavalok),
                    "steps": lista_tisztit(lepesek),
                    "image": _kep_url(obj.get("image")),
                    "modszer": "json-ld",
                }
    return None


# --- 2. CSS szelektorok ----------------------------------------------------

PLUGIN_SZELEKTOROK = {
    "ing": [".wprm-recipe-ingredient", ".tasty-recipes-ingredients li",
            ".tasty-recipes-ingredients-body li", ".ERSIngredients li",
            ".recipe-ingredients li", ".ingredients li", "ul.ingredient-list li"],
    "step": [".wprm-recipe-instruction-text", ".tasty-recipes-instructions li",
             ".tasty-recipes-instructions-body li", ".ERSInstructions li",
             ".recipe-instructions li", ".instructions li"],
}

# Oldal-specifikus finomhangolás. Ha egy oldalról nem jön át az adat,
# ITT érdemes szelektort hozzáadni (próbálgatás: `receptgyujto.py teszt <url>`).
OLDAL_SZELEKTOROK = {
    "nosalty.hu": {
        "ing": ["[data-testid='ingredients'] li", ".recipe-ingredients__list li",
                ".ingredients__list li", "#hozzavalok li", ".ingredients li"],
        "step": ["[data-testid='instructions'] li", ".recipe-steps li",
                 ".recipe-instructions__step", "#elkeszitese li", "#elkeszitese p"],
    },
    "mindmegette.hu": {
        "ing": [".ingredients li", ".recipe-ingredients li", ".hozzavalok li"],
        "step": [".recipe-description p", ".recipe-steps li", ".elkeszites p"],
    },
    "femina.hu": {
        "ing": [".recipe-ingredients li", ".ingredients li"],
        "step": [".recipe-method p", ".recipe-steps li", ".article-content p"],
    },
    "streetkitchen.hu": {
        "ing": [".ingredients li", ".recipe__ingredients li", ".sk-recipe-ingredients li"],
        "step": [".recipe__steps li", ".steps li", ".recipe-method p"],
    },
    "aprosef.hu": {
        "ing": [".ingredients li", ".recipe-ingredients li"],
        "step": [".instructions li", ".recipe-instructions p", ".entry-content p"],
    },
    "cookpad.com": {
        "ing": ["#ingredients li", "[id^='ingredients'] li"],
        "step": ["#steps li", "[id^='steps'] li"],
    },
    "topreceptek.hu": {"ing": [".ingredients li", "#hozzavalok li"],
                       "step": [".description p", "#elkeszites p"]},
    "sobors.hu": {"ing": [".ingredients li"], "step": [".entry-content p"]},
    "gastrohobbi.hu": PLUGIN_SZELEKTOROK,
    "receptneked.hu": PLUGIN_SZELEKTOROK,
    "walajuli.hu": PLUGIN_SZELEKTOROK,
}


def _szelektorral(soup, szelektorok) -> list[str]:
    for sz in szelektorok:
        try:
            talalatok = soup.select(sz)
        except Exception:
            continue
        if (szovegek := lista_tisztit(t.get_text(" ", strip=True) for t in talalatok)):
            return szovegek
    return []


def parse_szelektorokkal(soup: BeautifulSoup, url: str) -> dict | None:
    host = urlparse(url).netloc.lower()
    keszlet = next((sel for dom, sel in OLDAL_SZELEKTOROK.items() if host.endswith(dom)), None)
    modszer = "oldal-szelektor" if keszlet else "plugin-szelektor"
    keszlet = keszlet or PLUGIN_SZELEKTOROK
    hozzavalok = _szelektorral(soup, keszlet["ing"]) or _szelektorral(soup, PLUGIN_SZELEKTOROK["ing"])
    lepesek = _szelektorral(soup, keszlet["step"]) or _szelektorral(soup, PLUGIN_SZELEKTOROK["step"])
    if not hozzavalok and not lepesek:
        return None
    return {"title": "", "ingredients": hozzavalok, "steps": lepesek, "image": "", "modszer": modszer}


# --- 3. Microdata ----------------------------------------------------------


def _itemprop(soup, nevek) -> list[str]:
    ki = []
    for nev in nevek:
        for tag in soup.find_all(attrs={"itemprop": nev}):
            ki.append(tag.get("content") or tag.get_text(" ", strip=True))
    return ki


def parse_microdata(soup: BeautifulSoup) -> dict | None:
    hozzavalok = _itemprop(soup, ["recipeIngredient", "ingredients", "ingredient"])
    lepesek = _itemprop(soup, ["recipeInstructions", "instructions", "step"])
    if len(lepesek) == 1:
        lepesek = _szoveg_lepesekre(lepesek[0])
    kepek = _itemprop(soup, ["image", "photo"])
    if not hozzavalok and not lepesek:
        return None
    return {"title": "", "ingredients": lista_tisztit(hozzavalok), "steps": lista_tisztit(lepesek),
            "image": kepek[0] if kepek else "", "modszer": "microdata"}


# --- 4. Heurisztika --------------------------------------------------------


def _fejlec_utani_elemek(fejlec, max_elem: int = 60) -> list[str]:
    """A fejléc után következő listák/bekezdések a következő fejlécig."""
    ki, csomopont = [], fejlec
    for _ in range(40):
        kov = csomopont.find_next_sibling()
        while kov is None and csomopont.parent is not None:
            csomopont = csomopont.parent
            kov = csomopont.find_next_sibling()
        if kov is None:
            break
        csomopont = kov
        nev = getattr(kov, "name", None)
        if nev in FEJLEC_TAGEK and ki:
            break
        if nev in ("ul", "ol"):
            ki.extend(li.get_text(" ", strip=True) for li in kov.find_all("li"))
        elif nev == "p":
            ki.append(kov.get_text(" ", strip=True))
        elif nev in ("div", "section", "table"):
            if (listak := kov.find_all(["ul", "ol"], limit=3)):
                for lst in listak:
                    ki.extend(li.get_text(" ", strip=True) for li in lst.find_all("li"))
            else:
                ki.extend(p.get_text(" ", strip=True) for p in kov.find_all("p", limit=15))
        if len(ki) >= max_elem:
            break
    return ki


def parse_heurisztikus(soup: BeautifulSoup) -> dict | None:
    hozzavalok: list[str] = []
    lepesek: list[str] = []
    for tag in soup.find_all(list(FEJLEC_TAGEK) + ["strong", "b", "dt", "span", "div"], limit=1200):
        szoveg = tag.get_text(" ", strip=True)
        if not szoveg or len(szoveg) > 45:
            continue
        if not hozzavalok and HOZZAVALO_FEJLEC_RE.search(szoveg):
            hozzavalok = lista_tisztit(_fejlec_utani_elemek(tag))
        elif not lepesek and ELKESZITES_FEJLEC_RE.search(szoveg):
            lepesek = lista_tisztit(_fejlec_utani_elemek(tag))
        if hozzavalok and lepesek:
            break
    if not hozzavalok and not lepesek:
        return None
    return {"title": "", "ingredients": hozzavalok, "steps": lepesek, "image": "",
            "modszer": "heurisztika"}


# --- kiegészítők -----------------------------------------------------------


def cim_kinyer(soup: BeautifulSoup) -> str:
    for szel in ("meta[property='og:title']", "meta[name='twitter:title']"):
        if (tag := soup.select_one(szel)) and tag.get("content"):
            return szoveg_tisztit(tag["content"])
    if soup.h1:
        return szoveg_tisztit(soup.h1.get_text(" ", strip=True))
    return szoveg_tisztit(soup.title.get_text()) if soup.title else ""


def kep_kinyer(soup: BeautifulSoup, url: str) -> str:
    for szel in ("meta[property='og:image']", "meta[name='twitter:image']", "meta[itemprop='image']"):
        if (tag := soup.select_one(szel)) and tag.get("content"):
            return urljoin(url, tag["content"])
    if (kep := soup.select_one("article img, .entry-content img, .recipe img, img")):
        forras = kep.get("src") or kep.get("data-src") or kep.get("data-lazy-src") or ""
        if forras and not forras.startswith("data:"):
            return urljoin(url, forras)
    return ""


def _pontszam(e: dict) -> int:
    return len(e.get("ingredients") or []) * 2 + len(e.get("steps") or []) * 3


def kinyer(html: str, url: str) -> dict:
    """Egy letöltött oldalból kinyeri a receptet a legjobb elérhető módszerrel."""
    try:
        soup = BeautifulSoup(html, "lxml")
    except Exception:
        soup = BeautifulSoup(html, "html.parser")

    legjobb = {"title": "", "ingredients": [], "steps": [], "image": "", "modszer": "nincs"}
    for parser in (lambda: parse_jsonld(soup),
                   lambda: parse_szelektorokkal(soup, url),
                   lambda: parse_microdata(soup),
                   lambda: parse_heurisztikus(soup)):
        try:
            eredmeny = parser()
        except Exception:      # egy hibás parser ne vigye el a többit
            eredmeny = None
        if eredmeny and _pontszam(eredmeny) > _pontszam(legjobb):
            legjobb = {**legjobb, **{k: v for k, v in eredmeny.items() if v}}
        if len(legjobb["ingredients"]) >= 2 and len(legjobb["steps"]) >= 1:
            break

    if not legjobb["title"]:
        legjobb["title"] = cim_kinyer(soup)
    if not legjobb["image"]:
        legjobb["image"] = kep_kinyer(soup, url)
    if legjobb["image"]:
        legjobb["image"] = urljoin(url, legjobb["image"])
    return legjobb
