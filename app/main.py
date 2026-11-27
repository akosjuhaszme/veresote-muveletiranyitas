"""FastAPI alkalmazás belépési pontja."""

from __future__ import annotations

import asyncio
import hashlib
import logging
import re
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from functools import lru_cache
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, PlainTextResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool
from starlette.middleware.sessions import SessionMiddleware
from starlette.types import Scope

from app.api import auth as auth_api
from app.api import devices as devices_api
from app.api import drone as drone_api
from app.api import feedback as feedback_api
from app.api import radiolog as radiolog_api
from app.api import missions as missions_api
from app.api import system as system_api
from app.api import users as users_api
from app.api import w3w as w3w_api
from app.services.w3w import create_w3w_client
from app.services.transcribe import create_transcriber
from app.zello.dispatch import create_dispatcher
from app.auth import ensure_initial_admin, session_user
from app.api.devices import trusted_device
from app.config import Settings, get_settings
from app.db import init_engine, session_factory
from app.logging_setup import setup_logging
from app.services.poller import Poller
from app.services.retention import retention_loop
from app.services import github_issues
from app.zello.base import ZelloClient
from app.zello.factory import create_zello_client

log = logging.getLogger(__name__)
STATIC_DIR = Path(__file__).parent / "static"
MAX_REQUEST_BYTES = 30 * 1024 * 1024  # a legnagyobb feltöltés (nyomvonal, 25 MB) + tartalék
CSP = (
    "default-src 'self'; "
    "script-src 'self' https://unpkg.com https://cdn.jsdelivr.net; "
    # a Leaflet inline style attribútumokat használ
    "style-src 'self' 'unsafe-inline' https://unpkg.com; "
    "img-src 'self' data: blob: https://*.tile.openstreetmap.org https://*.tile.opentopomap.org https://unpkg.com "
    "https://server.arcgisonline.com{extra_img}; "
    "connect-src 'self' https://server.arcgisonline.com{extra_connect}; font-src 'self'; object-src 'none'; base-uri 'none'; "
    "media-src 'self' blob:; worker-src 'self' blob:; "
    "form-action 'self'; frame-ancestors 'none'"
)


# --- keresők / robotok kizárása ---------------------------------------------------------------
X_ROBOTS_TAG = "noindex, nofollow, noarchive, nosnippet, noimageindex"
# Név szerint is kizárt robotok (AI-tanítás, archívumok); a „*” blokk úgyis mindenkit kizár.
NAMED_BOTS = ("GPTBot", "ChatGPT-User", "OAI-SearchBot", "ClaudeBot", "anthropic-ai", "Google-Extended", "CCBot",
              "PerplexityBot", "Bytespider", "Applebot-Extended", "ia_archiver", "archive.org_bot", "Amazonbot",
              "meta-externalagent")
ROBOTS_TXT = ("# Zárt, csak bejelentkezéssel használható rendszer – nem indexelhető, nem archiválható.\n"
              "User-agent: *\nDisallow: /\n\n"
              + "".join(f"User-agent: {b}\n" for b in NAMED_BOTS) + "Disallow: /\n")
# Belépés nélkül is elérhető statikus fájlok: a belépő- és a pilóta-oldal kellékei, valamint a keresőknek
# (fiók nélkül) szóló gyorstalpaló és a kötelezően nyilvános adatkezelési tájékoztató. Minden más bejelentkezéshez kötött.
PUBLIC_STATIC = frozenset({
    "style.css", "login.js", "pilot.js",
    "help/help.css", "help/help.js", "help/kereso.html", "help/adatvedelem.html",
})


# Frissítés után a böngésző ne a régi, gyorsítótárazott JS/CSS-t futtassa (#25, #27): a HTML-oldalak
# a fájltartalom hash-ével hivatkoznak a JS/CSS-re (?v=…), és minden statikus válasz „no-cache” (ETag-gel
# újraellenőriz – változatlan fájlnál csak egy rövid 304-es válasz megy).
_ASSET_REF = re.compile(r'((?:src|href)="/static/[\w./-]+\.(?:js|css))"')


@lru_cache(maxsize=64)
def _asset_hash(rel: str, mtime_ns: int) -> str:
    return hashlib.sha256((STATIC_DIR / rel).read_bytes()).hexdigest()[:10]


