"""Visszajelzés állapota a GitHub-issue-ból: leképezés, adatminimalizálás, „Saját visszajelzéseim”."""

from __future__ import annotations

import asyncio

import httpx
import respx
from fastapi.testclient import TestClient

from app.db import session_factory
from app.main import create_app
from app.models import Feedback
from app.services import github_issues
from app.zello.mock import MockZelloClient
from tests.conftest import make_settings

H = {"X-Requested-With": "zello-sar"}
ON = dict(GITHUB_FEEDBACK_TOKEN="github_pat_teszt", GITHUB_FEEDBACK_REPO="pelda/repo")
LIST_URL = "https://api.github.com/repos/pelda/repo/issues"


def _issue(number: int, state: str = "open", labels: tuple[str, ...] = ("visszajelzés",),
           state_reason: str | None = None, pr: bool = False) -> dict:
    d = {"number": number, "state": state, "state_reason": state_reason,
         "labels": [{"name": n} for n in labels], "title": f"TITKOS CÍM {number}", "body": "TITKOS TÖRZS"}
    if pr:
        d["pull_request"] = {"url": "x"}
    return d


def _seed(app_settings_kw: dict) -> tuple[TestClient, dict[int, int]]:
    c = TestClient(create_app(make_settings(**app_settings_kw), MockZelloClient(), start_background=False))
    c.__enter__()
    ids = {}
    with session_factory()() as db:
        for n in (1, 2, 3, 4, 5, 9):
            f = Feedback(category="hiba", text=f"eredeti szöveg {n}", author="admin", app_version="2026.11.26",
                         issue_number=n)
            db.add(f)
            db.commit()
            ids[n] = f.id
    return c, ids


@respx.mock
def test_sync_maps_issue_states_and_versions() -> None:
    route = respx.get(LIST_URL).mock(return_value=httpx.Response(200, json=[
        _issue(1),                                                                    # nyitott
        _issue(2, labels=("visszajelzés", "folyamatban")),                            # dolgozunk rajta
        _issue(3, "closed", ("visszajelzés", "kiadva:2026.11.27"), "completed"),       # kint van
        _issue(4, "closed", ("visszajelzés",), "completed"),                          # kész, még nincs kiadva
        _issue(5, "closed", ("visszajelzés",), "not_planned"),                        # nem javítjuk
        _issue(9, pr=True),                                                           # PR: kihagyandó
        _issue(77),                                                                   # nincs ilyen a DB-ben
    ]))
    c, ids = _seed(ON)
    try:
        changed = asyncio.run(github_issues.sync_issue_states(make_settings(**ON)))
        assert route.called and changed >= 4
        req = route.calls.last.request
        assert req.headers["authorization"] == "Bearer github_pat_teszt"
        assert req.url.params["state"] == "all" and req.url.params["labels"] == "visszajelzés"
        with session_factory()() as db:
            got = {n: (db.get(Feedback, i).status, db.get(Feedback, i).fixed_version) for n, i in ids.items()}
            texts = {db.get(Feedback, i).text for i in ids.values()}
        assert got[1] == ("beerkezett", None)
        assert got[2] == ("folyamatban", None)
        assert got[3] == ("javitva", "2026.11.27")
        assert got[4] == ("folyamatban", None)
        assert got[5] == ("lezarva", None)
        assert got[9][0] in (None, "beerkezett")                     # a PR nem írja felül
        assert not any("TITKOS" in t for t in texts)                 # issue-szöveg nem kerül a DB-be
    finally:
        c.__exit__(None, None, None)


@respx.mock
def test_sync_disabled_without_token_makes_no_call() -> None:
    route = respx.get(LIST_URL).mock(return_value=httpx.Response(200, json=[]))
    c, _ = _seed({})
    try:
        assert asyncio.run(github_issues.sync_issue_states(make_settings())) == 0
        assert not route.called
    finally:
        c.__exit__(None, None, None)


