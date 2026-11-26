"""Zello Work API hibák és hibakódok (https://zellowork.com/api.htm)."""

from __future__ import annotations

ZELLO_ERROR_MESSAGES: dict[str, str] = {
    "301": "Nincs hitelesítve – hiányzó vagy lejárt munkamenet (sid).",
    "302": "A bejelentkezés sikerült, de a felhasználónak nincs admin joga a Zello Work hálózaton.",
    "303": "Hibás Zello felhasználónév vagy jelszó.",
    "305": "Hiányzó hitelesítési token – új gettoken szükséges.",
    "400": "Hibás kérés (valószínűleg elírt API-metódus).",
    "404": "Az erőforrás nem található (nem létező felhasználó vagy csatorna).",
    "405": "Az erőforrás már létezik.",
    "407": "A licenc/csomag korlátja elérve.",
    "501": "Zello adatbázis-hiba.",
    "504": "Hiba a Zello bejelentkező szerverrel való kommunikációban.",
    "519": "A Zello bejelentkező szerver hibát adott vissza.",
    "520": "A szerver nem tudta frissíteni a jelszót.",
    "605": "Hiányzó kötelező paraméter.",
    "614": "Az API nincs beállítva – a hálózat API-kulcsa hiányzik (admin konzol → Dashboard → Account → Get API key).",
}

# Ezeknél érdemes újra bejelentkezni (a dokumentáció nem nevez meg külön "lejárt sid" kódot).
REAUTH_CODES: frozenset[str] = frozenset({"301", "305"})


class ZelloError(Exception):
    """A Zello API nem-200 választ adott, vagy nem elérhető."""

    def __init__(self, code: str, status: str = "", method: str = "") -> None:
        self.code = str(code)
        self.status = status
        self.method = method
        msg = ZELLO_ERROR_MESSAGES.get(self.code, f"Ismeretlen Zello hiba (status={status!r})")
        super().__init__(f"Zello {method or 'API'} hiba [{self.code}]: {msg}")

    @property
    def needs_reauth(self) -> bool:
        return self.code in REAUTH_CODES


class ZelloAuthError(ZelloError):
    """Sikertelen bejelentkezés."""


class ZelloConnectionError(ZelloError):
    """Hálózati hiba / érvénytelen válasz."""

    def __init__(self, detail: str, method: str = "") -> None:
        self.detail = detail
        Exception.__init__(self, f"Zello {method or 'API'} kapcsolódási hiba: {detail}")
        self.code = "conn"
        self.status = ""
        self.method = method


class ZelloHistoryUnavailable(ZelloError):
    """A helyelőzmény (history) nincs engedélyezve a hálózaton."""
