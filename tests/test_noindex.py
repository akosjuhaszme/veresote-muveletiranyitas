"""Keresők / robotok kizárása, nyilvános felület minimalizálása, gyenge titkok elutasítása."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.auth import check_password_strength, create_user
from app.db import session_factory
from app.main import NAMED_BOTS, STATIC_DIR, create_app
from app.zello.mock import MockZelloClient
from tests.conftest import STRONG_ADMIN_PASSWORD, STRONG_SECRET_KEY, make_settings

X_ROBOTS = "noindex, nofollow, noarchive, nosnippet, noimageindex"
H = {"X-Requested-With": "zello-sar"}
PROD = dict(MOCK_MODE=False, ZELLO_NETWORK="veresote", ZELLO_USERNAME="u", ZELLO_PASSWORD="p", ZELLO_API_KEY="k")


@pytest.fixture
def client():
    with TestClient(create_app(make_settings(), MockZelloClient(n_searchers=2), start_background=False)) as c:
        yield c


def _login(c: TestClient) -> None:
    assert c.post("/api/auth/login", json={"username": "admin", "password": "admin-jelszo"}).status_code == 200


def test_robots_txt_public_and_disallows_everything(client) -> None:
    r = client.get("/robots.txt")
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/plain")
    body = r.text
    assert "User-agent: *\nDisallow: /\n" in body
    for bot in ("GPTBot", "ChatGPT-User", "OAI-SearchBot", "ClaudeBot", "anthropic-ai", "Google-Extended", "CCBot",
                "PerplexityBot", "Bytespider", "Applebot-Extended", "ia_archiver", "archive.org_bot", "Amazonbot",
                "meta-externalagent"):
        assert bot in NAMED_BOTS and f"User-agent: {bot}\n" in body
    assert "Sitemap" not in body and "Allow:" not in body
    assert client.get("/sitemap.xml").status_code == 404


@pytest.mark.parametrize("path", ["/login", "/robots.txt", "/healthz", "/", "/api/status", "/static/app.js",
                                  "/static/style.css", "/nincs-ilyen", "/static/help/kezikonyv.html"])
def test_noindex_and_referrer_headers_unauthenticated(client, path) -> None:
    r = client.get(path, follow_redirects=False)
    assert r.headers["x-robots-tag"] == X_ROBOTS, path
    assert r.headers["referrer-policy"] == "no-referrer", path


def test_noindex_headers_authenticated_and_on_errors(client) -> None:
    _login(client)
    for path in ("/", "/api/status", "/api/auth/me", "/static/app.js", "/static/help/kezikonyv.html",
                 "/api/missions/999999"):
        r = client.get(path)
        assert r.headers["x-robots-tag"] == X_ROBOTS, path
        assert r.headers["referrer-policy"] == "no-referrer", path
    r = client.post("/api/feedback", headers=H | {"content-length": str(999 * 1024 * 1024)}, content=b"")
    assert r.status_code == 413 and r.headers["x-robots-tag"] == X_ROBOTS


def test_every_html_page_has_robots_meta() -> None:
    pages = sorted(STATIC_DIR.rglob("*.html"))
    assert len(pages) >= 6
    for p in pages:
        html = p.read_text(encoding="utf-8")
        assert '<meta name="robots" content="noindex, nofollow, noarchive">' in html, p.name


def test_protected_routes_without_login(client) -> None:
    # oldalak → átirányítás a belépésre
    for path in ("/", "/static/index.html", "/static/help/kezikonyv.html"):
        r = client.get(path, follow_redirects=False)
        assert r.status_code in (302, 307) and r.headers["location"] == "/login", path
    # minden más statikus fájl és API → 401
    for path in ("/static/app.js", "/static/nincs-ilyen.js", "/api/auth/me", "/api/status", "/api/missions",
                 "/api/missions/active", "/api/users", "/api/feedback", "/api/usage", "/api/admin/report",
                 "/api/drone/status", "/api/drone/streams", "/api/w3w/status", "/api/zello/users",
                 "/api/zello/channels", "/api/mock/sectors", "/api/missions/1/log"):
        assert client.get(path).status_code == 401, path
    for path in ("/api/missions", "/api/feedback", "/api/users", "/api/auth/password"):
        assert client.post(path, headers=H, json={}).status_code == 401, path


def test_public_whitelist_and_no_personal_data_on_login(client) -> None:
    for path in ("/login", "/healthz", "/robots.txt", "/static/style.css", "/static/login.js", "/static/pilot.js",
                 "/static/help/help.css", "/static/help/help.js", "/static/help/kereso.html",
                 "/static/help/adatvedelem.html"):
        assert client.get(path).status_code == 200, path
    # a pilóta-oldal váza nyilvános, de adat csak érvényes tokennel jön
    assert client.get("/pilot/" + "x" * 30).status_code == 200
    assert client.get("/api/pilot/" + "x" * 30).status_code == 404
    login = client.get("/login").text
    for leak in ("Teszt", "zello_username", "@"):
        assert leak not in login


def test_static_files_after_login_and_disabled_user_locked_out(client) -> None:
    with session_factory()() as db:
        create_user(db, "iranyito", "Hosszu-Ut-Irany-7")
    assert client.post("/api/auth/login", json={"username": "iranyito", "password": "Hosszu-Ut-Irany-7"}).status_code == 200
    assert client.get("/static/app.js").status_code == 200
    assert client.get("/static/help/kezikonyv.html").status_code == 200
    client.post("/api/auth/logout", headers=H)
    assert client.get("/static/app.js").status_code == 401


def test_osm_tiles_keep_origin_referrer() -> None:
    js = (STATIC_DIR / "app.js").read_text(encoding="utf-8")
    assert 'OSM_REFERRER = "strict-origin"' in js and js.count("referrerPolicy: OSM_REFERRER") == 2


def test_caddyfile_headers() -> None:
    caddy = (Path(__file__).parent.parent / "Caddyfile").read_text(encoding="utf-8")
    assert f'X-Robots-Tag "{X_ROBOTS}"' in caddy
    assert 'Referrer-Policy "no-referrer"' in caddy
    assert "respond @crawlers 403" in caddy


# --- gyenge / példa titkok ----------------------------------------------------------------

@pytest.mark.parametrize("pw", ["admin-jelszo", "ide-eros-jelszo-min-12-karakter", "rovid-11kar", "aaaaaaaaaaaaaaa",
                                "admin-hosszu-jelszo-99", "PASSWORD123"])
def test_production_refuses_weak_admin_password(pw) -> None:
    with pytest.raises(ValidationError, match="ADMIN_PASSWORD"):
        make_settings(**PROD, SECRET_KEY=STRONG_SECRET_KEY, ADMIN_PASSWORD=pw)


@pytest.mark.parametrize("key", ["csak-fejleszteshez", "dev", "test-secret", "x" * 40,
                                 "ide-hosszu-veletlen-szoveg-min-32-karakter", "rovid-de-veletlen-Q8v3"])
def test_production_refuses_weak_secret_key(key) -> None:
    with pytest.raises(ValidationError, match="SECRET_KEY"):
        make_settings(**PROD, SECRET_KEY=key, ADMIN_PASSWORD=STRONG_ADMIN_PASSWORD)


def test_production_message_is_hungarian_and_hides_secret() -> None:
    with pytest.raises(ValidationError) as exc:
        make_settings(**PROD, SECRET_KEY="csak-fejleszteshez", ADMIN_PASSWORD="admin-jelszo")
    msg = str(exc.value)
    assert "nem indul el" in msg and "SECRET_KEY" in msg and "ADMIN_PASSWORD" in msg
    assert "admin-jelszo" not in msg.split("input_value")[0]


def test_production_starts_with_strong_secrets_or_empty_admin_password() -> None:
    make_settings(**PROD, SECRET_KEY=STRONG_SECRET_KEY, ADMIN_PASSWORD=STRONG_ADMIN_PASSWORD)
    make_settings(**PROD, SECRET_KEY=STRONG_SECRET_KEY, ADMIN_PASSWORD="")  # már létező adatbázisnál nem kell


def test_public_mock_instance_also_refuses_demo_password() -> None:
    # nyilvános tunnelen (COOKIE_SECURE=true) futó mock teszt-példány: a demó-jelszó itt sem megy
    with pytest.raises(ValidationError, match="ADMIN_PASSWORD"):
        make_settings(MOCK_MODE=True, COOKIE_SECURE=True, ADMIN_PASSWORD="admin-jelszo")
    # helyi mock (127.0.0.1, HTTP) – a demó továbbra is működik
    assert make_settings(MOCK_MODE=True, COOKIE_SECURE=False, ADMIN_PASSWORD="admin-jelszo").mock_mode


def test_password_rules_for_coordinators(client) -> None:
    for weak in ("rovid-11kar", "admin-jelszo", "aaaaaaaaaaaaaaa"):
        with pytest.raises(ValueError):
            check_password_strength(weak)
    # bcrypt 72 bájtos csonkolása: gyenge 72 bájtos előtag + "erős" vég se csússzon át
    with pytest.raises(ValueError, match="72"):
        check_password_strength("a" * 72 + "Xy9-Qz")
    with pytest.raises(ValueError, match="72"):
        check_password_strength("Kék-Lepke-Erdő-" * 5)  # ékezet: 2 bájt/karakter
    check_password_strength("Kek-Lepke-Erdo-42-" * 4)  # 72 bájt: még jó
    # éles ADMIN_PASSWORD: a hosszú (>72 bájt) meglévő jelszó miatt az app ne álljon le induláskor
    assert make_settings(**PROD, ADMIN_PASSWORD="Kek-Lepke-Erdo-42-" * 5).admin_password
    with session_factory()() as db, pytest.raises(ValueError):
        create_user(db, "kovacs", "kovacs-jelszo-123")  # felhasználónév a jelszóban
    _login(client)
    r = client.post("/api/auth/password", headers=H, json={"current_password": "admin-jelszo",
                                                           "new_password": "rovid-11kar"})
    assert r.status_code == 400 and "12" in r.json()["detail"]
