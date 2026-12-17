"""Változásnapló bejegyzéseinek feldolgozása és verzió szerinti kiválasztása."""

from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path

_VERSION_RE = re.compile(r"^\d{4}\.\d{2}\.\d{2}(?:\.\d+)?$")
_GROUP_RE = re.compile(r"^\*\*(.+)\*\*$")


def parse_version(s: str) -> tuple[int, ...] | None:
    if not isinstance(s, str) or not _VERSION_RE.fullmatch(s):
        return None
    try:
        return tuple(int(part) for part in s.split("."))
    except ValueError:
        return None


@lru_cache(maxsize=16)
def _read_changelog(path: str, mtime_ns: int) -> tuple[dict, ...]:
    del mtime_ns
    try:
        lines = Path(path).read_text(encoding="utf-8").splitlines()
    except OSError:
        return ()

    sections: list[dict] = []
    section: dict | None = None
    group: dict | None = None
    active_item: str | None = None

    def finish_section() -> None:
        if section is not None:
            sections.append(section)

    for line in lines:
        if line.startswith("## "):
            finish_section()
            version = line[3:].strip()
            section = {"version": version, "groups": []} if parse_version(version) else None
            group = None
            active_item = None
            continue
        if section is None:
            continue
        group_match = _GROUP_RE.fullmatch(line.strip())
        if group_match:
            group = {"title": group_match.group(1), "items": []}
            section["groups"].append(group)
            active_item = None
        elif line.startswith("- ") and group is not None:
            active_item = line[2:].strip()
            group["items"].append(active_item)
        elif line[:1].isspace() and line.strip() and active_item is not None and group is not None:
            active_item += " " + line.strip()
            group["items"][-1] = active_item
        elif line.strip():
            active_item = None
    finish_section()
    return tuple(sections)


def changelog_sections(path: str | Path) -> list[dict]:
    try:
        resolved = str(Path(path))
        mtime_ns = Path(path).stat().st_mtime_ns
    except OSError:
        return []
    return [dict(section, groups=[dict(group, items=list(group["items"])) for group in section["groups"]])
            for section in _read_changelog(resolved, mtime_ns)]


def whats_new(last_seen: str | None, current: str, sections: list[dict]) -> list[dict]:
    current_version = parse_version(current)
    if current_version is None:
        return []
    last_version = parse_version(last_seen) if last_seen else None
    selected = []
    for section in sections:
        version = parse_version(section.get("version", ""))
        if version is None or version > current_version:
            continue
        if last_version is None:
            if version == current_version:
                selected.append(section)
        elif last_version < version <= current_version:
            selected.append(section)
    return sorted(selected, key=lambda section: parse_version(section["version"]), reverse=True)[:5]
