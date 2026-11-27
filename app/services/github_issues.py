"""Új visszajelzésből GitHub-issue (értesítés a fejlesztőknek).

Adatminimalizálás: az issue-ba csak a visszajelzés szövege, kategóriája, a beküldő felhasználóneve, a verzió és az
azonosító kerül. A bevetés neve (gyakran az eltűnt személy neve) és a képernyőképek NEM: azok a szerveren maradnak,
admin nézi meg őket a felületen. A token soha nem kerül naplóba.
"""

from __future__ import annotations

import asyncio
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


def _headers(settings: Settings) -> dict[str, str]:
    return {"Authorization": f"Bearer {settings.github_feedback_token.get_secret_value()}",
            "Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "muveletiranyitas-feedback"}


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
    try:
        async with httpx.AsyncClient(timeout=15.0, transport=transport) as client:
            r = await client.post(f"{API}/repos/{settings.github_feedback_repo}/issues", json=payload,
                                  headers=_headers(settings))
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


async def sync_issue_states(settings: Settings, transport: httpx.AsyncBaseTransport | None = None) -> int:
    """A kapcsolódó GitHub-issue-k állapotát és kiadási verzióját szinkronizálja."""
    if not enabled(settings):
        return 0

    issues: list[dict] = []
    try:
        async with httpx.AsyncClient(timeout=15.0, transport=transport) as client:
            for page in range(1, 4):
                response = await client.get(
                    f"{API}/repos/{settings.github_feedback_repo}/issues",
                    params={"labels": LABEL, "state": "all", "sort": "updated", "direction": "desc",
                            "per_page": 100, "page": page},
                    headers=_headers(settings),
                )
                if response.status_code != 200:
                    log.warning("GitHub-issue állapotok lekérése sikertelen (HTTP %s)", response.status_code)
                    return 0
                page_issues = response.json()
                if not isinstance(page_issues, list):
                    log.warning("GitHub-issue állapotok lekérése sikertelen (érvénytelen válasz)")
                    return 0
                issues.extend(issue for issue in page_issues if isinstance(issue, dict))
                if len(page_issues) < 100:
                    break
    except (httpx.HTTPError, ValueError) as exc:
        log.warning("GitHub-issue állapotok lekérése sikertelen (%s)", type(exc).__name__)
        return 0

    updates: dict[int, tuple[str, str | None]] = {}
    for issue in issues:
        if "pull_request" in issue:
            continue
        number = issue.get("number")
        if not isinstance(number, int):
            continue
        raw_labels = issue.get("labels", [])
        if not isinstance(raw_labels, list):
            raw_labels = []
        labels = {label["name"] for label in raw_labels
                  if isinstance(label, dict) and isinstance(label.get("name"), str)}
        if issue.get("state") == "open":
            updates[number] = ("folyamatban" if "folyamatban" in labels else "beerkezett", None)
        elif issue.get("state") == "closed":
            if issue.get("state_reason") == "not_planned":
                updates[number] = ("lezarva", None)
            else:
                # több „kiadva:” címkénél a legkorábbi (az első kiadás, amiben a javítás kint volt)
                releases = sorted(label[len("kiadva:"):] for label in labels if label.startswith("kiadva:"))
                release = releases[0] if releases else None
                if release:
                    updates[number] = ("javitva", release)
                else:
                    updates[number] = ("folyamatban", None)

    if not updates:
        return 0
    changed = 0
    with session_factory()() as db:
        feedback = db.query(Feedback).filter(Feedback.issue_number.in_(updates)).all()
        for item in feedback:
            status, fixed_version = updates[item.issue_number]
            if (item.status, item.fixed_version) != (status, fixed_version):
                item.status = status
                item.fixed_version = fixed_version
                changed += 1
        if changed:
            db.commit()
    return changed


async def feedback_sync_loop(settings: Settings, interval_s: int = 900) -> None:
    while True:
        try:
            await sync_issue_states(settings)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001
            log.warning("Visszajelzés-állapot szinkronizálási hiba: %s", type(exc).__name__)
        await asyncio.sleep(interval_s)
