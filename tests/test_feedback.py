"""Visszajelzések és használati napló."""

from __future__ import annotations

from fastapi.testclient import TestClient

from app.main import create_app
from app.zello.mock import MockZelloClient
from tests.conftest import make_settings

H = {"X-Requested-With": "zello-sar"}


def client() -> TestClient:
    return TestClient(create_app(make_settings(), MockZelloClient(n_searchers=1), start_background=False))


def test_feedback_crud_csv_and_survives_mission_delete() -> None:
    with client() as c:
        assert c.get("/api/feedback").status_code == 401
        c.post("/api/auth/login", json={"username": "admin", "password": "admin-jelszo"})
        m = c.post("/api/missions", headers=H, json={"name": "Pilot 1"}).json()
        r = c.post("/api/feedback", headers=H, json={"category": "hiba", "text": "=HYPERLINK(\"x\") a térkép lassú",
                                                      "mission_id": m["id"], "context": "mobil · pois fül"})
        assert r.status_code == 201 and r.json()["author"] == "admin" and r.json()["mission_name"] == "Pilot 1"
        assert c.post("/api/feedback", headers=H, json={"category": "rossz", "text": "abc"}).status_code == 422
        assert c.post("/api/feedback", headers=H, json={"text": "x"}).status_code == 422
        csv = c.get("/api/feedback.csv")
        assert csv.status_code == 200 and csv.text.startswith("﻿")
        assert "'=HYPERLINK" in csv.text  # CSV-injekció semlegesítve
        c.post(f"/api/missions/{m['id']}/close", headers=H)
        c.delete(f"/api/missions/{m['id']}", headers=H)
        fb = c.get("/api/feedback").json()
        assert len(fb) == 1 and fb[0]["mission_id"] is None and fb[0]["mission_name"] == "Pilot 1"
        assert c.delete(f"/api/feedback/{fb[0]['id']}", headers=H).status_code == 200


def test_usage_counts_without_personal_data() -> None:
    with client() as c:
        c.post("/api/auth/login", json={"username": "admin", "password": "admin-jelszo"})
        m = c.post("/api/missions", headers=H, json={"name": "Stat"}).json()
        c.get(f"/api/missions/{m['id']}/export.gpx")
        c.get(f"/api/missions/{m['id']}/export.gpx")
        c.get("/api/w3w/to-words?lat=47.65&lon=19.28")
        assert c.post("/api/usage", headers=H, json={"feature": "playback"}).status_code == 204
        c.post("/api/usage", headers=H, json={"feature": "mission_delete"})  # szerveroldali – kliens nem növelheti
        c.post("/api/usage", headers=H, json={"feature": "kitalalt"})
        u = {x["feature"]: x for x in c.get("/api/usage").json()["features"]}
        assert u["mission_create"]["count"] == 1 and u["export_gpx"]["count"] == 2
        assert u["w3w_lookup"]["count"] == 1 and u["playback"]["count"] == 1
        assert u["mission_delete"]["count"] == 0 and "kitalalt" not in u
        assert u["dispatch"]["count"] == 0  # a nem használt funkciók is látszanak
        from sqlalchemy import inspect

        from app.db import _engine

        cols = {col["name"] for col in inspect(_engine).get_columns("usage_stat")}
        assert cols == {"day", "feature", "count"}  # nincs felhasználó / bevetés azonosító


def test_feedback_screenshot_upload_and_admin_view() -> None:
    """#4: képernyőkép csatolása; csak valódi kép, max. 3; csak admin nézheti."""
    import io

    from app.auth import create_user
    from app.db import session_factory

    png = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
    app = create_app(make_settings(), MockZelloClient(), start_background=False)
    with TestClient(app) as c:
        with session_factory()() as db:
            create_user(db, "iranyito", "Titkos-jelszo-42")
        c.post("/api/auth/login", json={"username": "iranyito", "password": "Titkos-jelszo-42"})
        fid = c.post("/api/feedback", headers=H, json={"category": "hiba", "text": "rossz a térkép"}).json()["id"]
        up = lambda data, name="kep.png": c.post(f"/api/feedback/{fid}/images", headers=H,  # noqa: E731
                                                  files={"file": (name, io.BytesIO(data), "image/png")})
        r = up(png)
        assert r.status_code == 201 and r.json()["mime"] == "image/png"
        assert up(b"<svg onload=alert(1)>", "x.png").status_code == 400  # nem kép, hiába .png
        assert up(b"<html><script>alert(1)</script>", "x.png").status_code == 400
        assert up(png).status_code == 201 and up(png).status_code == 201
        assert up(png).status_code == 400  # 4. kép
        iid = r.json()["id"]
        assert c.get(f"/api/feedback/{fid}/images/{iid}").status_code == 403  # nem admin
        c.post("/api/auth/logout", headers=H)
        c.post("/api/auth/login", json={"username": "admin", "password": "admin-jelszo"})
        img = c.get(f"/api/feedback/{fid}/images/{iid}")
        assert img.status_code == 200 and img.headers["content-type"] == "image/png" and img.content == png
        assert "sandbox" in img.headers["content-security-policy"]
        assert len(c.get("/api/feedback").json()[0]["images"]) == 3
        assert f"/api/feedback/{fid}/images/{iid}" in c.get("/api/feedback.csv").text
        # más visszajelzéséhez nem csatolhat (admin igen)
        assert c.delete(f"/api/feedback/{fid}", headers=H).status_code == 200
        assert c.get(f"/api/feedback/{fid}/images/{iid}").status_code == 404  # törléssel a kép is
