"""502-es átjáróhiba és újrapróbálás böngészőben, hibainjektáló proxyn át."""

from __future__ import annotations

import binascii
import struct
import time
import zlib

import pytest

from tests.browser.conftest import H, api_cache_paths, designate_this_device, login

pytestmark = pytest.mark.browser


def _bevetes_letrehozasa(page, nev: str) -> int:  # type: ignore[no-untyped-def]
    mission_id = page.evaluate("""async ([headers, name]) => {
        const r = await fetch('/api/missions', {method: 'POST', headers,
            body: JSON.stringify({name, participants: [], teams: []})});
        if (!r.ok) throw new Error(await r.text());
        return (await r.json()).id;
    }""", [H, nev])
    page.evaluate("(id) => localStorage.setItem('zsar.mission', String(id))", mission_id)
    page.reload()
    page.wait_for_function("(name) => document.querySelector('#missionTitle').textContent.includes(name)", arg=nev,
                           timeout=20000)
    return mission_id


def _apro_png() -> bytes:
    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", binascii.crc32(kind + data) & 0xFFFFFFFF)

    return (b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(b"\x00\xff\x00\x00\xff"))
            + chunk(b"IEND", b""))


def test_lekerdezesek_502_utan_helyreall_a_kapcsolat(context, proxy) -> None:  # type: ignore[no-untyped-def]
    page = context.new_page()
    login(page, proxy.base)
    bar = page.locator("#offlineBar")

    proxy.fail(r"^/api/", method="GET")
    bar.wait_for(state="visible", timeout=25000)  # a következő 10 mp-es lekérdezési ciklus hibája
    assert "Nincs kapcsolat a szerverrel" in bar.inner_text()
    hatarido = time.monotonic() + 25
    while proxy.hits(r"^/api/", method="GET") <= 1 and time.monotonic() < hatarido:
        page.wait_for_timeout(250)
    assert proxy.hits(r"^/api/", method="GET") > 1

    proxy.clear()
    bar.wait_for(state="hidden", timeout=25000)


def test_kijelolt_gep_502_nel_is_mutatja_a_gyorsitotarazott_allapot(context, proxy) -> None:  # type: ignore[no-untyped-def]
    page = context.new_page()
    login(page, proxy.base)
    designate_this_device(page)
    page.reload()
    page.wait_for_load_state("networkidle")
    page.wait_for_function("""async () => (await caches.has('zsar-api-v2'))
        && (await (await caches.open('zsar-api-v2')).keys()).length > 0""", timeout=15000)
    assert api_cache_paths(page)

    proxy.fail(r"^/api/", method="GET")
    page.reload()
    bar = page.locator("#offlineBar")
    bar.wait_for(state="visible", timeout=20000)
    assert "Nincs kapcsolat a szerverrel" in bar.inner_text()
    assert "Belépve: admin" in page.locator("#whoami").inner_text()


def test_naplojegyzet_502_utan_ujraprobalhato(context, proxy) -> None:  # type: ignore[no-untyped-def]
    page = context.new_page()
    login(page, proxy.base)
    mission_id = _bevetes_letrehozasa(page, "502-es naplóteszt")
    page.locator('.tabs button[data-tab="log"]').click()
    page.locator("#formNote input[name=text]").wait_for(state="visible")

    text = "502 után is megmaradó naplójegyzet"
    note = page.locator("#formNote input[name=text]")
    note.fill(text)
    proxy.fail(r"^/api/missions/\d+/log/note$", method="POST", times=1)
    with page.expect_response(lambda response: response.url.endswith("/log/note")
                              and response.request.method == "POST") as failed_note:
        page.locator("#formNote button[type=submit]").click()
    assert failed_note.value.status == 502

    toast = page.locator(".toast.err")
    toast.wait_for(state="visible", timeout=10000)
    assert "nem mentődött" in toast.inner_text()
    assert note.input_value() == text
    assert proxy.hits(r"^/api/missions/\d+/log/note$", method="POST") == 1

    page.locator("#formNote button[type=submit]").click()
    page.locator("#logList").get_by_text(text, exact=True).wait_for(state="visible", timeout=15000)
    count = page.evaluate("""async ([id, text]) => {
        const r = await (await fetch(`/api/missions/${id}/log?types=event`)).json();
        return r.items.filter((item) => item.type === 'note' && item.text === text).length;
    }""", [mission_id, text])
    assert count == 1
    assert note.input_value() == ""


def test_nyomfoto_502_utan_ujraprobalhato_duplikalt_nyom_nelkul(context, proxy) -> None:  # type: ignore[no-untyped-def]
    page = context.new_page()
    login(page, proxy.base)
    mission_id = _bevetes_letrehozasa(page, "502-es nyomteszt")
    page.evaluate("openClue({lat: 47.65, lon: 19.28})")
    page.locator("#dlgClue").wait_for(state="visible")
    name = "502 után is mentett nyom"
    page.locator("#formClue input[name=name]").fill(name)
    page.locator("#clueFile").set_input_files({
        "name": "apró.png", "mimeType": "image/png", "buffer": _apro_png(),
    })
    assert page.locator("#clueThumbs figure").count() == 1

    proxy.fail(r"^/api/pois/\d+/photos$", method="POST", times=1)
    with page.expect_response(lambda response: response.url.endswith("/photos")
                              and response.request.method == "POST") as failed_photo:
        page.locator("#formClue button[type=submit]").click()
    assert failed_photo.value.status == 502
    toast = page.locator(".toast.err")
    toast.wait_for(state="visible", timeout=10000)
    assert "fotó feltöltése nem sikerült" in toast.inner_text()
    assert page.locator("#dlgClue").evaluate("(dialog) => dialog.open")
    assert page.locator("#clueThumbs figure").count() == 1

    with page.expect_response(lambda response: response.url.endswith("/photos")
                              and response.request.method == "POST") as retried_photo:
        page.locator("#formClue button[type=submit]").click()
    assert retried_photo.value.status == 201
    page.locator("#dlgClue").wait_for(state="hidden", timeout=15000)
    page.wait_for_function("(text) => document.querySelector('#toast').textContent.includes(text)",
                           arg="Nyom mentve.", timeout=10000)
    assert "Nyom mentve." in page.locator("#toast").inner_text()
    saved = page.evaluate("""async (id) => {
        const mission = await (await fetch(`/api/missions/${id}`)).json();
        return mission.pois.filter((poi) => poi.kind === 'clue' && poi.name === '502 után is mentett nyom');
    }""", mission_id)
    assert len(saved) == 1
    assert len(saved[0]["photos"]) == 1
    assert proxy.hits(r"^/api/pois/\d+/photos$", method="POST") == 1


def test_indulaskori_502_utan_a_boot_ujraprobal(context, proxy) -> None:  # type: ignore[no-untyped-def]
    page = context.new_page()
    login(page, proxy.base)
    page.wait_for_load_state("networkidle")
    assert api_cache_paths(page) == []  # nem kijelölt gép: nincs helyi másolat, a boot tényleg elbukik

    proxy.fail(r"^/api/", method="GET")
    page.reload()
    bar = page.locator("#offlineBar")
    bar.wait_for(state="visible", timeout=20000)
    assert "Belépve" not in page.locator("#whoami").inner_text()

    proxy.clear()  # a boot 10 mp-enként magától újrapróbál, oldal-újratöltés nélkül
    page.wait_for_function("() => document.querySelector('#whoami').textContent.includes('Belépve: admin')",
                           timeout=30000)
    bar.wait_for(state="hidden", timeout=20000)
