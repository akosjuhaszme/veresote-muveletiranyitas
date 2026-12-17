# VeresÖTE Műveletirányítás – csoportos teszt, gyors útmutató (0 Ft)

A rendszer a **saját laptopodon** fut, a **Cloudflare ingyenes „Quick Tunnel”** pedig ad hozzá egy nyilvános
`https://….trycloudflare.com` címet. Ezt a linket kapják meg a tesztelők – telefonon is működik.
Nem kell regisztráció, bankkártya, routerbeállítás.

> ⚠️ A link **nyilvános** (bárki megnyithatja, aki megkapja), ezért: erős jelszavak, és a teszt után állítsd le.
> A laptop legyen bekapcsolva, töltőn, **alvó mód kikapcsolva**, végig netkapcsolattal.

## 1. Előkészület (egyszer, ~15 perc)

1. Telepítsd a **Docker Desktopot** (Windows/Mac) és a **Gitet**.
2. Töltsd le a kódot:
   ```
   git clone https://github.com/akosjuhaszme/veresote-muveletiranyitas.git
   cd veresote-muveletiranyitas
   ```
3. Másold a beállításokat és töltsd ki:
   - Windows: `copy .env.test.example .env.test` · Mac/Linux: `cp .env.test.example .env.test`
   - Nyisd meg a `.env.test`-et, és adj meg **ADMIN_PASSWORD**-öt (min. 12 karakter) és **SECRET_KEY**-t.
   - **A)** Zello nélkül: hagyd `MOCK_MODE=true` – 8 szimulált kereső mozog Veresegyház körül.
   - **B)** Valódi telefonokkal: hozz létre ma egy **ingyenes 14 napos Zello Work próbahálózatot**
     (zello.com/work → Free trial, minden Plus funkcióval), tedd fel a tesztelők telefonjára a Zello Work appot,
     és töltsd ki a `.env.test` B) részét.

## 2. Indítás

```
docker compose -f docker-compose.test.yml up --build -d
docker compose -f docker-compose.test.yml logs tunnel
```
A pontos verzióhoz (commit) buildeléskor add meg: Linux/Mac `GIT_COMMIT=$(git rev-parse --short HEAD) docker compose ...`,
Windows PowerShell `$env:GIT_COMMIT = git rev-parse --short HEAD; docker compose ...`. Ellenőrzés: <http://localhost:8000/healthz>.
A naplóban keresd a `https://….trycloudflare.com` címet (Windows-on: `... logs tunnel | findstr trycloudflare`).
Ez a **nyilvános link**. Helyben a laptopon: <http://localhost:8000>.

## 2/b. Drón élőkép (opcionális)

1. A `.env.test`-ben legyen `DRONE_LIVE_ENABLED=true`, majd `... up -d --build`.
2. Az appban: fejléc **drón** gomb → **⚙ Beállítás**:
   - **Szerver címe:** `rtmp://<laptop-IP>:1935` (Windows: `ipconfig` → IPv4-cím azon a wifin/hotspoton). Ha a
     laptop másik hálózatra kerül, csak ezt kell átírni – a pilóták linkje magától követi.
   - **Új csatorna** a pilótának (név + Zello-fiók). A **pilóta-link** a vágólapra kerül: küldd el neki Zellón.
     (A Keresők fülön a *Drón pilóta* szerepű résztvevőnél is ott a „🚁 Élőkép beállítása” gomb.)
3. A pilóta a telefonján megnyitja a pilóta-linket (belépés nélkül), kimásolja a **saját, állandó** RTMP-címét,
   és a DJI Fly-ban: (⋯) → *Átvitel / Élő közvetítés* → **RTMP** → beilleszti → Indítás.
4. A pilóta telefonja / RC 2 távirányítója **ugyanazon a wifin vagy a laptop hotspotján** legyen.
   Windows tűzfal: engedélyezd a bejövő 1935/TCP-t (Docker Desktop első indításkor rákérdez).
5. Az appban a fejléc **drón** gombján piros pötty jelzi az élő adást; több drónnál a képablakban lehet váltani.
5. Ha a DJI Fly-ban nincs RTMP-opció: repülés után a **repülési naplót** importáljátok (README → Drón).

## 2/c. Zello kapcsolat ellenőrzése (valós hálózatnál)

