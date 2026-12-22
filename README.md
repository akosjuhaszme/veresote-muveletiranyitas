# VeresÖTE Műveletirányítás

Kutatás-mentéshez készült műveletirányító felület Zello Work rádióval: élő helyzetek, nyomvonalak,
szektorok, lefedettség, rádiónapló és drónkép egy helyen. Egy önkéntes tűzoltó
egyesület számára készül, gyakorlatokon teszteljük; éles bevetésen még nem használtuk.
A helyadat GDPR-érzékeny; minden példány üzemeltetője adatkezelő.

**Licenc:** AGPL-3.0 – lásd [LICENSE](LICENSE) · [English summary](README.en.md)

Webes alkalmazás eltűnt személyek keresésének koordinálásához. A keresők a **Zello Work** appot
használják a telefonjukon; az alkalmazás a Zello Work szerver API-ból olvassa ki a pozíciójukat,
és egy közös térképen mutatja:

- az **élő helyzetet** (név, szín, akku, pontosság, utolsó jelentés kora; 5 percnél régebbi jelentés → szürke),
- a **bejárt nyomvonalakat** időcsúszkás visszajátszással,
- a **lefedettséget** (a nyomvonalak köré húzott, állítható szélességű puffer uniója),
- a **szektorokat** (rajzolás vagy GeoJSON/KML import), csapat-hozzárendeléssel és szektoronkénti lefedettségi százalékkal,
- a **riasztásokat** (nincs jelentés X perce, akku < 20%, kereső kilépett a szektorából),
- és zárás után **GPX / KML / GeoJSON exportot** (CalTopo-importra alkalmas).

A felület mobilon és tableten is használható.

---

## Tartalom

