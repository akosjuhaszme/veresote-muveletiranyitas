# Telepítési ellenőrzőlista

Általános útmutató Linux VPS-re Dockerrel és Caddyvel. A példákban az `ic.example.org` és a
`203.0.113.10` dokumentációs értékek; telepítéskor használd a saját domainedet és szervercímedet.

## 1. DNS és tűzfal

- [ ] Hozz létre A rekordot: `ic.example.org` → a VPS nyilvános IPv4-címe. Példa: `ic` → `203.0.113.10`.
- [ ] (Opcionális) Korlátozd a tanúsítványkiadást CAA rekorddal, például:
  `example.org. CAA 0 issue "letsencrypt.org"`.
- [ ] A szerver tűzfalán és a felhőszolgáltató tűzfalán az internet felé csak a 80/tcp (HTTP) és a 443/tcp (HTTPS)
  legyen nyitva. Az SSH-t (22/tcp) lehetőleg csak egy privát VPN-en (pl. Tailscale, WireGuard) át érd el; ha mégis
  nyitva kell hagyni, csak kulcsos belépéssel. Az alkalmazás 8000-es portját ne tedd nyilvánossá.
- [ ] A drón RTMP-portja (1935/tcp) alapból maradjon zárva; csak a funkció bekapcsolásakor nyisd ki.

## 2. Külön telepítési könyvtár

Az éles példány saját könyvtárat és `.env` fájlt kapjon. A titkok ne kerüljenek a repóba, naplóba
vagy másolatba titkosítatlanul.

```bash
mkdir -p ~/veresote-muveletiranyitas && cd ~/veresote-muveletiranyitas
git clone <a repó címe> .
cp .env.example .env
chmod 600 .env
```

## 3. Környezeti változók

Szerkessz a szerveren:

```bash
nano .env
```

| Változó | Érték / teendő |
|---|---|
| `MOCK_MODE` | `false` |
| `ZELLO_NETWORK`, `ZELLO_USERNAME`, `ZELLO_PASSWORD`, `ZELLO_API_KEY` | A Zello Work hálózat és az alkalmazáshoz létrehozott fiók hozzáférési adatai |
| `DOMAIN` | A DNS-ben beállított domain, például `ic.example.org` |
| `CADDY_BIND` | (opcionális) a szerver privát IPv4-címe, ha a 443-at más szolgáltatás (pl. `tailscale serve`) is használja |
| `SECRET_KEY` | Egyedi, legalább 32 karakteres véletlen érték. Generálás: `python3 -c "import secrets; print(secrets.token_urlsafe(48))"` |
| `ADMIN_USERNAME`, `ADMIN_PASSWORD` | Az első koordinátor belépése; egyedi, erős jelszó, legalább 12 karakter |
| `COOKIE_SECURE` | `true` |
| `RETENTION_DAYS` | Az adatkezelési tájékoztatóval egyező megőrzési idő (alapérték: `90`) |
| `DRONE_LIVE_ENABLED` | `false`; csak drónos élőképhez állítsd `true`-ra |
| `BACKUP_AGE_RECIPIENT` | Opcionális `age` nyilvános kulcs szerveren kívüli mentés titkosításához |

Ne használd a példaértékeket élesben. Az alkalmazás gyenge titokkal vagy alapértelmezett demó-jelszóval
nem indul el. A `BACKUP_AGE_RECIPIENT` a `deploy/backup.sh` környezeti változója; add meg például a
cron bejegyzésében, vagy az ütemező környezetében.

## 4. Indítás és ellenőrzés

Először ellenőrizd a DNS-t, majd indítsd el az alkalmazást és a Caddyt:

```bash
docker compose up -d --build
docker compose ps
docker compose logs --tail=50 app caddy
```

A Caddy automatikusan HTTPS-tanúsítványt kér. Ellenőrzés egy külső gépről:

```bash
curl -s -D - -o /dev/null https://ic.example.org/login
curl -s https://ic.example.org/robots.txt | head -3
curl -s -o /dev/null -w "%{http_code}\n" https://ic.example.org/healthz
curl -s -o /dev/null -w "%{http_code}\n" https://ic.example.org/static/app.js
curl -s -o /dev/null -w "%{http_code}\n" https://ic.example.org/api/status
curl -s -o /dev/null -w "%{http_code}\n" -A GPTBot https://ic.example.org/login
```

A `/healthz` elérhető, a `/static/app.js` és az `/api/status` bejelentkezés nélkül 401-et ad,
az ismert robot pedig 403-at kap. A belépési oldalon ellenőrizd a biztonsági fejléceket, és jelentkezz
be a beállított koordinátori fiókkal.

## 5. Mentés és visszaállítás

A `deploy/backup.sh` konzisztens SQLite-mentést készít. A mentési könyvtárhoz korlátozott jogosultságot
használ; titkosított külső másolathoz telepítsd az `age` eszközt, készíts kulcspárt, és a nyilvános
kulcsot add meg `BACKUP_AGE_RECIPIENT` értékként. A titkos kulcsot tartsd offline, ne tárold a VPS-en.
Titkosított `.age` fájlt másolj rendszeresen szerveren kívüli tárhelyre; a külső másolatot soha ne
töltsd fel titkosítatlanul. Próbáld ki időnként a visszaállítást, és tartsd a mentések megőrzési idejét
összhangban az adatkezelési tájékoztatóval.

Naponta 03:15-kor futtatható cronból, például:

```cron
15 3 * * * cd /home/user/veresote-muveletiranyitas && BACKUP_AGE_RECIPIENT='age1...' bash deploy/backup.sh >> /home/user/zello-backup.log 2>&1
```

## 6. Drón élőkép (opcionális)

Csak akkor, ha szükséges: állítsd `DRONE_LIVE_ENABLED=true` értékre, nyisd meg a 1935/tcp portot a
szerver tűzfalán és a felhőszolgáltató tűzfalán, majd indítsd el a drón profilt:

```bash
docker compose --profile drone up -d
```

Bevetés után a portot **zárd vissza**: az RTMP titkosítatlan, a csatornakulcs olvashatóan megy át a hálózaton
(részletek: README, „Drón élőkép” → „Az RTMP titkosítatlan”). Gyanú esetén a felületen „Új kulcs”.

Bevetés után kapcsold ki a funkciót és zárd vissza a portot, ha nincs rá szükség.

## Frissítés és leállítás

```bash
git pull
docker compose up -d --build
```

```bash
docker compose down
```

A `docker compose down` az adat-volume-okat nem törli. Az éles adatok törlése előtt készíts és ellenőrizz
mentést.
