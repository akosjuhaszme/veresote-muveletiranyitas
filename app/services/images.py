"""Feltöltött képek ellenőrzése (visszajelzés-képernyőkép, nyom-fotó).

Csak a tartalom alapján felismert PNG / JPEG / WebP / GIF fogadható el (a fájlnév és a böngésző által
küldött típus nem számít), így HTML vagy SVG nem kerülhet be képnek álcázva.
"""

from __future__ import annotations

from typing import Protocol

from fastapi import HTTPException, UploadFile
from starlette.responses import Response

MAX_IMAGE_BYTES = 5 * 1024 * 1024
# a kép önálló megnyitásakor se futhasson benne semmi (pl. ha egy böngésző mégis HTML-ként értelmezné)
IMAGE_CSP = "default-src 'none'; sandbox"


class ImageError(ValueError):
    pass


def sniff_image(data: bytes) -> str:
    """A kép MIME-típusa a fájl első bájtjai alapján; ismeretlen / túl nagy / üres esetén ``ImageError``."""
    if not data:
        raise ImageError("Üres fájl")
    if len(data) > MAX_IMAGE_BYTES:
        raise ImageError(f"A kép túl nagy (max. {MAX_IMAGE_BYTES // (1024 * 1024)} MB)")
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "image/gif"
    raise ImageError("Csak PNG, JPEG, WebP vagy GIF kép tölthető fel")


class StoredImage(Protocol):
    mime: str
    data: bytes


async def read_upload(file: UploadFile, *, count: int, limit: int, what: str = "kép") -> tuple[bytes, str]:
    """Feltöltött kép beolvasása és ellenőrzése egységesen (darabszám-korlát, méret, valódi képformátum).

    ``count`` a már csatolt képek száma. Hibánál ``HTTPException`` (400)."""
    if count >= limit:
        raise HTTPException(400, f"Legfeljebb {limit} {what} csatolható")
    data = await file.read(MAX_IMAGE_BYTES + 1)
    try:
        return data, sniff_image(data)
    except ImageError as exc:
        raise HTTPException(400, str(exc)) from exc


def image_response(img: StoredImage | None, filename: str) -> Response:
    """Tárolt kép kiszolgálása: helyes típus, beágyazott megjelenítés, szigorú CSP. Nincs → 404."""
    if img is None:
        raise HTTPException(404, "Nem található")
    return Response(img.data, media_type=img.mime,
                    headers={"Content-Disposition": f'inline; filename="{filename}"',
                             "Content-Security-Policy": IMAGE_CSP, "Cache-Control": "private, max-age=3600"})
