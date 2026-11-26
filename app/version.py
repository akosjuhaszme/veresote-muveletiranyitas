"""Az alkalmazás verziója: kiadásonként léptetett szám + a pontos commit (ha ismert).

A commitot Docker-buildnél a GIT_COMMIT build-argumentum adja (lásd docker-compose*.yml), forrásból
futtatva a .git mappából olvassuk. Ha egyik sem érhető el, csak a kiadás-szám látszik.
"""

from __future__ import annotations

import os
import re
from functools import lru_cache
from pathlib import Path

# Kiadásonként léptetendő (ÉÉÉÉ.HH.NN, azonos napon több kiadásnál .2, .3 …)
APP_VERSION = "2026.11.22"

_SHA_RE = re.compile(r"^[0-9a-f]{7,40}$")


def _commit_from_git(root: Path) -> str:
    git = root / ".git"
    try:
        head = (git / "HEAD").read_text(encoding="utf-8").strip()
        if not head.startswith("ref:"):
            return head
        ref = head.split(" ", 1)[1].strip()
        ref_file = git / ref
        if ref_file.is_file():
            return ref_file.read_text(encoding="utf-8").strip()
        packed = git / "packed-refs"
        if packed.is_file():
            for line in packed.read_text(encoding="utf-8").splitlines():
                if line.endswith(" " + ref):
                    return line.split(" ", 1)[0]
    except OSError:
        pass
    return ""


@lru_cache
def build_commit() -> str:
    """Rövid commit-azonosító (7 karakter) vagy üres szöveg."""
    sha = (os.environ.get("APP_COMMIT") or "").strip().lower()
    if not sha:
        sha = _commit_from_git(Path(__file__).resolve().parent.parent).lower()
    return sha[:7] if _SHA_RE.match(sha) else ""


def version_string() -> str:
    """Pl. „2026.11.22 (bf0be41)”."""
    c = build_commit()
    return f"{APP_VERSION} ({c})" if c else APP_VERSION


def version_info() -> dict[str, str]:
    return {"version": APP_VERSION, "commit": build_commit(), "label": version_string()}