1. [Gyors kipróbálás mock módban](#1-gyors-kipróbálás-mock-módban)
2. [Zello API-kulcs megszerzése](#2-zello-api-kulcs-megszerzése)
3. [Telepítés éles szerverre (Docker + HTTPS)](#3-telepítés-éles-szerverre-docker--https)
4. [A .env beállításai](#4-a-env-beállításai)
5. [Koordinátorok kezelése](#5-koordinátorok-kezelése)
6. [Használat](#6-használat)
7. [Adatvédelem (GDPR)](#7-adatvédelem-gdpr) · [Keresők és robotok](#7a-keresők-és-robotok)
8. [Közreműködés és biztonsági hibák](#8-közreműködés-és-biztonsági-hibák) · [Külső szolgáltatások és védjegyek](#külső-szolgáltatások-és-védjegyek)
9. [Fejlesztés, tesztek](#9-fejlesztés-tesztek)
10. [Architektúra](#10-architektúra)

---

> **Csoportos teszt a laptopról, ingyen, nyilvános HTTPS-linkkel:** lásd [TESZT.md](TESZT.md).

## 1. Gyors kipróbálás mock módban

Zello-fiók nélkül egy szimulátor 8 keresőt mozgat Veresegyház környékén (sétatempó, GPS-zaj,
fésűs bejárás). A szimulátor néhány riasztást is előidéz: lemerülő akku, elnémuló kereső,
szektorból kilépő kereső, időnként rossz pontosságú pont.

```bash
docker compose -f docker-compose.mock.yml up --build
```

Ezután nyisd meg a <http://localhost:8000> címet, és lépj be: **admin** / **admin-jelszo**.

1. *Bevetés* fül → adj nevet, írd be a csapatokat (pl. `Alfa, Bravó, Charlie, Delta`), jelöld ki a keresőket → **Bevetés indítása**.
2. *Szektorok* fül → **Demó szektorok**: betölti a szimulált keresők szektorait, és csapatokhoz rendeli őket.
3. Várj pár percet. A mock-compose 5× gyorsított mozgással fut, így a nyomvonalak és a lefedettség hamar látszik.

Docker nélkül:

```bash
python3.12 -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt
MOCK_MODE=true SECRET_KEY=dev ADMIN_USERNAME=admin ADMIN_PASSWORD=admin-jelszo COOKIE_SECURE=false \
  uvicorn app.main:create_app --factory --reload
```

## 2. Zello API-kulcs megszerzése

1. Lépj be a Zello Work **admin konzolba**: `https://<hálózatod>.zellowork.com`.
2. **Dashboard → Account → Get API key**. Másold ki a kulcsot (`ZELLO_API_KEY`).
3. Az alkalmazásnak egy **admin jogú** Zello-felhasználó kell (`ZELLO_USERNAME`, `ZELLO_PASSWORD`).
   Ajánlott külön, csak erre használt admin felhasználót létrehozni (pl. `sar-api`). E-mail cím felhasználónévként nem működik.
4. A pozíciókat a hálózat „Location tracking” beállításának engedélyezésével lehet gyűjteni. A keresők telefonján a Zello Work appnak helyhozzáférés kell („Mindig”).

**Helyelőzmény (history):** a `location/getuser/{user}/history` végpont csak akkor működik, ha a
hálózaton engedélyezve van (Premium Maps / Plus csomag). Ha nincs, az alkalmazás nem omlik össze:
a nyomvonalat a saját, 30 másodpercenkénti lekérdezéseiből építi fel. Az előzményekből a
**bevetés zárásakor** automatikusan pótolja a hiányzó pontokat (ha elérhető), illetve a
*Bevetés* fülön az **Előzmények pótlása** gombbal kézzel is kérhető.

## 3. Telepítés éles szerverre (Docker + HTTPS)

Előfeltétel: egy Linux szerver (VPS) Dockerrel, és egy domain név (pl. `ic.example.org`),
amelynek DNS „A” rekordja a szerverre mutat. A 80-as és a 443-as port legyen nyitva.

```bash
git clone https://github.com/akosjuhaszme/veresote-muveletiranyitas.git && cd veresote-muveletiranyitas
cp .env.example .env
nano .env        # töltsd ki: ZELLO_*, DOMAIN, SECRET_KEY, ADMIN_USERNAME, ADMIN_PASSWORD
docker compose up -d --build
```

A **Caddy** reverse proxy automatikusan Let's Encrypt tanúsítványt kér a `DOMAIN`-hez, és
HTTPS-en szolgálja ki az alkalmazást. Az app konténer kívülről közvetlenül nem érhető el.
Az adatbázis a `zsar-data` Docker volume-ban van (`/data/zello_sar.db`).

Részletes, ellenőrzőlistás telepítési útmutató (domain, mentés, drón-port): [deploy/TELEPITES.md](deploy/TELEPITES.md).
A drón élőképhez szükséges mediamtx alapból nem indul: `docker compose --profile drone up -d`.

Frissítés: `git pull && GIT_COMMIT=$(git rev-parse --short HEAD) docker compose up -d --build`

**Verzió:** a futó verzió (kiadás-szám + commit, pl. `v2026.11.22 (bf0be41)`) látszik a belépési oldalon, a panel
alján, a 💬 Visszajelzés ablakban (és minden visszajelzéshez elmentődik), a diagnosztikai jelentésben és a
`/healthz` válaszában (belépés nélkül: `curl https://<domain>/healthz`). A commitot a `GIT_COMMIT` build-argumentum
adja; nélküle csak a kiadás-szám látszik. Új kiadásnál az `app/version.py` `APP_VERSION` értékét léptetni kell.
Naplók: `docker compose logs -f app`
Mentés: `bash deploy/backup.sh` (konzisztens, rotált, opcionálisan titkosított SQLite-mentés; a konténerben: `python -m app.cli backup`)

Ha már van saját reverse proxyd (vagy Cloudflare Tunnelt használsz), elég csak az `app`
szolgáltatást futtatni. Ilyenkor publikáld a 8000-es portot, és a proxy felől HTTPS-en érd el.

## 4. A .env beállításai

| Változó | Alapérték | Leírás |
|---|---|---|
| `ZELLO_NETWORK` | – | A hálózat neve: `https://{ZELLO_NETWORK}.zellowork.com` |
| `ZELLO_USERNAME`, `ZELLO_PASSWORD` | – | Admin jogú Zello-felhasználó |
| `ZELLO_API_KEY` | – | Admin konzol → Dashboard → Account → Get API key |
| `MOCK_MODE` | `false` | `true`: szimulált keresők, Zello-fiók nélkül |
| `MOCK_SEARCHERS` / `MOCK_SPEED_FACTOR` | `8` / `1` | Szimulált keresők száma és mozgásuk gyorsítása |
| `DOMAIN` | – | Domain a Caddy HTTPS-hez |
| `CADDY_BIND` | `0.0.0.0` | A Caddy által használt hostcím |
| `SECRET_KEY` | – | Session-cookie aláíró kulcs. **Kötelező élesben**, min. 32 karakter; gyenge vagy példaértékkel az app nem indul. Generálás: `python -c "import secrets; print(secrets.token_urlsafe(48))"` |
| `ADMIN_USERNAME`, `ADMIN_PASSWORD` | – | Első koordinátor (csak üres adatbázisnál jön létre). A jelszó min. 12 karakter, nem tartalmazhatja a felhasználónevet, és nem lehet ismert példajelszó (pl. `admin-jelszo`); különben éles módban (és nyilvános, `COOKIE_SECURE=true` teszten) az app érthető hibaüzenettel leáll |
| `SESSION_MAX_AGE_HOURS` | `12` | Ennyi idő után újra be kell lépni |
| `COOKIE_SECURE` | `true` | Csak HTTPS-en küldött cookie. Helyi HTTP-teszthez `false` |
| `POLL_INTERVAL_SECONDS` | `30` | Pozíció-lekérdezés gyakorisága aktív bevetés alatt |
| `ACCURACY_THRESHOLD_M` | `50` | Ennél pontatlanabb pont „gyenge pontosságú” |
| `ACCURACY_MODE` | `flag` | `flag`: elmenti, de jelöli (nyomvonalba és lefedettségbe nem számít); `drop`: el sem menti |
| `STALE_MINUTES` | `5` | Ennél régebbi jelentés → szürke jelölő |
| `ALERT_NO_REPORT_MINUTES` | `10` | „Nincs jelentés” riasztás küszöbe |
| `LOW_BATTERY_PERCENT` | `20` | Akku-riasztás küszöbe |
| `COVERAGE_BUFFER_M` | `3` | A bejárt út **két oldalán** ennyi méter számít átvizsgáltnak (a sáv teljes szélessége ennek kétszerese; a felületen állítható) |
| `COVERAGE_MAX_GAP_M` | `300` | Ennél nagyobb ugrás két pont között nem számít bejárt útnak |
| `RETENTION_DAYS` | `90` | Lezárt bevetések automatikus törlése ennyi nap után |
| `LOG_LEVEL` | `INFO` | Naplózási szint |

A hitelesítő adatok **soha nem kerülnek a frontendre, a naplóba vagy a repóba**. A `.env` szerepel
a `.gitignore`-ban, a naplózó pedig kitakarja a `sid`, `password`, `token` és `api_mac` értékeket.

### what3words beállítása

1. Regisztrálj a <https://developer.what3words.com> oldalon, és hozz létre egy API-kulcsot.
2. **Mentőszervezeteknek ingyenes lehet:** a what3words a segélyhívó/mentő szervezeteknek ingyen adja az integrációt, ezt a <https://what3words.com/industries/emergency-services> oldalon, az „integráció kérése” résznél lehet igényelni. Érdemes az egyesület nevében megkeresni őket, mielőtt fizetős csomagot vennétek.
   **Díjcsomag:** az ingyenes fejlesztői csomag csak az autosuggestet engedi, a koordináta ↔ cím átváltáshoz és a rácshoz fizetős vagy segélyszolgálati csomag kell.
3. `.env`: `W3W_API_KEY=...`. A címek alapból **magyar szavakkal** jelennek meg (`W3W_LANGUAGE=hu`); a keresőmezőbe bármely nyelvű cím beírható (pl. egy angol `///filled.count.soap` is). Ha a kulcs valamiért nem fogadná el a magyar nyelvet, a program automatikusan angolra vált, és ezt naplózza.
4. Kulcs nélkül a funkció egyszerűen nem jelenik meg. MOCK módban kulcs nélkül egy szimulátor ad **nem valódi**, magyar szavas címeket; ezt a felület jól láthatóan jelzi.

**AutoSuggest (félrehallott cím):** a térkép keresőmezőjébe gépelve (legalább „szó.szó.k”) a program
legfeljebb 5 javaslatot ad a térkép közepéhez közeli címekből. Ha rádión egy szót félrehallottak,
általában a helyes cím az első javaslat. A kiválasztott javaslatra a térkép odaugrik, aktív bevetésnél
pedig a felugró ablakból rögtön oda lehet irányítani a csapatot.

Az API-kulcs csak a szerveren van, fejlécben megy a what3words felé, a böngésző nem kapja meg.
Adatvédelem: a kereső pozíciója csak akkor megy a what3words-höz (külső, brit szolgáltató),
ha egy koordinátor kifejezetten rákattint. Automatikus lekérdezés nincs.

### Zello-fiók létrehozása az appból (admin)

Új keresőnek a Zello Work fiók a webkonzol nélkül is létrehozható: *Bevetés* fül → **+ új Zello-fiók** (új bevetés
űrlapján) vagy **+ Új Zello-fiók létrehozása** (futó bevetésnél, a résztvevők alatt). Megadható a felhasználónév
(kisbetű, szám, pont, kötőjel), a teljes név, opcionálisan e-mail, és a csatornák (alapból az irányítási csatorna).
A rendszer **ideiglenes jelszót** generál (csak egyszer látszik), és kérésre rögtön a bevetéshez is hozzáadja.
Feltétel: az app Zello-fiókjának (`ZELLO_USERNAME`) admin (webkonzol) joga legyen; minden új fiók egy helyet foglal a
csomag felhasználói keretéből (407-es hiba: elfogyott). Technikailag: `user/save` (`add=true`, MD5-jelszó a Zello
API előírása szerint) + `user/addto/{csatorna}`.

## 5. Koordinátorok kezelése

Minden koordinátornak saját felhasználóneve és jelszava van (bcrypt-hash az adatbázisban).

**A felületen (fejléc 👤 Fiók):**

- **Jelszócsere** – bárki a sajátját; a jelenlegi jelszó kell hozzá. Csere után a többi eszközön
  kilép. Új jelszó: legalább 12 karakter (legfeljebb kb. 72; az ékezetes betű 2-nek számít),
  nem tartalmazhatja a felhasználónevet, és nem lehet ismert példajelszó.
- **Felhasználók (csak admin)** – új irányító létrehozása, adminjog, letiltás, törlés.
  Új fióknál és **elfelejtett jelszónál** az admin *ideiglenes jelszót* ad (csak egyszer látszik,
  diktálható: `abcd-efgh-jkmn`). Ezzel belépve a program először jelszócserét kér, addig semmi más
  nem érhető el. Ideiglenes jelszó kiadásakor és letiltáskor a felhasználó minden eszközön azonnal
  kilép. Az utolsó aktív admin nem tiltható le, nem törölhető, és a saját adminjogát senki nem
  veheti el.
- E-mailes jelszó-visszaállítás nincs (nincs levélküldés a rendszerben). Ha egyik admin sem fér
  hozzá, a szerveren: `python -m app.cli passwd <név>`.

**Parancssorból** (a szerveren):

```bash
docker compose exec app python -m app.cli add-user kovacs.janos        # jelszót kér
docker compose exec app python -m app.cli add-user szabo.eva --admin
docker compose exec app python -m app.cli passwd kovacs.janos
docker compose exec app python -m app.cli delete-user kovacs.janos
docker compose exec app python -m app.cli list-users
docker compose exec app python -m app.cli set-admin szabo.eva --on      # --off: adminjog elvétele
```

**Admin és irányító.** Az irányító a bevetésen mindent csinálhat (indítás, lezárás, résztvevők,
csapatok, szektorok, pontok, kiküldés, import, export, napló). **Csak admin**: bevetés végleges
törlése, a visszajelzések listája/CSV-je/törlése, a használati statisztika és a diagnosztikai
jelentés letöltése (Visszajelzés ablak). Az utolsó admin nem vehető el és nem törölhető.

Javasolt szétválasztás:

- **Admin fiók** (pl. `admin`) csak karbantartásra, a jelszava a közös jelszókezelőben; legalább
  két ember férjen hozzá.
- **Saját irányítói fiók** mindenkinek a nevével – bevetéskor ezzel dolgozz, így a naplóban látszik,
  ki mit csinált.
- A **Zello** oldalon ugyanígy: az `admin` csak a webkonzolhoz (teljes neve „Admin”, e-mail-címe egy
  közös egyesületi cím, pl. `informatika@example.org`), a telefonon mindenki a **saját** Zello
  fiókjával van bent, a `sar-api` fiókot csak ez az alkalmazás használja. A technikai fiókok
  (`admin`, `echo`, az API-fiók) nem jelennek meg a résztvevő-választóban (`ZELLO_HIDDEN_USERS`).

Védelem: aláírt, `HttpOnly` + `SameSite=Strict` (+ `Secure`) session-cookie, CSRF-fejléc a
módosító kéréseken, IP-nkénti korlát a sikertelen belépésekre (5 próbálkozás / 5 perc).

## 6. Használat

- **Bevetés indítása:** név, csapatok, résztvevő Zello-felhasználók kiválasztása. Egyszerre egy aktív bevetés lehet.
  Indítás után a háttérfolyamat 30 másodpercenként lekéri a pozíciókat (`location/get`), és csak a résztvevőkét menti.
  Ugyanazt a jelentést (azonos `lastReport`) nem menti el kétszer.
- **Keresők fül:** csapatba sorolás, szín, akku, pontosság. A névre kattintva a térkép odaugrik.
- **Irányítás célpontra (rádiózás nélkül):** jobb klikk / hosszú érintés a térképen vagy egy fix pontra kattintva →
  **🎯 Irányítás ide** → célpont neve, megjegyzés, címzettek (egész csapat és/vagy egyes keresők, a jelenlegi
  távolsággal) → *Küldés*. Az app a Zello Channel API-n (`wss://zellowork.io/ws/{hálózat}`) a címzettnek
  **helyszín-üzenetet és szöveges üzenetet** küld (hívójel, irány és távolság, koordináta, w3w, Google Maps
  navigációs link) – a csatorna többi tagja ezt nem kapja meg. A térképen szaggatott vonal mutatja a kereső útját a
  célig, a Keresők fülön a hátralévő távolság látszik; **25 m-en belül „Megérkezett” értesítés** jön. Egy keresőnek
  egyszerre egy célja van (az új felülírja a régit); a feladat visszavonható.
  - **Beállítás:** *Bevetés* fül → *Irányítás (Zello csatorna)*: a hálózat csatornái közül válaszd ki, amelyiken
    kimenjen (vagy `.env`: `ZELLO_DISPATCH_CHANNEL`). Az app Zello fiókja és a keresők is legyenek tagjai a
    csatornának, és a csatornán legyenek engedélyezve a helyszín-üzenetek.
  - Ha a Zello-küldés nem sikerül (vagy nincs csatorna), az app megmutatja az üzenetet **másolható / SMS-ben
    küldhető** formában.
  - *Megjegyzés:* a Zello Channel API-t valós hálózaton még ki kell próbálni (első éles teszt); a helyszín-üzenet
    pontos megjelenését a Zello app határozza meg.
- **Pontok fül (fix pontok):** a bevetés helyszíni infrastruktúrája a térképen: **Műveletirányítás** (bevetésenként egy),
  Utolsó ismert pont (PLS/LKP), Nyom / talált tárgy, Elsősegélypont, Gyülekezőpont, Pihenő, **Melegedő**, WC,
  Víz / ellátás, Parkoló, Helikopter-leszálló, Drón felszállóhely, Egyéb. Típus kiválasztása → *Lerakás* → kattintás a
  térképre. A pontok húzással áthelyezhetők; rájuk kattintva név, megjegyzés (pl. „tea, takaró”), koordináta, w3w cím,
  törlés. A keresők tooltipje mutatja a **távolságot a Műveletirányítástól**. Az exportban: GPX útpont, KML „Pontok”
  mappa, GeoJSON jelölő (CalTopo-kompatibilis).
- **Szerepek és hívójelek:** minden résztvevőnek több szerep is adható: ★ Csapatvezető, ⚕ Orvos, ✚ Elsősegélynyújtó (Medic),
  🐕 Keresőkutya-vezető (K9), 🚁 Drón pilóta. A hívójel automatikusan *csapat + elsődleges szerep*:
  pl. **„Alfa Medic”**; több azonos szerepnél „Alfa Medic 1/2”; szerep nélkül „Alfa 1/2”. A drón lehet külön csapat:
  a „Drón” csapat pilótái „Drón 1”, „Drón 2” (nem „Drón Drón”). Az elsőbbség a fenti sorrend (pl. orvos+medic → „Doki”).
  A hívójel személyenként kézzel felülírható (üresre törölve visszaáll az automatikusra). A hívójel látszik a térképen
  (szerep-ikonokkal), a listákban, a riasztásokban és az exportban („Alfa Medic (Kereső 2)”).
- **Nyomvonal importálása (Keresők fül, GPX / FIT):** utólag (lezárt bevetésnél is) hozzáadható egy kereső teljes
  nyomvonala pl. a Garmin órájából (Garmin Connect → tevékenység → ⚙ → *Exportálás GPX-be* vagy *Eredeti exportálása* = FIT),
  Suunto/Strava/telefonos GPS-appból. Így a térerő nélküli szakaszok is bekerülnek a lefedettségbe, a szektor-százalékokba
  és az exportba. Választható meglévő résztvevő vagy **új, nem Zellós személy** (pl. kutyás kereső). Csak a bevetés
  kezdete és zárása közé eső pontok kerülnek be; a sűrű (1 mp-es) felvétel 5 mp-re ritkul; az ismételt import nem duplikál.
- **Szektorok fül:**
  - **Sokszög / Téglalap:** rajzolás a térképen. A terület (Turf.js) már rajzolás után látszik.
  - **Import:** GeoJSON (FeatureCollection/Feature/Polygon) vagy KML (Placemark/Polygon) fájl.
  - **Alakzat:** a szektor csúcspontjainak szerkesztése, majd **Mentés**.
  - Csapat hozzárendelése. A „kilépett a szektorából” riasztás a kereső **csapatának** szektoraira vonatkozik (20 m + GPS-pontosság tűréssel).
  - **Puffer (m):** a bejárt út két oldalán ennyi méter számít átvizsgáltnak (alapból 3 m; sűrű aljnövényzetben kevesebb, nyílt terepen több), újraszámolással.
- **Időcsúszka:** ▶ lejátszás (10×–300×), vagy a csúszkával egy adott időpontra ugrás. A nyomvonal, a jelölők és a lefedettség az adott pillanat szerint jelenik meg. Az **Élő** gomb visszavált élő nézetre.
- **Rétegek** (jobb felső sarok): OpenTopoMap / OpenStreetMap / **Légifotó** / **Légifotó + utcanevek** alaptérkép
  (Esri World Imagery – lakott területen sokat segít az épületek, udvarok, kerítések felismerésében; a választást a
  böngésző megjegyzi), továbbá a szerveren bekapcsolt légifotók (`BASEMAPS` a `.env`-ben):
  - `esri_clarity` – Esri Clarity: régebbi, de gyakran élesebb felvétel (világ);
  - `s2cloudless_2024` – Sentinel-2 műholdkép, 10 m, **egész Európa**, évente frissül (EOX, CC BY-NC-SA 4.0);
  - `lechner_2025`, `lechner_2023` – magyar állami ortofotó, 2,5 m (**csak áttekintéshez**: 16-os nagyítás fölött elmosódik, ott a felület az éles légifotóra váltást ajánlja), **CC BY 4.0** (a Lechner Tudásközpont
    tájékoztatása szerint szabadon beépíthető a forrás és a licenc feltüntetésével; a 2,5 m-nél jobb felbontás díjköteles);
  - határ menti kereséshez: `at_basemap` (Ausztria, 30 cm, CC BY 4.0), `cz_cuzk` (Csehország), `hr_dgu` (Horvátország)
    – ezeknél a felhasználási feltételeket használat előtt ellenőrizni kell.

  **Bővítés bármely országra:** az `EXTRA_BASEMAPS` JSON-listában megadható bármely `xyz` csempe- vagy `wms`
  szolgáltatás (EPSG:3857), név, URL és forrásmegjelölés megadásával – kódmódosítás nélkül. A katalógus:
  `app/services/basemaps.py`.
- **Riasztások:** 🔔 jelvény a fejlécben, új riasztásnál felugró üzenet és rezgés (mobilon).
- **Lezárás és export:** **Bevetés lezárása** → a gyűjtés leáll, és a history-ból pótlódnak a hiányzó pontok (ha elérhető).
  Export: **GPX** (nyomvonalak időbélyeggel, plusz a szektorhatárok zárt vonalként), **KML** és **GeoJSON**
  (nyomvonalak, szektorok a lefedettségi százalékkal, lefedettségi poligon, színekkel).
  CalTopo: *Import* → fájl kiválasztása. A GeoJSON a CalTopo/simplestyle mezőket (`title`, `stroke`, `fill`…) használja.

### Drón: élőkép és repült útvonal

**Élőkép (drón gomb a fejlécben)** – a drón képe egy áthelyezhető / nagyítható ablakban, mobilon is. A gomb piros
pöttye jelzi, ha van adás.

- A drón appja (**DJI Fly**) RTMP-n küldi a képet a szerver mellett futó **MediaMTX** médiaszervernek (ingyenes,
  nyílt forrású, benne van a compose fájlokban), a böngésző pedig az app szerverén keresztül, **bejelentkezéshez
  kötve** nézi (HLS, kb. 3–5 mp késés). Így a Cloudflare tunnelen és a Caddyn át is működik.
- **Bekapcsolás:** `.env` → `DRONE_LIVE_ENABLED=true`. Utána minden a felületen: drón ablak → **⚙ Beállítás**.
- **Pilótánként állandó csatorna:** minden pilóta saját útvonalat és kulcsot kap, így a DJI Fly-ban **egyszer**
  kell beállítani, és minden bevetésnél ugyanaz. A cím csak akkor változik, ha (a) új kulcsot kértek
  (pl. kiszivárgott), vagy (b) a szerver címe változik (laptop másik wifin) – ez utóbbit a ⚙ Beállításban
  egy helyen kell átírni (admin), és minden pilóta-link magától követi.
- **Pilóta-link (önbeállítás):** `https://<app>/pilot/<titkos-token>` – belépés nélkül nyílik a pilóta
  telefonján: mutatja a saját RTMP-címét (másolás gombbal), a DJI Fly lépéseit és hogy él-e az adás.
  Zellón küldd el neki. Aki ismeri a linket, képet küldhet a csatornára – kiszivárgásnál „Új kulcs”.
- **Pilóta:** DJI Fly → (⋯) beállítások → *Átvitel* / *Élő közvetítés platformok* → **RTMP** → a pilóta-oldalról
  kimásolt cím (`rtmp://<szerver>:1935/d-xxxxxxxx?user=drone&pass=<kulcs>`).
- Több drón egyszerre is közvetíthet; a képablakban lehet köztük váltani. A régi, egyetlen kulcsos mód
  (`DRONE_STREAM_KEY`, `.../drone?...`) továbbra is működik.
  A telefonnak (RC-N3) vagy az RC 2 távirányítónak internet / wifi kell (kb. 2–4 Mbit/s feltöltés).
  ⚠️ Hogy a **DJI Lito X1** a DJI Fly-ban kínál-e RTMP-közvetítést, azt nem tudtam ellenőrizni – a gyakorlaton
  nézzétek meg a fenti menüben. Ha nincs, a repült útvonal utólagos importja akkor is működik.
- **Hálózat:** VPS-en nyisd ki a **1935/TCP** portot. Laptopos tesztnél (Quick Tunnel) az RTMP **helyi hálózaton**
  megy: a pilóta telefonja ugyanazon a wifin / hotspoton legyen, a cím `rtmp://<laptop-IP>:1935/...`
  (Windows tűzfalon engedélyezd a 1935-ös portot).
- **Biztonság:** adás csak ismert csatornára és csak annak kulcsával; a HLS-port nincs kinyitva (csak az app éri el);
  a MediaMTX hitelesítési végpontja kívülről nem érhető el.
- ⚠️ **Az RTMP titkosítatlan.** A DJI Fly csak sima RTMP-t tud, ezért a csatornakulcs (a címben a `pass=…`) olvashatóan
  megy át a hálózaton. Aki a forgalmat látja (pl. nyílt wifin), az ellophatja, és hamis képet küldhet a csatornára.
  Ezért: a **1935/TCP portot csak drónos bevetés idejére nyisd ki**, utána zárd vissza; nyílt wifi helyett mobilnetet
  vagy saját hotspotot használjon a pilóta; ha gyanús, a csatornánál nyomj **„Új kulcs”**-ot (a régi azonnal érvénytelen).
  Ahol a drón appja tud RTMPS-t, ott a MediaMTX-ben tanúsítvánnyal az a jobb.
- **Kipróbálás drón nélkül** (ffmpeg vagy OBS Studio „Custom RTMP”):
  `ffmpeg -re -f lavfi -i testsrc2=size=1280x720:rate=25 -c:v libx264 -preset veryfast -tune zerolatency -g 50 -f flv "rtmp://localhost:1935/drone?user=drone&pass=<KULCS>"`

**Repült útvonal utólag (Keresők fül → Import → 🚁 Drón repülési napló):** a DJI repülési naplót az
airdata.com-on vagy a PhantomHelp Log Viewerrel **CSV / KML / GPX** formára alakítva importáld. A drón útvonala
külön résztvevőként jelenik meg, és a lefedettségben **szélesebb sávval** számít (`DRONE_COVERAGE_BUFFER_M`,
alap 30 m fél szélesség ≈ 60 m-es sáv, ami kb. 50 m-es repülési magasságnak felel meg).

### Több helyszín, párhuzamos bevetések

Egyszerre több aktív bevetés is futhat (pl. két eltűnt személy, két helyszín, külön irányítókkal).
Új bevetést a **+ Új bevetés indítása** gombbal indíthatsz akkor is, ha már fut egy. Ha több aktív
bevetés van, a fejlécben megjelenik a **bevetés-váltó**. A böngésző megjegyzi, melyiket követed, így
minden irányító a saját helyszínét látja. Ha egy másik irányító új bevetést indít, értesítés jelenik
meg.

- A szerver egyetlen Zello-lekérésből frissíti az összes aktív bevetést. Mindegyikbe csak a saját
  résztvevőinek pozíciója kerül.
- Ha egy kereső **két aktív bevetésnek is résztvevője**, mindkét bevetésnél figyelmeztetés jelenik
  meg (Riasztások), és bejegyzés kerül a naplóba. A pozíciói ilyenkor mindkét bevetésbe bekerülnek.
- Párhuzamos bevetéseknél érdemes bevetésenként **külön Zello-csatornát** választani az
  irányításhoz, mert egy közös csatorna üzenetei mindkét rádiónaplóba bekerülnek.

### Rádiónapló (Napló fül)

Egy közös idővonal a bevetésről: **ki, kinek / melyik csatornán, mikor, mennyi ideig beszélt** – visszahallgatható
hanggal és **gépi átirattal** –, és mellette az app eseményei (indítás, irányítás, megérkezés, pontok, import,
lezárás) és a koordinátorok **kézi bejegyzései** (pl. „Bejelentő hívott: piros kabát”). Szűrés személyre,
szabad szöveges keresés (az átiratokban is), **CSV-export** a bevetés utáni értékeléshez.

- **Forrás:** a Zello szerver API üzenet-előzménye (`history/getmetadata`, hang: `history/getmedia`, MP3).
  Aktív bevetés alatt kb. 2 percenként frissül, lezáráskor a teljes forgalom bekerül, és a *↻ Rádióforgalom
  frissítése* gombbal kézzel is kérhető. Ehhez a Zello hálózaton **Message Vault** kell (a First Responder
  programban ingyenesen benne van – lásd lent).
- **Adattakarékosság:** csak a bevetés ideje alatti forgalom, és csak az **irányítási csatorna** + a résztvevőkkel
  folytatott közvetlen üzenetek kerülnek be (ha nincs csatorna beállítva: a résztvevőket érintő csatornaforgalom).
- **Átirat:** elsősorban a **Zello saját átirata** (Plus/Enterprise; üzenetenként max. 1 perc; a „pontatlan lehet”
  jelzést is átvesszük). Ha nincs, bekapcsolható a **saját, szerveren futó** magyar beszédfelismerő
  (`TRANSCRIBE_ENGINE=whisper`, Docker: `--build-arg WITH_WHISPER=true`) – a hang nem hagyja el a szervert.
  ⚠️ Az átirat **segédlet**: a rádióhang zajos, a gépi átírás tévedhet – a hiteles forrás a hangfelvétel.
- **Hangtár:** `AUDIO_DIR` (Dockerben `/data/audio`). A hanganyag a bevetéssel együtt törlődik (kézi törlés és a
  90 napos automatikus törlés is). A hang csak bejelentkezett koordinátornak érhető el.

### Melyik Zello csomag kell?

A Zello **First Responder** programja nonprofit mentő-, tűzoltó- és önkéntes szervezeteknek **ingyen** adja a
fizetős Zello Work szolgáltatást, benne a **Message Vault** (üzenet-előzmény, hang), a **Premium Maps** (helyelőzmény)
és a vészjelzés funkciókkal. Jelentkezés: <https://zello.com/work/first-responders>. Ha nem jöttök be: Core
(~8 USD/fő/hó) vagy Plus (árajánlat; ebben van az átírás), a Message Vault csomagtól függően felár lehet; nonprofit
kedvezmény is van. A 14 napos próbahálózat minden Plus funkciót tartalmaz – a pilothoz ideális.

### Naplófájl és diagnosztikai jelentés

- **Tartós napló:** `LOG_DIR` (Dockerben `/data/logs/app.log`, 5 × 2 MB-ig forog). A jelszó, kulcs, sid, token
  kitakarva kerül bele. A **böngészőben keletkező JavaScript-hibák** is ide kerülnek (`KLIENS-HIBA`), a
  felhasználónévvel, a füllel és a böngésző típusával – így a tesztelőknél előjövő hibák utólag is visszakereshetők.
- **Jelentés:** `python -m app.cli report --days 7` – megosztható összefoglaló (bevetés-számok, hibák,
  visszajelzések, funkcióhasználat), titkok és pozíciók nélkül.

### Pilot: visszajelzés és használati napló

- **💬 gomb a fejlécben:** a koordinátor bevetés közben vagy után röviden leírhatja, mi nem működött, mi hiányzott
  (típus: hiba / hiányzó funkció / ötlet / egyéb). Automatikusan mentődik, melyik bevetéshez, melyik fülön és milyen
  eszközön (mobil/asztali) írta. A visszajelzések a bevetés törlése után is megmaradnak (az apphoz szólnak);
  **CSV-ben letölthetők** (Excelben megnyitható). Személyes adatot ne írjatok bele.
  **Képernyőkép** is csatolható (legfeljebb 3 kép, egyenként max. 5 MB; PNG/JPEG/WebP/GIF): 📎 gombbal vagy
  beillesztéssel (pl. Win+Shift+S kivágás, majd Ctrl+V bárhol a visszajelzés ablakban). A képeket csak admin látja; a CSV-ben
  linkként szerepelnek, és a visszajelzés törlésével együtt törlődnek.
- **Használati statisztika:** funkciónként és naponta számolja, mit hányszor használtatok (irányítás, import, w3w,
  export, visszajátszás, rétegek stb.) – **csak darabszám, se felhasználó, se bevetés nincs mellette**. A nem
  használt funkciók is látszanak (0-val), így kiderül, mi felesleges. Ugyanitt a 💬 ablakban nézhető meg.
- A pilot után ebből a kettőből dönthető el, mi kerüljön egy esetleges Windows-kliensbe.

## 7. Adatvédelem (GDPR)

- Helyadat **csak aktív bevetés alatt** és **csak a kiválasztott résztvevőkről** gyűlik. A bevetés kezdete előtti és zárása utáni pontok nem kerülnek mentésre.
- A lezárt bevetések a megőrzési idő (`RETENTION_DAYS`, alap 90 nap) után **automatikusan törlődnek**, minden pontjukkal, szektorukkal és csapatukkal együtt. A takarítás 6 óránként fut, és kézzel is indítható: `python -m app.cli purge`.
- Egy bevetés bármikor **kézzel törölhető** a *Korábbi bevetések* listában; ez az összes hozzá tartozó pontot is törli.
- A felület csak bejelentkezés után érhető el, az API-válaszok `Cache-Control: no-store` fejlécet kapnak.
- Javasolt a tagokat előre tájékoztatni, hogy bevetés alatt a Zello Work app pozícióadatait a koordinátorok látják,
  és hogy a rádióforgalom (hang + gépi átirat) a bevetés naplójába kerül.

## 7/a. Keresők és robotok

Az oldal nem kerülhet be keresőkbe, archívumokba és AI-adatbázisokba, és a címe nem szivároghat tovább linkeken.
Ezt több réteg biztosítja:

- **`/robots.txt`** (belépés nélkül is elérhető): `User-agent: *` + `Disallow: /`, és név szerint is kizárja az
  AI- és archiváló robotokat (GPTBot, ChatGPT-User, OAI-SearchBot, ClaudeBot, anthropic-ai, Google-Extended, CCBot,
  PerplexityBot, Bytespider, Applebot-Extended, ia_archiver, archive.org_bot, Amazonbot, meta-externalagent).
  Nincs sitemap.
- **`X-Robots-Tag: noindex, nofollow, noarchive, nosnippet, noimageindex`** minden válaszon. Az app maga állítja be
  (így Caddy nélkül, tunnel mögött is működik), a `Caddyfile` pedig a saját válaszaira is.
- **`<meta name="robots" content="noindex, nofollow, noarchive">`** minden HTML-oldalon.
- **`Referrer-Policy: no-referrer`**: kattintáskor és külső kéréseknél a cím nem megy ki. Kivétel az OSM és az
  OpenTopoMap csempe: ezek a szerverek megkövetelik a Referert (OSM Tile Usage Policy). Ezért csak náluk megy ki a
  `strict-origin` érték, vagyis csak a domain (`https://ic.example.org/`), útvonal és pilóta-token soha. Az Esri, a
  Lechner WMS és a Sentinel-2 csempe Referer nélkül is működik, a what3words-kérések pedig a szerveren keresztül mennek.
- **Belépés nélkül csak ezek érhetők el:** a belépőoldal (`/login`), a `/healthz`, a `/robots.txt`, a belépőoldal
  kellékei (`style.css`, `login.js`), a pilóta-oldal (`/pilot/<token>`, titkos tokennel), valamint a keresőknek szóló
  gyorstalpaló és a kötelezően nyilvános adatkezelési tájékoztató. Minden más (a felület, az `app.js`, az irányítói
  kézikönyv, minden `/api/…`) bejelentkezéshez kötött: oldalnál `/login`-ra irányít, egyébként 401.
- A `Caddyfile` az ismert crawlerek User-Agentjére 403-at ad. **Ez csak a jóhiszemű robotokat állítja meg**, mert a
  User-Agent tetszőlegesen hamisítható.

> **A valódi védelem a bejelentkezés.** A robots.txt és a fejlécek csak a szabálykövető robotokat tartják távol.
> A domain neve mindenképp nyilvános lesz: a Let's Encrypt tanúsítványok nyilvános Certificate Transparency
> naplókba kerülnek (pl. crt.sh), ezekből bárki kilistázhatja a használt domaint. Ezért kell erős jelszó minden
> fióknak, és ezért nem mutat a belépőoldal tagnevet vagy bevetési adatot.

## 7/b. Biztonság – összefoglaló

- **Hitelesítő adatok:** csak `.env`-ből; a `.env` nincs a repóban; a jelszó, az API-kulcs, a `sid` és a token nem kerül sem a naplóba (a httpx URL-naplózása tiltva, plusz kitakaró szűrő), sem a frontendre. Az API-kulcsot a kliens nem küldi el, csak a HMAC-ot.
- **Élesben kötelező** az erős `SECRET_KEY` (min. 32 karakter, nem példaérték) és az erős `ADMIN_PASSWORD` (min. 12 karakter, nem ismert példajelszó). Gyenge értékkel az app el sem indul. A koordinátorok jelszava is legalább 12 karakter. A `ZELLO_NETWORK` csak `[a-z0-9-]` lehet, így a hitelesítő adatok nem irányíthatók át más hosztra.
- **Webes felület:** bcrypt jelszó-hash; aláírt `HttpOnly`/`Secure`/`SameSite=Strict` cookie; CSRF-fejléc; belépési korlát IP-nként és felhasználónként; időzítés-kiegyenlített belépés; szigorú Content-Security-Policy (külső szkript csak a verziózott, SRI-hash-sel ellenőrzött CDN-fájlokból); `X-Frame-Options: DENY`; az OpenAPI/`/docs` le van tiltva.
- **Feltöltés:** max. 5 MB; a DOCTYPE/ENTITY-t tartalmazó KML-t elutasítja (XXE / „billion laughs” ellen); a nevek a felületen escapelve jelennek meg.
- **Üzemeltetés:** a konténer nem rootként fut; az app csak a Caddy mögött érhető el; a uvicorn csak a privát (Docker) hálózatból fogad proxy-fejlécet. A mock-compose csak `127.0.0.1`-en hallgat, és fix demó-jelszót (`admin` / `admin-jelszo`) használ, ezért **élesben ne használd**. Éles módban és nyilvános (`COOKIE_SECURE=true`) teszten ezzel a jelszóval az app nem is indul el.
- **Figyelem:** az aktív bevetés addig gyűjt adatot, amíg le nem zárják. A bevetés végén mindig zárd le!

## 8. Közreműködés és biztonsági hibák

Hibajelentéseket és fejlesztési javaslatokat szívesen fogadunk GitHub-issue-ként; a részleteket lásd:
[CONTRIBUTING.md](CONTRIBUTING.md). Biztonsági problémát kérjük, **ne nyilvános issue-ban** jelents: használd
a GitHub **Report a vulnerability** funkcióját (privát sebezhetőség-bejelentését), lásd [SECURITY.md](SECURITY.md).
Issue-ba soha ne írj jelszót, API-kulcsot, valós bevetési adatot, helyadatot vagy keresők nevét.

### Külső szolgáltatások és védjegyek

Az alkalmazás az alábbi külső szolgáltatásokra épül; ezek használatához a saját fiókod, kulcsod és az adott
szolgáltató feltételeinek elfogadása kell. A projekt egyikükkel sem áll hivatalos kapcsolatban, és nem élvezi
egyikük támogatását sem.

- **Zello Work** (Zello Inc.) – rádió, pozíciók, üzenet-előzmény; a „Zello” a Zello Inc. védjegye.
- **what3words** (what3words Ltd.) – háromszavas helymegadás, saját API-kulccsal; a „what3words” a what3words Ltd. védjegye.
- **Lechner Tudásközpont** – magyar állami ortofotó (WMS), CC BY 4.0, a forrás feltüntetésével.
- Alaptérképek és légifotók: OpenStreetMap közreműködői (ODbL), OpenTopoMap (CC BY-SA), Esri World Imagery
  és Clarity (Esri feltételei szerint), EOX Sentinel-2 cloudless (CC BY-NC-SA 4.0). A forrásmegjelölést a térkép
  sarkában a felület mindig kiírja.

## 9. Fejlesztés, tesztek

```bash
pip install -r requirements-dev.txt
pytest
```

A tesztek lefedik:

- a HMAC-számítást (ismert tesztvektorral),
- a Zello auth-folyamatot mockolt HTTP-vel (respx): gettoken → auth, új token sikertelen auth után, újra-bejelentkezés lejárt munkamenetnél, hibakódok, history lapozás és hiánya, logout, a titkok nem kerülnek a naplóba,
- a pontszűrést és a deduplikálást,
- a lefedettség-számítást (puffer-terület, unió, szektor-százalék, szakadások),
- a riasztásokat,
- az export formátumokat (GPX/KML/GeoJSON szerkezet),
- a teljes API-folyamatot mock klienssel (belépés, CSRF, bevetés, pollozás, szektorok, lefedettség, zárás, export, törlés) és a megőrzési törlést.

### Böngészőtesztek

A böngészőtesztekhez telepítsd a függőségeket: `pip install -r requirements-browser.txt`, majd a Chromiumot:
`python -m playwright install chromium`. Ezután futtasd a teszteket: `pytest -m browser`.
A böngészőtesztek ellenőrzik, hogy a service worker kezeli az oldalt és gyorsítótárazza a vázat, a nem kijelölt eszközön
nem marad bevetési adat, kijelölt eszközön offline is látszik az utolsó állapot narancssárga sávval, kijelentkezéskor
törlődik a helyi másolat és megmarad az írási tilalom, hálózati kieséskor megjelenik a sáv, visszatéréskor eltűnik.
A megszokott `pytest` futás alapértelmezetten kihagyja őket. Saját, szabad localhost-porton indított szervert használnak
ideiglenes SQLite-adatbázissal, ezért `.env` fájl nem kell hozzájuk.

## 10. Architektúra

```
Zello Work szerver ──HTTPS──> ZelloClient (HttpZelloClient | MockZelloClient)
                                   │
                        Poller (asyncio loop, POLL_INTERVAL_SECONDS)
                                   │  szűrés (résztvevő, időablak, pontosság), deduplikálás
                                   ▼
                        SQLite (SQLAlchemy 2)
                                   │
  FastAPI REST API ──(session-cookie)──> statikus oldal: Leaflet + Geoman + Turf.js (CDN, build nélkül)
  ├─ lefedettség: shapely, UTM-vetületben (méterben), szektoronkénti %
  ├─ riasztások, export (GPX/KML/GeoJSON), szektor-import (GeoJSON/KML)
  └─ megőrzési takarító (asyncio loop)
```

```
app/
  main.py            FastAPI app (create_app), lifespan: DB, Zello kliens, poller, takarító
  config.py          beállítások (.env)
  db.py, models.py   SQLAlchemy: app_user, mission, team, participant, location_point, sector
  auth.py, cli.py    koordinátori belépés, felhasználókezelő parancssor
  zello/
    base.py          ZelloClient protokoll + Zello JSON parserek
    http_client.py   valós kliens (gettoken / auth HMAC / sid / logout, hibakódok)
    mock.py          szimulátor (ugyanaz a JSON-formátum)
    errors.py        Zello hibakódok magyar üzenettel
  services/          ingest (szűrés, dedup), poller, coverage, alerts, export, retention, sector_import
  api/               REST végpontok
  static/            index.html, login.html, app.js, style.css
tests/               pytest
```

A Zello-kliens interfész mögött van (`app/zello/base.py: ZelloClient`), így a mock és a valós
kliens cserélhető. A `create_app(settings, zello_client=...)` paraméterrel bármilyen implementáció
beköthető.

**Zello API megjegyzések** (<https://zellowork.com/api.htm>):

- Auth: `GET /user/gettoken` → `token`, `sid`; `POST /user/auth?sid=…` form: `username`, `password` (plaintext, TLS-en),
  `api_mac` = kisbetűs hex HMAC-SHA256(api_key, `username:token`). Az API-kulcs nem kerül elküldésre.
- A dokumentáció nem nevez meg külön kódot a lejárt munkamenetre, ezért **301** („Unauthenticated”) és **305** („Missing auth token”) esetén a kliens egyszer automatikusan újra bejelentkezik.
- A history-t JSON formátumban kérjük (a mezői dokumentáltak); a parser a GeoJSON választ is kezeli.
