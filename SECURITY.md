# Biztonsági hibák jelentése

## Támogatott verziók

Biztonsági javítás mindig a `main` ág legfrissebb állapotára és a legutóbbi kiadásra készül. Régebbi
verziókhoz külön javítás nem jár; frissíts a legújabbra.

## Hogyan jelents

Biztonsági sebezhetőséget kérjük, **ne nyilvános GitHub-issue-ban** jelents. Használd a repó GitHub
oldalán a **Security → Report a vulnerability** funkciót a privát bejelentéshez. Írd le:

- az érintett verziót (a felület fejlécében, a belépőoldalon vagy a `/healthz` válaszában látszik),
- a hiba lehetséges hatását,
- a reprodukáláshoz szükséges lépéseket.

A bejelentést bizalmasan kezeljük. Önkéntes egyesületként dolgozunk: a beérkezést igyekszünk néhány
napon belül visszaigazolni, a javítás ütemezéséről pedig a bejelentésben tájékoztatunk. Kérjük, a hibát
addig ne tedd közzé, amíg a javítás el nem készül, vagy amíg nem egyeztettünk.

Ha a **Report a vulnerability** gomb valamiért nem érhető el, nyiss egy issue-t **részletek nélkül**
(csak annyit írj, hogy biztonsági ügyben keresnéd a karbantartókat), és felvesszük veled a kapcsolatot.

## Hatókör

- Ide tartozik: ennek a repónak a kódja, a mellékelt Docker-, Caddy- és MediaMTX-beállítások.
- Nem ide tartozik: egy adott üzemeltető saját példánya (azt az üzemeltetőnek jelezd), valamint a
  külső szolgáltatások (Zello Work, what3words, térképszolgáltatók) saját hibái.
- Csak saját, engedélyezett példányon tesztelj. Mások éles példányát ne támadd, és valós helyadathoz
  ne próbálj hozzáférni.

Ne tegyél közzé issue-ban jelszót, API-kulcsot, személyes vagy helyadatot, illetve olyan részletet,
amely mások példányát veszélyeztetheti.

---

## English (VeresÖTE Incident Command)

**Supported versions:** security fixes target the latest release and the `main` branch only.

**Reporting:** please report vulnerabilities privately using GitHub's **Security → Report a
vulnerability** feature. Include the affected version, the impact and steps to reproduce. We are a
volunteer association: we aim to acknowledge reports within a few days and will coordinate disclosure
with you. If private reporting is unavailable, open an issue **without any details** asking the
maintainers to contact you.

**Scope:** this repository's code and bundled configuration. Individual deployments should be reported
to their operators; third-party services (Zello Work, what3words, map providers) to their vendors. Test
only against your own instance, and never post secrets, personal data or location data in public issues.
