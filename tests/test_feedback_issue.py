"""Visszajelzés → GitHub-issue: csak bekapcsolva, adatminimalizálással, hibatűrően."""

from __future__ import annotations

import json

import httpx
import respx
from fastapi.testclient import TestClient

from app.db import session_factory
from app.main import create_app
from app.models import Feedback, Mission
from app.zello.mock import MockZelloClient
from tests.conftest import make_settings

H = {"X-Requested-With": "zello-sar"}
URL = "https://api.github.com/repos/pelda/repo/issues"
ON = dict(GITHUB_FEEDBACK_TOKEN="github_pat_teszt", GITHUB_FEEDBACK_REPO="pelda/repo")


def _client(**kw) -> TestClient:
    return TestClient(create_app(make_settings(**kw), MockZelloClient(), start_background=False))


def _login(c: TestClient) -> None:
    assert c.post("/api/auth/login", json={"username": "admin", "password": "admin-jelszo"}).status_code == 200


@respx.mock
def test_issue_created_without_mission_name_or_images() -> None:
    route = respx.post(URL).mock(return_value=httpx.Response(201, json={"number": 42}))
    with _client(**ON) as c:
        _login(c)
        with session_factory()() as db:
            m = Mission(name="Eltűnt Személy 1 keresése")
            db.add(m)
            db.commit()
            mid = m.id
        r = c.post("/api/feedback", headers=H, json={"category": "hiba", "text": "A térkép nem tölt be\nrészletek",
                                                     "mission_id": mid, "context": "térkép"})
        assert r.status_code == 201
        fid = r.json()["id"]
    assert route.called
    req = route.calls.last.request
    assert req.headers["authorization"] == "Bearer github_pat_teszt"
    sent = json.loads(req.content)
    assert sent["labels"] == ["visszajelzés"]
    assert sent["title"].startswith(f"[visszajelzés #{fid}] Hiba: A térkép nem tölt be")
    assert "Eltűnt Személy 1" not in json.dumps(sent, ensure_ascii=False)  # a bevetés neve nem megy ki
    assert "`admin`" in sent["body"]
    with session_factory()() as db:
        assert db.get(Feedback, fid).issue_number == 42


@respx.mock
def test_disabled_without_token_makes_no_call() -> None:
    route = respx.post(URL).mock(return_value=httpx.Response(201, json={"number": 1}))
    with _client() as c:
        _login(c)
        assert c.post("/api/feedback", headers=H, json={"text": "csak próba"}).status_code == 201
    assert not route.called


@respx.mock
def test_github_failure_does_not_break_feedback() -> None:
    respx.post(URL).mock(return_value=httpx.Response(401, json={"message": "Bad credentials"}))
    with _client(**ON) as c:
        _login(c)
        r = c.post("/api/feedback", headers=H, json={"text": "valami nem megy"})
        assert r.status_code == 201
        assert c.get("/api/feedback").status_code == 200
    with session_factory()() as db:
        assert db.get(Feedback, r.json()["id"]).issue_number is None


def test_repo_setting_is_validated() -> None:
    import pytest
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        make_settings(GITHUB_FEEDBACK_REPO="https://evil.example/x")


def test_mentions_and_issue_refs_are_neutralized() -> None:
    """A szövegben lévő @név és #szám ne értesítsen GitHub-felhasználót / ne linkeljen issue-t."""
    from app.services.github_issues import issue_payload

    f = Feedback(id=7, category="hiba", text="@kovacs nézd meg, ugyanaz mint #12", author="admin", app_version="x")
    p = issue_payload(f)
    for part in (p["title"], p["body"]):
        assert "@kovacs" not in part and "#12" not in part
    assert "kovacs" in p["body"] and "12" in p["body"]  # a tartalom megmarad, csak semlegesítve
