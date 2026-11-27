"""Offline kliens a valódi böngészőben: service worker, kijelölt irányítógép, kijelentkezés, kiesés."""

from __future__ import annotations

import pytest

from tests.browser.conftest import api_cache_paths, designate_this_device, login

pytestmark = pytest.mark.browser


def test_service_worker_controls_page_and_caches_shell(context, server) -> None:  # type: ignore[no-untyped-def]
    page = context.new_page()
    login(page, server)
    shell = page.evaluate("""async () => {
        const c = await caches.open('zsar-shell-v1');
        return (await c.keys()).map((r) => new URL(r.url).pathname);
    }""")
    assert "/" in shell
    assert any(p.startswith("/static/") for p in shell)


def test_non_designated_device_stores_no_mission_data(context, server) -> None:  # type: ignore[no-untyped-def]
    page = context.new_page()
    with page.expect_response(lambda r: r.url.endswith("/api/auth/me")) as me:
        login(page, server)
    assert me.value.status == 200 and me.value.headers.get("x-offline-allow") is None
    page.wait_for_load_state("networkidle")  # a cache-elhető lekérdezések (me, status, missions) lefutottak
    assert api_cache_paths(page) == []


def test_designated_device_shows_last_state_offline(context, server) -> None:  # type: ignore[no-untyped-def]
    page = context.new_page()
    login(page, server)
    designate_this_device(page)
    page.reload()
    page.wait_for_function("""async () => {
        if (!(await caches.has('zsar-api-v2'))) return false;
        const c = await caches.open('zsar-api-v2');
        return (await c.keys()).some((r) => new URL(r.url).pathname === '/api/auth/me');
    }""", timeout=15000)

    context.set_offline(True)
    page.reload()  # a főoldal és az adatok is a helyi másolatból jönnek
    bar = page.locator("#offlineBar")
    bar.wait_for(state="visible", timeout=15000)
    assert "Nincs kapcsolat a szerverrel" in bar.inner_text()
    assert "Belépve: admin" in page.locator("#whoami").inner_text()  # az utolsó ismert állapot látszik


def test_logout_clears_local_copy_and_blocks_refill(context, server) -> None:  # type: ignore[no-untyped-def]
    page = context.new_page()
    login(page, server)
    designate_this_device(page)
    page.reload()
    page.wait_for_function("""async () => (await caches.has('zsar-api-v2'))
        && (await (await caches.open('zsar-api-v2')).keys()).length > 0""", timeout=15000)

    page.evaluate("document.querySelector('#btnLogout').click()")
    page.wait_for_url(f"{server}/login", timeout=15000)
    page.wait_for_load_state("networkidle")
    assert api_cache_paths(page) == []
    page.wait_for_timeout(11000)  # egy teljes lekérdezési ciklus után sem töltődhet vissza
    assert api_cache_paths(page) == []
    blocked = page.evaluate("""async () => {
        const m = await (await caches.open('zsar-meta-v1')).match('/__sw/api-blocked-until');
        return m ? Number(await m.text()) : 0;
    }""")
    assert blocked > 0  # a kijelentkezés utáni írási tilalom tartósan el van mentve


def test_network_loss_shows_offline_bar_without_local_copy(context, server) -> None:  # type: ignore[no-untyped-def]
    page = context.new_page()
    login(page, server)
    page.locator("#whoami").wait_for(state="visible")
    page.wait_for_load_state("networkidle")
    assert api_cache_paths(page) == []  # tényleg nincs helyi másolat: a sávot a hálózati hiba adja
    context.set_offline(True)
    bar = page.locator("#offlineBar")
    bar.wait_for(state="visible", timeout=20000)  # a következő 10 mp-es lekérdezés hibája
    assert "Nincs kapcsolat a szerverrel" in bar.inner_text()
    context.set_offline(False)
    bar.wait_for(state="hidden", timeout=20000)  # visszatéréskor eltűnik


def test_revoking_designation_clears_local_copy(context, server) -> None:  # type: ignore[no-untyped-def]
    page = context.new_page()
    login(page, server)
    designate_this_device(page)
    page.reload()
    page.wait_for_function("""async () => (await caches.has('zsar-api-v2'))
        && (await (await caches.open('zsar-api-v2')).keys()).length > 0""", timeout=15000)
    status = page.evaluate("""async (headers) => {
        const list = await (await fetch('/api/devices')).json();
        const me = list.find((d) => d.this_device);
        return (await fetch(`/api/devices/${me.id}`, {method: 'DELETE', headers})).status;
    }""", {"X-Requested-With": "zello-sar"})
    assert status == 200
    page.reload()  # az első engedély nélküli válasz után a service worker törli a másolatot
    page.wait_for_load_state("networkidle")
    assert api_cache_paths(page) == []
