"""Szerepek (medic, kutyás, drónos…) és hívójelek.

Hívójel szabálya (ha nincs kézzel megadva):
  * csapat + első szerep:        „Alfa Medic”
  * több azonos szerep a csapatban: „Alfa Medic 1”, „Alfa Medic 2”
  * szerep nélkül a csapatban:      „Alfa 1”, „Alfa 2” (ha egyedül van: „Alfa”)
  * ha a szerep szava a csapat neve (pl. „Drón” csapat, drónos szerep): „Drón 1”
  * csapat nélkül:                  a szerep szava („Medic”), különben nincs hívójel
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

# kulcs → (magyar megnevezés, hívójel-szó, ikon); a sorrend egyben elsőbbség a hívójelnél
ROLES: dict[str, tuple[str, str, str]] = {
    "lead": ("Csapatvezető", "Vezető", "★"),
    "doctor": ("Orvos", "Doki", "⚕"),
    "medic": ("Elsősegélynyújtó", "Medic", "✚"),
    "dog": ("Keresőkutya-vezető", "K9", "🐕"),
    "drone": ("Drón pilóta", "Drón", "🚁"),
}
ROLE_ORDER = list(ROLES)


def clean_roles(roles: Iterable[str]) -> list[str]:
    """Ismert, egyedi szerepek a katalógus sorrendjében."""
    s = {r for r in roles if r in ROLES}
    return [r for r in ROLE_ORDER if r in s]


def roles_to_str(roles: Iterable[str]) -> str:
    return ",".join(clean_roles(roles))


def roles_from_str(text: str | None) -> list[str]:
    return clean_roles((text or "").split(","))


def role_catalog() -> list[dict[str, str]]:
    return [{"key": k, "label": v[0], "callsign": v[1], "icon": v[2]} for k, v in ROLES.items()]


@dataclass(frozen=True)
class CallsignInput:
    pid: int
    team_name: str | None
    roles: Sequence[str]
    override: str | None = None


def compute_callsigns(items: Sequence[CallsignInput]) -> dict[int, str | None]:
    """Résztvevő-azonosító → hívójel (vagy None). Determinisztikus: azonosító szerinti sorrend."""
    base: dict[int, str | None] = {}
    for it in sorted(items, key=lambda x: x.pid):
        word = ROLES[it.roles[0]][1] if it.roles else None
        team = (it.team_name or "").strip() or None
        if team and word and word.casefold() == team.casefold():
            word = None  # „Drón” csapat drónosa → „Drón 1”, nem „Drón Drón”
        if team:
            base[it.pid] = f"{team} {word}" if word else team
        else:
            base[it.pid] = word
    groups: dict[str, list[int]] = defaultdict(list)
    for it in sorted(items, key=lambda x: x.pid):
        if not it.override and base[it.pid]:
            groups[base[it.pid].casefold()].append(it.pid)  # type: ignore[union-attr]
    out: dict[int, str | None] = {}
    for it in items:
        if it.override and it.override.strip():
            out[it.pid] = it.override.strip()
            continue
        b = base[it.pid]
        if b is None:
            out[it.pid] = None
            continue
        members = groups[b.casefold()]
        out[it.pid] = f"{b} {members.index(it.pid) + 1}" if len(members) > 1 else b
    # szerep nélküli csapattag: mindig sorszámot kap, ha a csapatban több ember van
    team_sizes: dict[str, int] = defaultdict(int)
    for it in items:
        if it.team_name:
            team_sizes[it.team_name.casefold()] += 1
    for it in items:
        if (not it.override and not it.roles and it.team_name and out[it.pid] == it.team_name.strip()
                and team_sizes[it.team_name.casefold()] > 1):
            out[it.pid] = f"{it.team_name.strip()} 1"
    return out


def label_with_callsign(callsign: str | None, display_name: str) -> str:
    return f"{callsign} ({display_name})" if callsign else display_name