```
docker compose -f docker-compose.test.yml exec app python -m app.cli zello-check
```
Kiírja: sikeres-e a bejelentkezés, hány felhasználó és milyen csatornák vannak, látszik-e a pozíció,
elérhető-e a helyelőzmény és az üzenet-előzmény (Message Vault). Jelszót / kulcsot nem ír ki –
az eredményt nyugodtan megoszthatod, ha segítség kell.

## 3. Tesztelői fiókok

Minden tesztelőnek külön fiók (így látszik a visszajelzéseknél, ki írta):
```
docker compose -f docker-compose.test.yml exec app python -m app.cli add-user kovacs.janos --generate
```
A parancs kiírja a generált jelszót – küldd el a tesztelőnek a linkkel együtt (ne ugyanazon a csatornán, ha lehet).

## 4. Mit próbáljatok ki? (javasolt forgatókönyv, ~45 perc)

1. **Bevetés indítása** csapatokkal (pl. Alfa, Bravó, Drón), résztvevők kiválasztása.
2. **Szerepek, hívójelek** (Keresők fül): csapatvezető, medic, keresőkutya-vezető, drón pilóta.
3. **Pontok** fül: Műveletirányítás, elsősegélypont, melegedő, PLS.
4. **Szektorok**: rajzolás vagy *Demó szektorok* (mock módban), csapathoz rendelés, lefedettség %.
5. **Irányítás**: jobb klikk / hosszú érintés a térképen → *🎯 Irányítás ide* → csapat → küldés;
   figyeljétek a célvonalat és a *Megérkezett* értesítést.
6. **Visszajátszás** az időcsúszkával; **Napló** fül; **export** (GPX/KML/GeoJSON) CalTopóba.
7. Bevetés **lezárása**.
8. Mindenki írjon **💬 visszajelzést** (fejléc) – ami zavart, ami hiányzott. A végén:
   💬 → *Eddigi visszajelzések* → **CSV letöltés**; ugyanitt a **használati statisztika**.

## 4/b. Diagnosztikai jelentés (teszt után)

```
docker compose -f docker-compose.test.yml exec app python -m app.cli report --days 7
```
Egy megosztható összefoglalót ír ki: bevetések számai, a naplóból a szerver-figyelmeztetések/hibák és a
**böngészőben keletkezett hibák**, a tesztelők visszajelzései, és hogy melyik funkciót hányszor használtátok.
Jelszó, kulcs, pozíció és a bevetések neve nincs benne. A teljes napló: `/data/logs/app.log` a konténerben
(5 × 2 MB-ig forog), vagy `docker compose -f docker-compose.test.yml logs app`.

## 5. Leállítás

```
docker compose -f docker-compose.test.yml down        # leállít, az adatok megmaradnak
docker compose -f docker-compose.test.yml down -v     # leállít és MINDEN tesztadatot töröl
```

## Docker nélkül (Windows, Python)

1. Telepítsd a **Python 3.12**-t és töltsd le a `cloudflared-windows-amd64.exe`-t
   (github.com/cloudflare/cloudflared → Releases), nevezd át `cloudflared.exe`-re.
2. A projekt mappájában:
   ```
   python -m venv .venv
   .venv\Scripts\activate
   pip install -r requirements.txt
   copy .env.test.example .env
   ```
   A `.env`-ben töltsd ki a jelszavakat, és **add hozzá**: `COOKIE_SECURE=true` és `TRUST_CF_CONNECTING_IP=true`.
3. Két külön ablakban:
   ```
   uvicorn app.main:create_app --factory --port 8000 --proxy-headers --forwarded-allow-ips 127.0.0.1
   cloudflared.exe tunnel --no-autoupdate --url http://127.0.0.1:8000
   ```
4. Fiók: `python -m app.cli add-user kovacs.janos --generate`

A böngészőtesztek 502-es hibát injektáló proxyn keresztül is ellenőrzik az újrapróbálást (`pytest -m browser`).

## Ha hosszabb pilot kell

A Quick Tunnel címe minden indításkor változik, és csak addig él, amíg a laptop fut. Több hetes pilothoz egy
**kis VPS** (pl. Hetzner, ~4–5 €/hó) a meglévő `docker-compose.yml`-lel (Caddy + automatikus HTTPS) a stabil megoldás.
