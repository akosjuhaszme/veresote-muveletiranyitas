# Magas rendelkezésre állás – terv

**Cél:** ha a központi szerver (VPS) kiesik, a keresés irányítása ne álljon le. A
**natív Windows-alkalmazás** veszi át a központi szerepet – külön tartalék szerver nélkül.

Állapot: terv; 1. lépés kész (2026. 11. 26., #32).
Döntés: 2026. 11. 26. („a Windows-app legyen a tartalék, külön tartalék szerver nélkül”).

## 1. Kiinduló helyzet

| Elem | Állapot |
|---|---|
| Központi szerver | VPS (Docker: app + Caddy, opcionálisan MediaMTX), SQLite, napi mentés (`deploy/backup.sh`) |
| Kliensek | böngésző (asztali, tablet, telefon) |
| Belépés | saját fiókok, bcrypt-hash; munkamenet-cookie a `SECRET_KEY`-jel aláírva |
| Zello | csak a szerver kérdezi le (API-kulcs, `sar-api` fiók); a böngésző közvetlenül nem tud |
| Több bevetés | igen, egy szerveren |

**Korlát:** böngészőből a kliens nem tudja átvenni a Zello-lekérdezést (a Zello-hitelesítés és a
CORS miatt). Ezért a „kliens átveszi a központi szerepet” a **Windows-appal** valósul meg, amely a
szerver kódját is tartalmazza.

## 2. Célállapot

```
            normál működés                                 VPS-kiesés
  ┌──────────────┐  HTTPS   ┌─────────────┐      ┌──────────────┐  LAN/Tailscale  ┌────────────┐
  │ böngésző /   │────────▶│  VPS (fő)    │      │ böngésző /   │────────────────▶│ Windows-app│
  │ Windows-app  │◀────────│  Zello-poll  │      │ telefon      │                 │  (vezető)  │
  └──────────────┘          └─────┬───────┘      └──────────────┘                 │  Zello-poll│
         ▲  folyamatos másolás     │                                               └────────────┘
         └─────────────────────────┘
```

| Üzemmód | Windows-app (irányítói gép) |
|---|---|
| **Normál** | a felületet mutatja (ugyanaz, mint a webes), a VPS-hez kapcsolódik; a háttérben folyamatosan másolja a központi adatokat |
| **Átvétel** | ha a VPS nem érhető el, a *kijelölt* gép átveszi a Zello-lekérdezést, és a helyi hálózaton (vagy Tailscale-en) kiszolgálja a többi irányítót |
| **Visszaállás** | a VPS visszatérésekor az átvétel alatt keletkezett adatok visszamennek, a gép visszaáll normál módba |
| **Teljesen offline** | internet nélkül is megmarad a térkép (előre letöltött csempék), az utolsó állapot és a kézi rögzítés |

## 3. Alapelvek

1. **Egy vezető szabály.** Egyszerre csak egy példány kérdezi a Zellót és ír központi adatot
   (vezetői „bérlet” lejárati idővel). Ez zárja ki a kettős adatot és az ütközést.
2. **Ugyanaz a kód.** A Windows-app a meglévő FastAPI-szervert és webes felületet csomagolja
   (PyInstaller + WebView2) – nincs második, külön karbantartandó felület.
3. **Titkok csak ott, ahol kell.** Zello-hitelesítő adat csak az átvételre *kijelölt* gépeken, Windows
   DPAPI-val titkosítva, adminisztrátori jóváhagyással; a gép elvesztésekor távolról visszavonható
   (kulcscsere).
4. **Adatvédelem.** Helyi bevetési adat csak kijelölt irányítógépen, legfeljebb 12 órás
   szerveroldali engedéllyel tárolható; lejárt másolat soha nem jelenik meg. A kijelölés a felületen
   (Fiók → Offline-gépek) adható és vonható vissza. Az adatkezelési tájékoztató frissítve (1.2).
5. **Begyakorolt átállás.** Az átállást gyakorlaton, szándékos VPS-leállítással próbáljuk ki.

## 4. Lépések (mindegyik külön PR)

| # | Lépés | Tartalom | Állapot |
|---|---|---|---|
| 1 | **Offline-képes kliens** | a service worker (`/sw.js`) a felületet és a térképcsempéket mindenhol tárolja; a bevetési API-adat (keresők helyzete, nyomvonalak, szektorok, napló) csak adminisztrátor által kijelölt irányítógépen, a szerver engedélyével (`X-Offline-Allow`), legfeljebb 12 órára tárolható. Kiesésnél (hálózati hiba, 502/503/504, 8 s időtúllépés) az utolsó ismert állapot látszik narancs sávval; módosítás addig nem menthető. Visszatéréskor automatikus frissítés; kijelentkezéskor, a belépési oldalon és a kijelölés visszavonásakor a helyi másolat törlődik. | kész (#32, 2026.11.26) |
| 1b | **Írási sor** | kiesés alatt rögzített naplóbejegyzés és fix pont sorba áll, visszatéréskor felmegy (duplikátum nélkül). | kész (#57, 2026.12.15) |
| 2 | Folyamatos másolás + vezetőválasztás | változásnapló (feed) a szerveren; a kliens/app ebből tartja naprakészen a helyi másolatot; vezetői bérlet | terv |
| 3 | Windows-csomag | telepítő, automatikus frissítés, WebView2-felület, beágyazott szerver, DPAPI-titkok, eszköz-jóváhagyás | terv |
| 4 | Átvétel és visszaállás | átvétel a kijelölt gépen, LAN-/Tailscale-kiszolgálás, visszaszinkron, gyakorlati próba | terv |

## 5. Nyitott kérdések

- Mely konkrét gép(ek) legyenek kijelölve? A kijelölési mechanizmus már létezik (adminisztrátor jelöli ki a felületen); a későbbi lépések (Zello-átvétel) ezt az eszköz-jóváhagyást használják új kijelölés helyett.
- Hálózat a helyszínen: helyi wifi/hotspot, vagy egy privát VPN (pl. Tailscale) a gépek között?
- Térképcsempék előtöltése: mely területekre (alapból a működési terület, pl. 30 km-es kör)?
- A drón élőkép (MediaMTX) is kerüljön-e át a Windows-appba, vagy kiesés alatt elég a repült útvonal?

## 6. Tanulságok az 1. lépésből

- A 502/503/504 is kiesés (a proxy él, az app nem) – a kliensnek erre is át kell váltania.
- Navigációs kérést nem szabad RequestInit-tel újraépíteni a service workerben, különben a főoldal nem töltődne be.
- Az átlátszatlan (opaque) térképcsempék kvótát emésztenek – csak CORS-os választ tárolunk.
- A helyadat-tárolás alapból ki van kapcsolva, csak kijelölt gépen engedélyezett.
