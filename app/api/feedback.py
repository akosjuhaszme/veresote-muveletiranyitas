"""Pilot-visszajelzések és használati statisztika."""

from __future__ import annotations

import csv
import io
import logging
import time
from typing import Any, Literal

from fastapi import APIRouter, BackgroundTasks, Depends, File, HTTPException, Query, Request, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth import current_user, require_admin
from app.db import get_db
from app.models import AppUser, Feedback, FeedbackImage, Mission
from app.services import github_issues
from app.services.images import image_response, read_upload
from app.version import version_string
from app.services.usage import CLIENT_FEATURES, summary, track

router = APIRouter(prefix="/api", tags=["feedback"], dependencies=[Depends(current_user)])
client_log = logging.getLogger("app.client")

CATEGORIES = {"hiba": "Hiba", "hianyzik": "Hiányzó funkció", "otlet": "Ötlet", "egyeb": "Egyéb"}
STATUS_LABELS = {"beerkezett": "Beérkezett", "folyamatban": "Folyamatban", "javitva": "Javítva",
                 "lezarva": "Lezárva"}


class FeedbackIn(BaseModel):
    category: Literal["hiba", "hianyzik", "otlet", "egyeb"] = "egyeb"
    text: str = Field(min_length=3, max_length=4000)
    mission_id: int | None = None
    context: str | None = Field(default=None, max_length=200)


def _dict(f: Feedback) -> dict[str, Any]:
    return {"id": f.id, "mission_id": f.mission_id, "mission_name": f.mission_name, "category": f.category,
            "category_label": CATEGORIES.get(f.category, f.category), "text": f.text, "context": f.context,
            "author": f.author, "created_at": f.created_at, "images": [i.id for i in f.images],
            "app_version": f.app_version, "issue_number": f.issue_number,
            "status": f.status or "beerkezett", "status_label": STATUS_LABELS.get(f.status or "beerkezett"),
            "fixed_version": f.fixed_version}


@router.post("/feedback", status_code=201)
def add_feedback(body: FeedbackIn, request: Request, background: BackgroundTasks, db: Session = Depends(get_db),
                 user: AppUser = Depends(current_user)) -> dict:
    m = db.get(Mission, body.mission_id) if body.mission_id else None
    if body.mission_id and m is None:
        raise HTTPException(400, "Ismeretlen bevetés")
    f = Feedback(mission_id=m.id if m else None, mission_name=m.name if m else None, category=body.category,
                 text=body.text.strip(), context=body.context, author=user.username, app_version=version_string())
    db.add(f)
    db.commit()
    track(db, "feedback")
    settings = request.app.state.settings
    if github_issues.enabled(settings):  # értesítés a fejlesztőknek (háttérben, a válasz nem vár rá)
        background.add_task(github_issues.send_feedback_issue, settings, f.id)
    return _dict(f)


@router.get("/feedback/mine")
def my_feedback(db: Session = Depends(get_db), user: AppUser = Depends(current_user)) -> list[dict[str, Any]]:
    rows = db.scalars(select(Feedback).where(Feedback.author == user.username)
                      .order_by(Feedback.created_at.desc())).all()
    result = []
    for f in rows:
        status = f.status or "beerkezett"
        result.append({"id": f.id, "created_at": f.created_at,
                       "category_label": CATEGORIES.get(f.category, f.category), "text": f.text,
                       "status": status, "status_label": STATUS_LABELS.get(status),
                       "fixed_version": f.fixed_version})
    return result


MAX_IMAGES_PER_FEEDBACK = 3


@router.post("/feedback/{fid}/images", status_code=201)
async def add_feedback_image(fid: int, file: UploadFile = File(...), db: Session = Depends(get_db),
                             user: AppUser = Depends(current_user)) -> dict:
    """Képernyőkép csatolása (a visszajelzés beküldője vagy admin; legfeljebb 3 kép, egyenként max. 5 MB)."""
    f = db.get(Feedback, fid)
    if f is None:
        raise HTTPException(404, "Nem található")
    if f.author != user.username and not user.is_admin:
        raise HTTPException(403, "Csak a saját visszajelzésedhez csatolhatsz képet")
    data, mime = await read_upload(file, count=len(f.images), limit=MAX_IMAGES_PER_FEEDBACK)
    img = FeedbackImage(feedback_id=f.id, mime=mime, data=data)
    db.add(img)
    db.commit()
    return {"id": img.id, "mime": mime, "size": len(data)}


