"""„Saját visszajelzéseim” a Fiók ablakban, valódi böngészőben."""

from __future__ import annotations

import pytest

from tests.browser.conftest import H, login

pytestmark = pytest.mark.browser


def test_account_dialog_lists_own_feedback_with_status(context, server) -> None:  # type: ignore[no-untyped-def]
    page = context.new_page()
    login(page, server)
    status = page.evaluate("""async (headers) => (await fetch('/api/feedback', {method: 'POST', headers,
        body: JSON.stringify({category: 'hiba', text: 'Böngészőteszt: <b>nem HTML</b> visszajelzés'})})).status""", H)
    assert status == 201
    page.evaluate("document.querySelector('#btnAccount').click()")
    item = page.locator("#accMyFeedback .item").first
    item.wait_for(state="visible", timeout=15000)
    text = item.inner_text()
    assert "Beérkezett" in text and "Hiba" in text
    assert "<b>nem HTML</b>" in text  # szövegként jelenik meg, nem HTML-ként
    assert page.locator("#accMyFeedback b", has_text="nem HTML").count() == 0
