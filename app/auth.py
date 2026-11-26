"""Koordinátori bejelentkezés: bcrypt jelszó-hash, aláírt session-cookie."""

from __future__ import annotations

import logging
import time
from collections import defaultdict, deque

import bcrypt
from fastapi import Depends, HTTPException, Request, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db import get_db
from app.models import AppUser

log = logging.getLogger(__name__)

CSRF_HEADER = "x-requested-with"
CSRF_VALUE = "zello-sar"


def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode()[:72], bcrypt.gensalt()).decode()


def verify_password(password: str, hashed: str) -> bool:
    try:
        return bcrypt.checkpw(password.encode()[:72], hashed.encode())
    except ValueError:
        return False


MIN_PASSWORD_LEN = 12
# A bcrypt csak az első 72 bájtot használja: a hosszabb jelszó vége nem védene (az erősség-ellenőrzés viszont az
# egészet nézné), ezért az ennél hosszabbat elutasítjuk.
MAX_PASSWORD_BYTES = 72
USERNAME_RE = __import__("re").compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{1,63}$")
# Ismert példa- / alapértelmezett jelszavak (README, docker-compose.mock.yml, .env*.example, gyakori szavak).
# Kisbetűsen, összehasonlításkor a jelszót is kisbetűsítjük.
KNOWN_WEAK_PASSWORDS = frozenset({
    "admin-jelszo", "admin-jelszó", "adminjelszo", "admin", "admin123", "administrator", "password", "password1",
    "password123", "jelszo", "jelszó", "jelszo123", "jelszavam", "changeme", "change-me", "letmein", "qwerty",
    "qwertz", "qwertzuiop", "123456", "12345678", "123456789", "1234567890", "123456789012", "demo", "demo-jelszo",
    "test", "teszt", "teszt-jelszo", "veresote", "veresote123", "zello", "zello-sar",
    "ide-eros-jelszo-min-12-karakter",
})


def check_password_strength(password: str, username: str = "", *, enforce_max: bool = True) -> None:
    """enforce_max=False csak az induláskori ADMIN_PASSWORD-ellenőrzéshez: egy már élesben lévő hosszú jelszó miatt
    ne álljon le az app (ez a jelszó csak az első admin létrehozásakor számít)."""
    if len(password) < MIN_PASSWORD_LEN:
        raise ValueError(f"A jelszó legalább {MIN_PASSWORD_LEN} karakter legyen")
    if enforce_max and len(password.encode()) > MAX_PASSWORD_BYTES:
        raise ValueError(f"A jelszó legfeljebb {MAX_PASSWORD_BYTES} bájt lehet (kb. {MAX_PASSWORD_BYTES} ékezet nélküli karakter)")
    if password.lower() in KNOWN_WEAK_PASSWORDS:
        raise ValueError("Ez egy ismert példa- vagy alapértelmezett jelszó, válassz másikat")
    if username and username.lower() in password.lower():
        raise ValueError("A jelszó nem tartalmazhatja a felhasználónevet")
    if len(set(password)) < 5:
        raise ValueError("Túl egyszerű jelszó")


def generate_temp_password() -> str:
    """Könnyen bediktálható, erős ideiglenes jelszó (pl. telefonon): 3×4 karakter, félreérthető
    betűk (0/O, 1/l/I) nélkül – kb. 59 bit."""
    import secrets

    alphabet = "abcdefghjkmnpqrstuvwxyz23456789"
    return "-".join("".join(secrets.choice(alphabet) for _ in range(4)) for _ in range(3))


def create_user(db: Session, username: str, password: str, *, is_admin: bool = False,
                must_change: bool = False, check_strength: bool = True) -> AppUser:
    if check_strength:
        check_password_strength(password, username.strip())
    user = AppUser(username=username.strip(), password_hash=hash_password(password), is_admin=is_admin,
                   must_change_password=must_change)
    db.add(user)
    db.commit()
    return user


def ensure_initial_admin(db: Session, username: str, password: str) -> None:
    if db.scalar(select(func.count()).select_from(AppUser)):
        return
    if not username or not password:
        log.warning("Nincs egyetlen koordinátor sem. Állítsd be az ADMIN_USERNAME/ADMIN_PASSWORD változókat, "
                    "vagy használd: python -m app.cli add-user <név>")
        return
    # az erősséget a Settings már induláskor ellenőrizte (éles / nyilvános módban kötelezően)
    create_user(db, username, password, is_admin=True, check_strength=False)
    log.info("Kezdeti admin koordinátor létrehozva: %s", username)


class LoginThrottle:
    """Egyszerű memóriabeli korlát: IP-nként max. N sikertelen próbálkozás ablakonként."""

    def __init__(self, max_failures: int = 5, window_s: int = 300) -> None:
        self.max_failures = max_failures
        self.window_s = window_s
        self._fails: dict[str, deque[float]] = defaultdict(deque)

    def _prune(self, key: str, now: float) -> deque[float]:
        q = self._fails[key]
        while q and now - q[0] > self.window_s:
            q.popleft()
        return q

    def blocked(self, key: str) -> bool:
        return len(self._prune(key, time.monotonic())) >= self.max_failures

    def fail(self, key: str) -> None:
        self._prune(key, time.monotonic()).append(time.monotonic())

    def reset(self, key: str) -> None:
        self._fails.pop(key, None)


throttle = LoginThrottle()
# felhasználónként is (elosztott/IP-váltó próbálkozások ellen)
user_throttle = LoginThrottle(max_failures=20, window_s=900)


def password_fingerprint(user: AppUser) -> str:
    """A jelszó-hash rövid lenyomata: jelszócsere után a régi munkamenetek érvénytelenné válnak."""
    import hashlib

    return hashlib.sha256(user.password_hash.encode()).hexdigest()[:16]


def session_user(request: Request, db: Session) -> AppUser | None:
    """A munkamenethez tartozó érvényes (nem letiltott, nem jelszócsere előtti munkamenetű) felhasználó."""
    uid = request.session.get("uid")
    user = db.get(AppUser, uid) if uid else None
    if user is not None and (user.disabled or request.session.get("pv") != password_fingerprint(user)):
        request.session.clear()
        user = None
    return user


def current_user(request: Request, db: Session = Depends(get_db)) -> AppUser:
    user = session_user(request, db)
    if user is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Bejelentkezés szükséges")
    if request.method not in ("GET", "HEAD", "OPTIONS") and request.headers.get(CSRF_HEADER) != CSRF_VALUE:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Hiányzó CSRF fejléc")
    if user.must_change_password and not request.url.path.startswith("/api/auth/"):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Előbb cseréld le az ideiglenes jelszavadat")
    return user


def require_admin(user: AppUser = Depends(current_user)) -> AppUser:
    """Csak adminisztrátornak: végleges törlés, visszajelzések/statisztika, diagnosztika."""
    if not user.is_admin:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Csak adminisztrátor végezheti")
    return user
