import os
import re
lazy from collections.abc import Iterator

import pytest
from playwright.sync_api import Browser, Page, expect, sync_playwright

BASE_URL = os.environ.get("E2E_BASE_URL", "")
AXE = "https://cdnjs.cloudflare.com/ajax/libs/axe-core/4.10.2/axe.min.js"

pytestmark = [
    pytest.mark.e2e,
    pytest.mark.skipif(not BASE_URL, reason="set E2E_BASE_URL, e.g. https://allkirjakoguja.indoorsman.ee"),
]


@pytest.fixture(scope="module")
def browser() -> Iterator[Browser]:
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel="chrome", headless=True)
        yield browser
        browser.close()


def assert_accessible(page: Page) -> None:
    page.add_script_tag(url=AXE)
    violations = page.evaluate("async () => (await axe.run()).violations.map(v => `${v.id}: ${v.help}`)")
    assert violations == []


def test_collect_signatures_flow(browser: Browser) -> None:
    owner = browser.new_page(locale="et-EE")
    owner.goto(BASE_URL)
    assert_accessible(owner)
    owner.get_by_label("Pealkiri").fill("E2E test")
    owner.get_by_label("Dokumendid", exact=True).set_input_files(
        {"name": "e2e.txt", "mimeType": "text/plain", "buffer": b"end-to-end"}
    )
    owner.get_by_role("button", name="Alusta allkirjade kogumist").click()

    expect(owner).to_have_url(re.compile(r"/o/[\w-]+/$"))
    expect(owner.get_by_role("status").first).to_contain_text("Kogumine on loodud")
    assert_accessible(owner)
    signer_url = owner.get_by_label("Saada see link allkirjastajatele:").input_value()

    signer = browser.new_page(locale="ru-RU")  # separate context: no owner session
    with signer.expect_websocket(lambda socket: "/ws/d/" in socket.url):
        signer.goto(signer_url)
    expect(signer.get_by_role("heading", name="Подписи")).to_be_visible()
    assert "/o/" not in signer.content()
    expect(signer.get_by_role("link", name="e2e.txt")).to_be_visible()
    assert_accessible(signer)

    signer.get_by_role("button", name="Подписать", exact=True).click()  # no Web eID in headless Chrome
    expect(signer.locator("#sign-status")).to_contain_text("Web eID")

    signer.get_by_label("Язык").select_option("en")
    signer.get_by_role("button", name="Сменить язык").click()
    expect(signer.get_by_role("heading", name="Signatures")).to_be_visible()

    owner.get_by_label("Jah, kustuta dokumendid ja kõik allkirjad").check()
    owner.get_by_role("button", name="Kustuta kogumine").click()
    expect(owner.get_by_role("status").first).to_contain_text("kustutati")
    gone = signer.goto(signer_url)
    assert gone is not None
    assert gone.status == 404