def _versioned_html(name: str) -> str:
    """HTML-oldal a statikus JS/CSS hivatkozások tartalom-hash-ével (cache busting)."""
    html = (STATIC_DIR / name).read_text(encoding="utf-8")

    def add_hash(m: re.Match[str]) -> str:
        rel = m.group(1).split('"/static/', 1)[1]
        try:
            return f'{m.group(1)}?v={_asset_hash(rel, (STATIC_DIR / rel).stat().st_mtime_ns)}"'
        except OSError:
            return m.group(0)

    return _ASSET_REF.sub(add_hash, html)


def _page(name: str, *, cache: str = "no-cache") -> HTMLResponse:
    return HTMLResponse(_versioned_html(name), headers={"Cache-Control": cache})


class ProtectedStaticFiles(StaticFiles):
    """Statikus fájlok: a PUBLIC_STATIC-on kívül csak érvényes munkamenettel."""

    async def get_response(self, path: str, scope: Scope) -> Response:
        rel = path.replace("\\", "/").lstrip("/")
        if rel not in PUBLIC_STATIC and not await run_in_threadpool(_logged_in, Request(scope)):
            if rel.endswith(".html"):
                return RedirectResponse("/login", status_code=302)
            return Response("Bejelentkezés szükséges", status_code=401)
        return await super().get_response(path, scope)


def _logged_in(request: Request) -> bool:
    with session_factory()() as db:
        return session_user(request, db) is not None