@respx.mock
def test_sync_failure_keeps_previous_state() -> None:
    respx.get(LIST_URL).mock(return_value=httpx.Response(500, json={"message": "x"}))
    c, ids = _seed(ON)
    try:
        with session_factory()() as db:
            f = db.get(Feedback, ids[3])
            f.status, f.fixed_version = "javitva", "2026.11.26"
            db.commit()
        assert asyncio.run(github_issues.sync_issue_states(make_settings(**ON))) == 0
        with session_factory()() as db:
            assert db.get(Feedback, ids[3]).status == "javitva"
    finally:
        c.__exit__(None, None, None)


def test_mine_returns_only_own_feedback_with_status_labels() -> None:
    app = create_app(make_settings(), MockZelloClient(), start_background=False)
    with TestClient(app) as admin, TestClient(app) as anna:
        assert admin.post("/api/auth/login", json={"username": "admin", "password": "admin-jelszo"}).status_code == 200
        created = admin.post("/api/users", headers=H, json={"username": "anna.kiss"}).json()
        tmp = created["temp_password"]
        assert anna.post("/api/auth/login", json={"username": "anna.kiss", "password": tmp}).status_code == 200
        assert anna.post("/api/auth/password", headers=H, json={"current_password": tmp,
                                                                "new_password": "Erős-jelszó-2026"}).status_code == 200
        assert admin.post("/api/feedback", headers=H, json={"text": "admin jelzése"}).status_code == 201
        fid = anna.post("/api/feedback", headers=H, json={"text": "anna jelzése"}).json()["id"]
        with session_factory()() as db:
            f = db.get(Feedback, fid)
            f.status, f.fixed_version = "javitva", "2026.11.27"
            db.commit()

        mine = anna.get("/api/feedback/mine")
        assert mine.status_code == 200
        rows = mine.json()
        assert [r["text"] for r in rows] == ["anna jelzése"]
        assert rows[0]["status"] == "javitva" and rows[0]["status_label"] == "Javítva"
        assert rows[0]["fixed_version"] == "2026.11.27"
        assert "issue_number" not in rows[0] and "author" not in rows[0]
        # új, még nem szinkronizált visszajelzés: „Beérkezett”
        admin_rows = admin.get("/api/feedback/mine").json()
        assert admin_rows[0]["status"] == "beerkezett" and admin_rows[0]["status_label"] == "Beérkezett"
        assert admin.get("/api/feedback").json()[0].keys() >= {"status", "fixed_version"}


def test_mine_requires_login() -> None:
    with TestClient(create_app(make_settings(), MockZelloClient(), start_background=False)) as c:
        assert c.get("/api/feedback/mine").status_code == 401


def test_deleted_user_feedback_not_visible_to_new_user_with_same_name() -> None:
    """Törölt felhasználó nevével új fiók: az előd visszajelzései ne látsszanak neki (anonimizálás törléskor)."""
    app = create_app(make_settings(), MockZelloClient(), start_background=False)

    def new_user(admin: TestClient, who: TestClient) -> int:
        r = admin.post("/api/users", headers=H, json={"username": "kiss.anna"}).json()
        tmp = r["temp_password"]
        assert who.post("/api/auth/login", json={"username": "kiss.anna", "password": tmp}).status_code == 200
        assert who.post("/api/auth/password", headers=H, json={"current_password": tmp,
                                                               "new_password": "Erős-jelszó-2026"}).status_code == 200
        return r["user"]["id"]

    with TestClient(app) as admin, TestClient(app) as first, TestClient(app) as second:
        assert admin.post("/api/auth/login", json={"username": "admin", "password": "admin-jelszo"}).status_code == 200
        uid = new_user(admin, first)
        assert first.post("/api/feedback", headers=H, json={"text": "az első Anna jelzése"}).status_code == 201
        assert admin.delete(f"/api/users/{uid}", headers=H).status_code == 200
        new_user(admin, second)
        assert second.get("/api/feedback/mine").json() == []
        # az admin listájában megmarad, de már nem a felhasználónévhez kötve
        authors = [f["author"] for f in admin.get("/api/feedback").json()]
        assert "kiss.anna" not in authors and len(authors) == 1