@router.get("/feedback/{fid}/images/{iid}", dependencies=[Depends(require_admin)])
def get_feedback_image(fid: int, iid: int, db: Session = Depends(get_db)) -> Response:
    img = db.get(FeedbackImage, iid)
    return image_response(img if img and img.feedback_id == fid else None, f"visszajelzes-{fid}-{iid}")


@router.get("/feedback", dependencies=[Depends(require_admin)])
def list_feedback(db: Session = Depends(get_db)) -> list[dict[str, Any]]:
    return [_dict(f) for f in db.scalars(select(Feedback).order_by(Feedback.created_at.desc()))]


@router.delete("/feedback/{fid}", dependencies=[Depends(require_admin)])
def delete_feedback(fid: int, db: Session = Depends(get_db)) -> dict:
    f = db.get(Feedback, fid)
    if f is None:
        raise HTTPException(404, "Nem található")
    db.delete(f)
    db.commit()
    return {"deleted": True}


def _csv_safe(v: object) -> str:
    """CSV-injekció ellen: az Excel képletként értelmezné az =,+,-,@ kezdetű cellákat."""
    s = "" if v is None else str(v)
    return "'" + s if s[:1] in ("=", "+", "-", "@", "\t", "\r") else s


@router.get("/feedback.csv", dependencies=[Depends(require_admin)])
def feedback_csv(request: Request, db: Session = Depends(get_db)) -> Response:
    base = str(request.base_url).rstrip("/")
    buf = io.StringIO()
    w = csv.writer(buf, delimiter=";")
    w.writerow(["Időpont (UTC)", "Kategória", "Bevetés", "Szerző", "Környezet", "Szöveg", "Képek", "Verzió"])
    for f in db.scalars(select(Feedback).order_by(Feedback.created_at)):
        w.writerow([_csv_safe(x) for x in (time.strftime("%Y-%m-%d %H:%M", time.gmtime(f.created_at)),
                                           CATEGORIES.get(f.category, f.category), f.mission_name, f.author,
                                           f.context, f.text,
                                           " ".join(f"{base}/api/feedback/{f.id}/images/{i.id}" for i in f.images),
                                           f.app_version)])
    # UTF-8 BOM, hogy az Excel jól nyissa meg az ékezeteket
    return Response("﻿" + buf.getvalue(), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": 'attachment; filename="visszajelzesek.csv"'})


class ClientErrorIn(BaseModel):
    message: str = Field(max_length=500)
    source: str | None = Field(default=None, max_length=200)
    line: int | None = None
    stack: str | None = Field(default=None, max_length=1500)
    context: str | None = Field(default=None, max_length=200)


def _one_line(s: str | None) -> str:
    return " ⏎ ".join((s or "").split("\n"))[:1500].replace("\r", "")


@router.post("/client-error", status_code=204)
def client_error(body: ClientErrorIn, user: AppUser = Depends(current_user)) -> Response:
    """A böngészőben keletkezett JavaScript-hiba a szerver naplójába kerül (a pilot hibakereséséhez)."""
    client_log.warning("KLIENS-HIBA [%s] %s | %s:%s | %s | %s", user.username, _one_line(body.message),
                       _one_line(body.source), body.line, _one_line(body.context), _one_line(body.stack))
    return Response(status_code=204)


class UsageIn(BaseModel):
    feature: str = Field(max_length=40)


@router.post("/usage", status_code=204)
def usage_ping(body: UsageIn, db: Session = Depends(get_db)) -> Response:
    if body.feature in CLIENT_FEATURES:
        track(db, body.feature)
    return Response(status_code=204)


@router.get("/usage", dependencies=[Depends(require_admin)])
def usage_summary(days: int = Query(default=90, ge=1, le=3650), db: Session = Depends(get_db)) -> dict[str, Any]:
    return {"days": days, "features": summary(db, days)}


@router.get("/admin/report", dependencies=[Depends(require_admin)])
def admin_report(request: Request, days: int = Query(default=7, ge=1, le=90),
                 db: Session = Depends(get_db)) -> Response:
    """Diagnosztikai jelentés (ugyanaz, mint: python -m app.cli report) – letölthető szövegfájl."""
    from app.services.report import build_report

    text = build_report(db, request.app.state.settings.log_dir, days)
    return Response(text, media_type="text/plain; charset=utf-8",
                    headers={"Content-Disposition": 'attachment; filename="diagnosztika.txt"'})
