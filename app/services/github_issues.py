"""Új visszajelzésből GitHub-issue (értesítés a fejlesztőknek).

Adatminimalizálás: az issue-ba csak a visszajelzés szövege, kategóriája, a beküldő felhasználóneve, a verzió és az
azonosító kerül. A bevetés neve (gyakran az eltűnt személy neve) és a képernyőképek NEM: azok a szerveren maradnak,
admin nézi meg őket a felületen. A token soha nem kerül naplóba.
"""

from __future__ import annotations

import logging

import httpx

from app.config import Settings
from app.db import session_factory
from app.models import Feedback

log = logging.getLogger(__name__)

API = "https://api.github.com"
LABEL = "visszajelzés"
CATEGORY_LABELS = {"hiba": "Hiba", "hianyzik": "Hiányzó funkció", "otlet": "Ötlet", "egyeb": "Egyéb"}


def enabled(settings: Settings) -> bool:
    return bool(settings.github_feedback_token.get_secret_value() and settings.github_feedback_repo)


def issue_payload(f: Feedback) -> dict:
    def neutralize_user_text(text: str) -> str:
        return text.replace("@", "@\u200b").replace("#", "#\u200b")

    user_text = neutralize_user_text(f.text.strip())
    first = (user_text.splitlines() or [""])[0]
    title = f"[visszajelzés #{f.id}] {CATEGORY_LABELS.get(f.category, f.category)}: {first[:80]}"
    body = "\n".join([
        user_text,
        "",
        "---",
        f"- Kategória: {CATEGORY_LABELS.get(f.category, f.category)}",
        f"- Beküldő: `{f.author}`",
        f"- Verzió: `{f.app_version or '?'}`",
        f"- Hol: `{f.context}`" if f.context else "- Hol: –",
        f"- Visszajelzés azonosító: {f.id}" + (" · bevetéshez kötve (a neve a szerveren)" if f.mission_id else ""),
        "- Képernyőképek (ha vannak): csak a szerveren, admin felületen (Visszajelzések).",
        "",
        "_Automatikusan nyitva a műveletirányító szerverről._",
    ])
    return {"title": title, "body": body, "labels": [LABEL]}


async def send_feedback_issue(settings: Settings, feedback_id: int,
                              transport: httpx.AsyncBaseTransport | None = None) -> None:
    """Háttérfeladat: issue nyitása; hiba esetén csak naplóz (a visszajelzés már el van mentve)."""
    if not enabled(settings):
        return
    with session_factory()() as db:
        f = db.get(Feedback, feedback_id)
        if f is None or f.issue_number:
            return
        payload = issue_payload(f)
    headers = {"Authorization": f"Bearer {settings.github_feedback_token.get_secret_value()}",
               "Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28",
               "User-Agent": "muveletiranyitas-feedback"}
    try:
        async with httpx.AsyncClient(timeout=15.0, transport=transport) as client:
            r = await client.post(f"{API}/repos/{settings.github_feedback_repo}/issues", json=payload,
                                  headers=headers)
        if r.status_code != 201:
            log.warning("Visszajelzés #%s: GitHub-issue nem jött létre (HTTP %s)", feedback_id, r.status_code)
            return
        number = int(r.json()["number"])
    except (httpx.HTTPError, ValueError, KeyError) as exc:
        log.warning("Visszajelzés #%s: GitHub-issue hiba: %s", feedback_id, type(exc).__name__)
        return
    with session_factory()() as db:
        f = db.get(Feedback, feedback_id)
        if f is not None:
            f.issue_number = number
            db.commit()
    log.info("Visszajelzés #%s → GitHub-issue #%s", feedback_id, number)
