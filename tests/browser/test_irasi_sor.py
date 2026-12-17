"""Írási sor (magas rendelkezésre állás, 1b): a kijelölt gépen a kiesés alatt rögzített naplóbejegyzés és fix pont
sorba áll, és visszatéréskor duplikátum nélkül felmegy; nem kijelölt gépen semmi nem tárolódik helyben."""

from __future__ import annotations

import pytest

from tests.browser.conftest import designate_this_device, login
from tests.browser.test_502_proxy import _bevetes_letrehozasa

pytestmark = pytest.mark.browser

WRITES = r"^/api/missions/\d+/(log/note|pois)$"
OUTBOX = "() => JSON.parse(localStorage.getItem('zsar-outbox-v1') || '[]')"


def _sor_hossza(page, n: int) -> None:  # type: ignore[no-untyped-def]
    page.wait_for_function("(n) => JSON.parse(localStorage.getItem('zsar-outbox-v1') || '[]').length === n", arg=n,
                           timeout=20000)


def _naplo_fulre(page) -> None:  # type: ignore[no-untyped-def]
    page.locator('.tabs button[data-tab="log"]').click()
    page.locator("#formNote input[name=text]").wait_for(state="visible")


def _jegyzet(page, text: str) -> None:  # type: ignore[no-untyped-def]
    page.locator("#formNote input[name=text]").fill(text)
    page.locator("#formNote button[type=submit]").click()


def _szerveren(page, mission_id: int) -> dict[str, int]:  # type: ignore[no-untyped-def]
    return page.evaluate("""async (id) => {
        const log = await (await fetch(`/api/missions/${id}/log?types=event`)).json();
        const m = await (await fetch(`/api/missions/${id}`)).json();
        return {notes: log.items.filter((i) => i.type === 'note' && i.text.startsWith('Sor ')).length,
                pois: m.pois.filter((p) => p.name === 'Sor WC').length};
    }""", mission_id)


def _kijelolt_bevetes(page, proxy, nev: str) -> int:  # type: ignore[no-untyped-def]
    login(page, proxy.base)
    designate_this_device(page)
    mission_id = _bevetes_letrehozasa(page, nev)  # újratölt: a kijelölés már él
    _naplo_fulre(page)
    return mission_id


def test_kijelolt_gepen_a_kieses_alatti_irasok_visszateresekor_felmennek(context, proxy) -> None:  # type: ignore[no-untyped-def]
    page = context.new_page()
    mission_id = _kijelolt_bevetes(page, proxy, "Írási sor")

    proxy.fail(WRITES, method="POST")
    _jegyzet(page, "Sor 1")
    _sor_hossza(page, 1)
    _jegyzet(page, "Sor 2")
    _sor_hossza(page, 2)
    page.evaluate("(id) => sendOrQueue(`/api/missions/${id}/pois`, {kind: 'wc', name: 'Sor WC', lat: 47.6, lon: 19.2},"
                  " 'Sor WC')", mission_id)
    queue = page.evaluate(OUTBOX)
    assert len(queue) == 3 and {q["username"] for q in queue} == {"admin"}
    assert all(q["body"]["client_op_id"] for q in queue)
    assert page.locator("#formNote input[name=text]").input_value() == ""
    assert _szerveren(page, mission_id) == {"notes": 0, "pois": 0}

    proxy.clear()
    page.evaluate("() => flushOutbox()")  # a következő sikeres lekérdezés vagy az `online` esemény is ezt hívja
    _sor_hossza(page, 0)
    assert _szerveren(page, mission_id) == {"notes": 2, "pois": 1}


def test_ujrakuldott_elem_nem_duplikal(context, proxy) -> None:  # type: ignore[no-untyped-def]
    page = context.new_page()
    mission_id = _kijelolt_bevetes(page, proxy, "Duplikátum")
    # a kérés eljutott a szerverig, de a kliens nem tudja (pl. elveszett a válasz): ugyanaz az elem a sorban is ott van
    page.evaluate("""async (id) => {
        const body = {text: 'Sor egyszer', client_op_id: crypto.randomUUID(), client_ts: Math.floor(Date.now() / 1000)};
        const path = `/api/missions/${id}/log/note`;
        await api(path, {method: 'POST', body});
        localStorage.setItem('zsar-outbox-v1', JSON.stringify([{op: body.client_op_id, path, body, label: 'Sor',
            created: Date.now(), username: 'admin'}]));
        await flushOutbox();
    }""", mission_id)
    assert page.evaluate("() => localStorage.getItem('zsar-outbox-v1')") is None
    assert _szerveren(page, mission_id)["notes"] == 1


def test_mas_felhasznalo_es_lejart_elemei_nem_mennek_fel(context, proxy) -> None:  # type: ignore[no-untyped-def]
    page = context.new_page()
    mission_id = _kijelolt_bevetes(page, proxy, "Lejárt")
    page.evaluate("""async (id) => {
        const path = `/api/missions/${id}/log/note`;
        const item = (text, username, created) => ({op: crypto.randomUUID(), path, label: text, created, username,
            body: {text, client_op_id: crypto.randomUUID()}});
        localStorage.setItem('zsar-outbox-v1', JSON.stringify([
            item('Sor idegen', 'mas', Date.now()), item('Sor regi', 'admin', Date.now() - 13 * 3600 * 1000)]));
        await flushOutbox();
    }""", mission_id)
    assert page.evaluate("() => localStorage.getItem('zsar-outbox-v1')") is None
    assert _szerveren(page, mission_id)["notes"] == 0


def test_nem_kijelolt_gepen_nincs_helyi_sor(context, proxy) -> None:  # type: ignore[no-untyped-def]
    page = context.new_page()
    login(page, proxy.base)
    _bevetes_letrehozasa(page, "Nem kijelölt")
    _naplo_fulre(page)
    proxy.fail(WRITES, method="POST")
    _jegyzet(page, "Sor helyben nem")
    toast = page.locator(".toast.err")
    toast.wait_for(state="visible", timeout=10000)
    assert "nem mentődött" in toast.inner_text()
    assert page.locator("#formNote input[name=text]").input_value() == "Sor helyben nem"
    assert page.evaluate("() => localStorage.getItem('zsar-outbox-v1')") is None


def test_kijelentkezes_torli_a_sort(context, proxy) -> None:  # type: ignore[no-untyped-def]
    page = context.new_page()
    _kijelolt_bevetes(page, proxy, "Kijelentkezés")
    page.evaluate("() => localStorage.setItem('zsar-outbox-v1', '[{\"op\":\"x\"}]')")
    page.evaluate("() => document.querySelector('#btnLogout').click()")
    page.wait_for_url(f"{proxy.base}/login", timeout=15000)
    assert page.evaluate("() => localStorage.getItem('zsar-outbox-v1')") is None
