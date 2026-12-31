"""Real browsers on the built page. Run `npm run build` in web/ first."""

import os
import re

import pytest
from playwright.sync_api import expect, sync_playwright

from conftest import free_port, start_server


@pytest.fixture(scope="module")
def browser():
    with sync_playwright() as p:
        b = p.chromium.launch(executable_path=os.environ.get("CHROMIUM_PATH"))
        yield b
        b.close()


def open_doc(browser, host, token):
    ctx = browser.new_context()
    page = ctx.new_page()
    page.goto(f"http://{host}/d/{token}")
    expect(page.get_by_role("status")).to_have_text("All changes saved")
    return ctx, page, page.get_by_label("Document text")


def test_two_people_type_at_once(browser, servers, doc):
    _, _, a = open_doc(browser, servers[0], doc["edit_token"])
    _, _, b = open_doc(browser, servers[1], doc["edit_token"])
    a.click()
    a.press_sequentially("first line\n")
    expect(b).to_have_value("first line\n")
    b.click()
    b.press("End")
    for x, y in zip("abcdefghij", "0123456789"):
        a.press_sequentially(x)
        b.press_sequentially(y)
    expect(a).to_have_value(re.compile(r"^first line\n[a-j0-9]{20}$"))
    expect(b).to_have_value(a.input_value())


def test_edits_made_while_the_server_is_down_are_merged(browser, servers, doc):
    """Stop the server, let both people write, start it again: both texts are kept on both screens."""
    port = free_port()
    server = start_server(port)
    host = f"127.0.0.1:{port}"
    _, pa, a = open_doc(browser, host, doc["edit_token"])
    _, pb, b = open_doc(browser, host, doc["edit_token"])
    a.fill("shared ")
    expect(b).to_have_value("shared ")
    server.kill()
    server.wait()
    for page, box, text in ((pa, a, "from-a"), (pb, b, "from-b")):
        expect(page.get_by_role("status")).to_contain_text("Offline")
        box.press("End")
        box.press_sequentially(text)
        expect(box).to_have_value("shared " + text)
    server = start_server(port)
    try:
        for page, box in ((pa, a), (pb, b)):
            expect(box).to_have_value(re.compile(r"^shared (from-afrom-b|from-bfrom-a)$"), timeout=15_000)
            expect(page.get_by_role("status")).to_have_text("All changes saved", timeout=15_000)
        assert a.input_value() == b.input_value()
        _, _, c = open_doc(browser, servers[0], doc["edit_token"])
        expect(c).to_have_value(a.input_value())
    finally:
        server.terminate()
        server.wait()


def test_view_only_page_cannot_type(browser, servers, doc):
    _, page, v = open_doc(browser, servers[0], doc["view_token"])
    expect(v).not_to_be_editable()
    expect(page.get_by_role("button", name="Copy editing link")).to_have_count(0)
