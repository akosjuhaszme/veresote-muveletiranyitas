"""what3words végpontok (a kulcs a szerveren marad)."""

from __future__ import annotations

import math
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request

from sqlalchemy.orm import Session

from app.auth import current_user
from app.db import get_db
from app.services.usage import track
from app.services.w3w import W3WClient, W3WError

router = APIRouter(prefix="/api/w3w", tags=["w3w"], dependencies=[Depends(current_user)])

MAX_GRID_DIAGONAL_M = 4000.0


def _client(request: Request) -> W3WClient:
    c = getattr(request.app.state, "w3w", None)
    if c is None:
        raise HTTPException(404, "A what3words nincs bekapcsolva (W3W_API_KEY).")
    return c


def _err(exc: W3WError) -> HTTPException:
    status = 400 if exc.code in ("BadWords", "BadCoordinates", "MissingWords", "BadBoundingBoxTooBig") else 502
    return HTTPException(status, str(exc))


@router.get("/status")
def status(request: Request) -> dict[str, Any]:
    c = getattr(request.app.state, "w3w", None)
    return {"enabled": c is not None, "mock": c is not None and type(c).__name__.startswith("Mock")}


@router.get("/to-words")
async def to_words(request: Request, lat: float = Query(ge=-90, le=90), lon: float = Query(ge=-180, le=180),
                   db: Session = Depends(get_db)) -> dict:
    track(db, "w3w_lookup")
    try:
        return (await _client(request).to_words(lat, lon)).as_dict()
    except W3WError as exc:
        raise _err(exc) from exc


@router.get("/to-coords")
async def to_coords(request: Request, words: str = Query(min_length=5, max_length=120),
                    db: Session = Depends(get_db)) -> dict:
    track(db, "w3w_search")
    try:
        return (await _client(request).to_coords(words)).as_dict()
    except W3WError as exc:
        raise _err(exc) from exc


@router.get("/suggest")
async def suggest(request: Request, q: str = Query(min_length=5, max_length=120),
                  lat: float | None = Query(default=None, ge=-90, le=90),
                  lon: float | None = Query(default=None, ge=-180, le=180),
                  db: Session = Depends(get_db)) -> dict:
    """AutoSuggest: rádión félrehallott / hiányos címre javaslatok, a fókuszponthoz (térképközép) közeliek elöl."""
    track(db, "w3w_suggest")
    focus = (lat, lon) if lat is not None and lon is not None else None
    try:
        return {"suggestions": [s.as_dict() for s in await _client(request).autosuggest(q, focus)]}
    except W3WError as exc:
        raise _err(exc) from exc


@router.get("/grid")
async def grid(
    request: Request,
    south: float = Query(ge=-90, le=90), west: float = Query(ge=-180, le=180),
    north: float = Query(ge=-90, le=90), east: float = Query(ge=-180, le=180),
) -> dict:
    if north <= south or east <= west:
        raise HTTPException(400, "Érvénytelen terület")
    dy = (north - south) * 111_320
    dx = (east - west) * 111_320 * math.cos(math.radians((north + south) / 2))
    if math.hypot(dx, dy) > MAX_GRID_DIAGONAL_M:
        raise HTTPException(400, "Túl nagy terület a rácshoz – nagyíts rá jobban.")
    try:
        return {"lines": await _client(request).grid(south, west, north, east)}
    except W3WError as exc:
        raise _err(exc) from exc
