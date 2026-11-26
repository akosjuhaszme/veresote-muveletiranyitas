"""Fix pontok (POI) katalógusa: Műveletirányítás, elsősegélypont, WC, pihenő stb."""

from __future__ import annotations

# kulcs → (megnevezés, ikon, szín, egyedi-e a bevetésben)
POI_KINDS: dict[str, tuple[str, str, str, bool]] = {
    "command": ("Műveletirányítás", "🏠", "#b71c1c", True),
    "pls": ("Utolsó ismert pont (PLS/LKP)", "❗", "#d50000", False),
    "clue": ("Nyom / talált tárgy", "🔍", "#ef6c00", False),
    "firstaid": ("Elsősegélypont", "✚", "#c62828", False),
    "assembly": ("Gyülekezőpont", "👥", "#2e7d32", False),
    "rest": ("Pihenő", "☕", "#6d4c41", False),
    "warming": ("Melegedő", "🔥", "#e65100", False),
    "wc": ("WC", "🚻", "#1565c0", False),
    "water": ("Víz / ellátás", "💧", "#0277bd", False),
    "parking": ("Parkoló", "🅿", "#455a64", False),
    "hlz": ("Helikopter-leszálló", "🚁", "#6a1b9a", False),
    "drone_base": ("Drón felszállóhely", "🚁", "#37474f", False),
    "other": ("Egyéb", "📍", "#555555", False),
}


def poi_catalog() -> list[dict[str, object]]:
    return [{"key": k, "label": v[0], "icon": v[1], "color": v[2], "unique": v[3]} for k, v in POI_KINDS.items()]