def create_app(settings: Settings | None = None, zello_client: ZelloClient | None = None,
               *, start_background: bool = True) -> FastAPI:
    settings = settings or get_settings()
    setup_logging(settings.log_level, settings.log_dir)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        init_engine(settings.database_url)
        sessions = session_factory()
        with sessions() as db:
            ensure_initial_admin(db, settings.admin_username, settings.admin_password.get_secret_value())
        client = zello_client or create_zello_client(settings)
        poller = Poller(client, sessions, settings)
        app.state.poller_ref = poller
        app.state.zello = client
        app.state.w3w = create_w3w_client(settings)
        app.state.dispatcher = create_dispatcher(settings, client)
        app.state.transcriber = create_transcriber(settings.transcribe_engine, settings.whisper_model, "hu")
        poller.transcriber = app.state.transcriber
        app.state.settings = settings
        app.state.poller = poller
        tasks: list[asyncio.Task[None]] = []
        if start_background:
            poller.start()
            tasks.append(asyncio.create_task(retention_loop(sessions, settings.retention_days, audio_dir=settings.audio_dir)))
            if github_issues.enabled(settings):
                tasks.append(asyncio.create_task(github_issues.feedback_sync_loop(settings)))
        if not settings.secret_key.get_secret_value():
            log.warning("SECRET_KEY nincs beállítva – ideiglenes kulcs, újraindításkor mindenki kijelentkezik")
        try:
            yield
        finally:
            await poller.stop()
            for t in tasks:
                t.cancel()
            await client.close()
            if getattr(app.state, "drone_http", None) is not None:
                await app.state.drone_http.aclose()
            if app.state.w3w is not None:
                await app.state.w3w.close()

    app = FastAPI(title="VeresÖTE Műveletirányítás", lifespan=lifespan, docs_url=None, redoc_url=None,
                  openapi_url=None)
    app.add_middleware(
        SessionMiddleware,
        secret_key=settings.effective_secret_key(),
        session_cookie="zsar_session",
        max_age=settings.session_max_age_hours * 3600,
        same_site="strict",
        https_only=settings.cookie_secure,
    )


    from app.services.basemaps import csp_hosts

    hosts = csp_hosts(settings.resolved_basemaps())
    csp = CSP.replace("{extra_img}", (" " + " ".join(hosts)) if hosts else "")
    # Esri-csempeszolgáltatások: a tilemap API-t (hol van valódi légifotó) a böngésző közvetlenül kérdezi
    esri = [h for h in hosts if h.endswith(".arcgis.com") or h.endswith(".arcgisonline.com")]
    csp = csp.replace("{extra_connect}", (" " + " ".join(esri)) if esri else "")

    @app.middleware("http")
    async def security_headers(request: Request, call_next):  # type: ignore[no-untyped-def]
        # túl nagy kérés elutasítása (a feltöltéseknek is van saját korlátja; ez a felső határ)
        try:
            too_big = int(request.headers.get("content-length") or 0) > MAX_REQUEST_BYTES
        except ValueError:
            too_big = True
        resp: Response = (Response("A kérés túl nagy.", status_code=413) if too_big
                          else await call_next(request))
        if "X-Offline-Allow" in resp.headers:
            del resp.headers["X-Offline-Allow"]
        if (request.method == "GET" and request.url.path.startswith("/api/")
                and resp.status_code == 200 and request.cookies.get("zsar_device")):
            def offline_allowed() -> bool:
                with session_factory()() as db:
                    return session_user(request, db) is not None and trusted_device(request, db) is not None

            if await run_in_threadpool(offline_allowed):
                settings = request.app.state.settings
                resp.headers["X-Offline-Allow"] = str(
                    int(time.time()) + min(12, settings.session_max_age_hours) * 3600
                )
        # MINDEN válaszon (hiba, átirányítás, statikus fájl is): ne indexelje / archiválja semmilyen robot
        resp.headers["X-Robots-Tag"] = X_ROBOTS_TAG
        # A cím (és pl. a pilóta-token) ne szivárogjon linkeken / csempekéréseken át. Az OSM-csempék
        # kivételt kapnak az app.js-ben (referrerPolicy a rétegen), mert az OSM a Referert megköveteli.
        resp.headers["Referrer-Policy"] = "no-referrer"
        resp.headers.setdefault("X-Content-Type-Options", "nosniff")
        resp.headers.setdefault("X-Frame-Options", "DENY")
        resp.headers.setdefault("Content-Security-Policy", csp)
        resp.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
        if request.url.path.startswith("/api/"):
            resp.headers.setdefault("Cache-Control", "no-store")
        elif request.url.path.startswith("/static/"):
            resp.headers.setdefault("Cache-Control", "no-cache")
        return resp

    app.include_router(auth_api.router)
    app.include_router(system_api.router)
    app.include_router(users_api.router)
    app.include_router(devices_api.router)
    app.include_router(missions_api.router)
    app.include_router(w3w_api.router)
    app.include_router(feedback_api.router)
    app.include_router(radiolog_api.router)
    app.include_router(drone_api.router)
    app.include_router(drone_api.internal)
    app.include_router(drone_api.pilot)

    @app.get("/robots.txt", include_in_schema=False)
    def robots_txt() -> PlainTextResponse:
        return PlainTextResponse(ROBOTS_TXT, headers={"Cache-Control": "public, max-age=86400"})

    @app.get("/healthz", include_in_schema=False)
    def healthz() -> dict:
        from app.version import version_info

        return {"ok": True, **version_info()}

    @app.get("/", include_in_schema=False)
    def index(request: Request) -> Response:
        if not _logged_in(request):
            return RedirectResponse("/login")
        return _page("index.html")

    @app.get("/pilot/{token}", include_in_schema=False)
    def pilot_page(token: str) -> HTMLResponse:
        return _page("pilot.html", cache="no-store")  # (Referrer-Policy: no-referrer mindenhol – a token ne szivárogjon)

    @app.get("/sw.js", include_in_schema=False)
    def service_worker() -> Response:
        """Offline-képes kliens (magas rendelkezésre állás, 1. lépés). A gyökérről szolgáljuk ki, hogy az egész
        oldalra érvényes legyen. Saját CSP: a már megnézett térképcsempéket is el kell tudnia kérni (https)."""
        return Response((STATIC_DIR / "sw.js").read_bytes(), media_type="application/javascript",
                        headers={"Cache-Control": "no-cache",
                                 "Content-Security-Policy": "default-src 'none'; connect-src 'self' https:"})

    @app.get("/login", include_in_schema=False)
    def login_page() -> HTMLResponse:
        return _page("login.html")

    app.mount("/static", ProtectedStaticFiles(directory=STATIC_DIR), name="static")
    return app


# Indítás: uvicorn app.main:create_app --factory
