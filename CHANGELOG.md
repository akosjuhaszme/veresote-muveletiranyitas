# Változásnapló

Minden telepített kiadásnak van verziószáma (ÉÉÉÉ.HH.NN, azonos napon több kiadásnál .2, .3 …). A szám az
`app/version.py`-ban van, és a felületen a belépési oldalon, a panel alján, a visszajelzés ablakban és a `/healthz`
végponton látszik, a pontos commit-azonosítóval együtt. Minden kiadás git-címkét (`v2026.11.26`) és GitHub Release-t
kap. A visszajelzések eltárolják, melyik verzióban írták őket.

Új kiadáskor: léptesd az `APP_VERSION`-t, írd ide a változásokat (PR-ekkel), telepítés után címkézd a telepített
commitot, és hozz létre hozzá Release-t.
A kiadott issue-k kapják meg a `kiadva:<verzió>` címkét (ettől „Javítva” állapotúak az appban), a `visszajelzés`
címke pedig maradjon a visszajelzési issue-kon.

## 2026.12.15

**Új**
- „Mi változott?” ablak: belépés után egyszer megjelenik egy új verzió változásaival; a Fiók ablakból bármikor újra megnyitható. (#48)
- Kijelölt offline-gépen a kiesés alatt rögzített naplóbejegyzés és fix pont sorba áll, és a kapcsolat visszatérésekor automatikusan felmegy (duplikátum nélkül). (#57)

**Javítás**
- A jelszócsere súgója a valós szabályt írja (legalább 12, legfeljebb kb. 72 karakter). (#46)

**Fejlesztés**
- A böngészőteszt-függőség külön fájlban (`requirements-browser.txt`), így a fejlesztői telepítés a szerveren nem törik el. (#46)
- Böngészőteszt 502-es hibákra proxyn át; nyom-fotók és visszajelzés-képek nem vesznek el 502 esetén; pytest-playwright 0.10.0. (#49)
- A tesztek (szintaxis + pytest) minden PR-en automatikusan lefutnak (GitHub Actions); a véletlenül bekerült `leaflet-0.0.3` csomagfájl törölve. (#53)
- Naplóbejegyzés és fix pont idempotens rögzítése (`client_op_id`, `client_ts`), az offline írási sor előkészítése. (#55)

## 2026.12.01

**Új**
- „Saját visszajelzéseim” a Fiók ablakban: a beküldött visszajelzések állapota (Beérkezett / Folyamatban / Javítva a
  … verzióban / Lezárva), negyedóránként frissül a fejlesztői tárolóból. Adatkezelési tájékoztató 1.3.

**Adatvédelem**
- Felhasználó törlésekor a visszajelzései anonimizálódnak, így egy azonos nevű új fiók nem látja őket.

**Üzemeltetés**
- A Caddy portjai opcionálisan egy címre köthetők (`CADDY_BIND`), így egy újraindítás után nem ütközik a 443-as porton más szolgáltatással (pl. Tailscale).

**Fejlesztés**
- Böngészőtesztek (Playwright) az offline kliensre, `pytest -m browser`.

## 2026.11.26

**Új**
- Új visszajelzésből automatikusan GitHub-issue lesz a fejlesztők privát repójában (`visszajelzés` címkével), így
  nem kell kézzel átvinni. Csak a szöveg, kategória, felhasználónév, verzió kerül át; a bevetés neve és a képek nem.
  Bekapcsolás: `GITHUB_FEEDBACK_TOKEN` + `GITHUB_FEEDBACK_REPO`. Adatkezelési tájékoztató 1.2.
- Offline-képes kliens: szerver- vagy netkieséskor az utolsó ismert állapot látszik, narancssárga sáv jelzi a
  kapcsolat hiányát, a módosítások ilyenkor nem menthetők.
- Offline mód 502/503/504 válasznál és 8 másodperces időtúllépéskor is.

**Adatvédelem**
- A bevetési adat csak adminisztrátor által kijelölt irányítógépen tárolódik, legfeljebb 12 órán át;
  kijelentkezéskor vagy a kijelölés visszavonásakor törlődik.

**Javítás**
- Offline kliens: kijelentkezéskor előbb leállnak a háttérlekérdezések, és a helyi másolat nem töltődhet újra;
  a felület régi JS/CSS-verziói törlődnek a böngészőből; a CORS nélküli térképszolgáltatók csempéit a böngésző
  nem kéri le kétszer.
- Átnézés utáni javítások: az OpenStreetMap-csempék Referer-szabálya megmarad a service workerben; a 8 mp-es
  időkorlát csak mentett másolat mellett él; 502/503/504-nél is offline sáv; a visszajelzésben lévő @név / #szám nem
  értesít GitHub-felhasználót; visszavont gépnél nincs „Visszavonás” gomb.

**Biztonság**
- Új és cserélt jelszó legfeljebb 72 bájt lehet. A bcrypt csak az első 72 bájtot használja, így egy gyenge eleje és
  „erős” vége átment volna az ellenőrzésen. Az induláskori `ADMIN_PASSWORD`-ellenőrzés ezt nem nézi.
- Dokumentáció: a drónkép RTMP-je titkosítatlan, a 1935/TCP csak bevetés idejére legyen nyitva, gyanúnál „Új kulcs”.

## 2026.11.22

Az első tesztüzemi kiadás és a tesztelők visszajelzéseinek javításai.

**Új**
- Verziószám kiírása: belépési oldal, panel, visszajelzés ablak, `/healthz`.
- Zello-fiók létrehozása az appból, a webkonzol nélkül.
- Nyom / talált tárgy adatlap: ki találta, mikor, megjegyzés, fotók.
- Visszajelzéshez képernyőkép csatolása fájlból vagy vágólapról, minden böngészőben.
- Célpontra küldés: navigációs link bármely telefonhoz, w3w linkkel.

**Javítás**
- Frissítés után nem a régi, gyorsítótárazott JS/CSS fut.
- Keresők fül: a szerep- és csapatválasztó, illetve a pozíció nélküli keresők kártyája nem tűnik letiltottnak.
- Lechner ortofotó áttekintő rétegként, elmosódásnál váltás éles légifotóra.
- Légifotó: nincs „Map data not yet available” nagy nagyításnál.
- Lefedettség: a bejárt sáv alapból 3 m az út két oldalán.
- Térkép: érthető „Pontatlan GPS-pontok” réteg.
- Drón: látható gomb és magyarázat, ha az élőkép ki van kapcsolva.

**Adatvédelem és biztonság**
- Adatkezelési tájékoztató 1.1: visszajelzés-képernyőképek és Zello-fiók létrehozása.
- Robotok kizárása, erős titkok kötelezővé tétele, élesítési útmutató.
