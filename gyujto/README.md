# Receptgyűjtő

A gyűjtemény 127 receptjéből **98 csak egy link**: nincs benne hozzávaló és
elkészítés, tehát net nélkül nem használható. Ez a program végigmegy ezeken a
linkeken, letölti a recepteket, kinyeri belőlük a szöveget, és visszaírja őket az
`index.html`-be.

## Windowson a legegyszerűbb

A repó gyökerében van egy indítóscript, ami mindent elvégez (Python-környezet,
függőségek, begyűjtés, beolvasztás, ellenőrzés). PowerShellben, a repó mappájában:

```powershell
.\futtat.ps1
```

Ha a PowerShell nem engedi futtatni:

```powershell
powershell -ExecutionPolicy Bypass -File .\futtat.ps1
```

Windowson a parancs **`py`** vagy **`python`**, nem `python3` — az alábbi, kézi
lépéseknél erre figyelj (`py gyujto\receptgyujto.py gyujt`).

## Telepítés

```bash
pip install -r gyujto/requirements.txt
```

Ha egy oldal blokkolja a sima letöltést (a nosalty.hu és a gastrohobbi.hu hajlamos rá):

```bash
pip install playwright && playwright install chromium
```

## Használat

A repó gyökeréből, ebben a sorrendben:

```bash
python3 gyujto/receptgyujto.py allapot      # mi van most a fájlban
python3 gyujto/receptgyujto.py linkek       # a hiányzó receptek és linkjeik
python3 gyujto/receptgyujto.py gyujt --kepek --bongeszo
python3 gyujto/receptgyujto.py beolvaszt
python3 eszkozok/ellenoriz.py               # ellenőrzés a végén
```

A `gyujt` a leghosszabb lépés: alapból 2,5 mp-et vár a kérések között (hogy ne
terheljük az oldalakat), tehát ~98 recept nagyjából 5-10 perc. Bármikor
megszakítható `Ctrl+C`-vel, és újraindítva onnan folytatja: minden letöltött
oldal a `gyujto/adat/cache/`-be kerül, a kinyert receptek pedig receptenként
mentődnek a `gyujto/adat/begyujtott.json`-ba.

## Amit NEM ír át

A címeket és a kategóriákat kézzel rendeztük (lásd `eszkozok/javitasok.json`),
ezért a beolvasztás **nem nyúl hozzájuk** — csak a hozzávalókat, az elkészítést
és a fotót tölti ki. Ahol a forrásoldal címe más, mint a miénk, azt a
`gyujto/adat/jelentes.md` külön listázza, és eldöntheted egyenként. Ha mégis át
akarod venni a forrás címeit, `beolvaszt --cim-frissites`.

Szintén kimarad a „📋 Ötletek, gyűjtemények" kategória (ezek receptlistára mutató
cikkek, nem egy-egy recept) — ha mégis kell, `gyujt --gyujtocikkekkel`.

A már kész, teljes szövegű recepteket sem írja felül (`--felulir` kell hozzá).

## Hogyan nyeri ki a receptet

A `parserek.py` sorban próbálkozik, és a legteljesebb eredményt tartja meg:

1. **JSON-LD** (`schema.org/Recipe`) — a mai receptoldalak többsége ezt küldi
2. **Recept-plugin és oldal-specifikus szelektorok** (WP Recipe Maker, Tasty
   Recipes, nosalty, mindmegette, femina, streetkitchen, cookpad…)
3. **Microdata** (`itemprop="recipeIngredient"`)
4. **Heurisztika** — a „Hozzávalók" / „Elkészítés" felirat utáni lista

Kiszűri a szemetet (megosztás gombok, sütitájékoztató, „Hozzávalók:" fejléc),
levágja a lépések sorszámát és kidobja a duplikátumokat.

Ha egy oldal nem jön át rendesen, egyetlen URL-en lehet próbálgatni:

```bash
python3 gyujto/receptgyujto.py teszt "https://valamelyik-oldal.hu/recept" --frissit
```

Kiírja, melyik parser mit fogott meg — ez alapján a `parserek.py`
`OLDAL_SZELEKTOROK` táblájába felvehető egy pontosabb szelektor.

## Ha egy link halott

A gyűjtemény 7 linkje már eleve halott (`"status": "dead"`), és menet közben is
kiderülhet, hogy egy oldal megszűnt. Ilyenkor a program megnézi a
**web.archive.org** mentését, és ha van, onnan szedi ki a receptet (a
megjegyzésbe be is írja, hogy archívumból származik). Kikapcsolás:
`--nincs-archivum`.

## Ami nem jött össze: kézi pótlás

```bash
python3 gyujto/receptgyujto.py kezi-sablon
```

Legyártja a `gyujto/adat/kezi_receptek.json`-t azokkal, amiket nem sikerült
begyűjteni (a részleges eredményt előre beírja). Kitöltés után a `beolvaszt`
ezeket is beleteszi — a kézi adat mindig erősebb a letöltöttnél.

## Fotók offline

`gyujt --kepek` letölti a fotókat, `beolvaszt --kep-beagyaz` pedig beágyazza őket
az `index.html`-be (base64), így net nélkül is látszanak. Cserébe nő a fájlméret:
a `--max-kep-kb` (alap: 250) fölötti képeket kihagyja, illetve ha van Pillow,
előbb kicsinyíti őket. E nélkül a kép távoli link marad — a szöveg viszont
offline is megvan.

## Udvariasság

- alapból 2,5 mp szünet a kérések között, hosztonként számolva
- a `robots.txt`-t megnézi; alapból csak figyelmeztet (`--robots kihagy`: kihagyja
  az oldalt, `--robots ki`: meg se nézi)
- ami egyszer letöltődött, cache-ből jön, nem tölti le újra
