"""The notebook page in Chromium, with a real kernel. Loads its libraries from their CDNs."""
import os
import threading
import time

import pytest
import uvicorn
from playwright.sync_api import expect, sync_playwright

from app import main
from tests.conftest import NOTEBOOK_ID, free_port


@pytest.fixture
def site(catalog, kernels):
    port = free_port()
    server = uvicorn.Server(uvicorn.Config(main.app, port=port, log_level="warning"))
    thread = threading.Thread(target=server.run)
    thread.start()
    while not server.started:
        assert thread.is_alive()
        time.sleep(0.05)
    yield f"http://127.0.0.1:{port}"
    server.should_exit = True
    thread.join()


@pytest.fixture
def page(site):
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel=os.environ.get("BROWSER_CHANNEL"))
        page = browser.new_page(viewport={"width": 1100, "height": 900})
        page.set_default_timeout(30000)
        errors, missing = [], []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.on("response", lambda r: missing.append(r.url) if r.status == 404 and "favicon" not in r.url else None)
        page.goto(f"{site}/notebook/{NOTEBOOK_ID}")
        page.wait_for_selector("#btn-run-all:enabled")
        page.wait_for_selector("#loading-overlay", state="hidden")
        yield page
        assert errors == [] and missing == []
        browser.close()


def run(page, cell):
    """Run a cell and return its output, once it has finished."""
    page.evaluate("n => document.querySelector(`[data-idx='${n}'] .cell-run-btn`).click()", cell)
    page.wait_for_selector(f"[data-idx='{cell}']:not(.cell-running) .cell-output > *")
    return page.locator(f"[data-idx='{cell}'] .cell-output")


def move(control, value):
    """Move a slider as a drag does: many inputs, then a change."""
    control.evaluate("""(el, value) => {
        el.value = value;
        el.dispatchEvent(new Event('input', {bubbles: true}));
        el.dispatchEvent(new Event('change', {bubbles: true}));
    }""", str(value))


def test_controls(page):
    assert page.locator("[data-idx='6'] img").evaluate("img => img.decode().then(() => img.naturalWidth)") == 1

    # interact: the output follows the slider, and rapid moves end on the last
    square = run(page, 4)
    expect(square.locator(".widget-output")).to_have_text("9")
    slider = square.locator("input[type=range]")
    for n in range(11):
        move(slider, n)
    move(slider, 7)
    expect(square.locator(".widget-output")).to_have_text("49")
    expect(square.locator("output")).to_have_text("7")

    out = run(page, 5)
    row = lambda name: out.locator(".widget-row", has=page.get_by_text(name, exact=True)).first
    now = lambda text: expect(out.locator(".output-stdout", has_text="now")).to_have_text(f"now {text}")
    expect(out.get_by_text("before it was shown")).to_be_visible()
    move(row("slider").locator("input"), 0.8)
    now("slider 0.8")
    expect(row("slider").locator("output")).to_have_text("0.80")
    move(row("log").locator("input"), 3)
    now("log 1000.0")
    move(row("span").locator("input").first, 9)  # the ends can't cross
    now("span (5, 5)")
    move(row("stop").locator("input"), 2)
    now("stop high")
    row("count").locator("input").fill("250")
    row("count").locator("input").press("Enter")
    now("count 100")
    out.get_by_label("check", exact=True).check()
    now("check True")
    row("pick").locator("select").select_option("Two")
    now("pick 2")
    row("many").locator("select").select_option(["a", "c"])
    now("many ('a', 'c')")
    out.get_by_label("y", exact=True).check()
    now("radio y")
    out.get_by_role("button", name="slow").click()
    now("modes slow")
    out.get_by_role("button", name="toggle").click()
    now("toggle True")
    expect(row("words").locator("input")).to_be_disabled()
    expect(row("words").locator("input")).to_have_value("typed")

    # A button; pictures in what it shows; prints and errors under the cell
    go = out.get_by_role("button", name="Go")
    go.click()
    expect(out.locator(".clicked")).to_have_text("clicked 1")
    assert out.locator(".widget-output img").evaluate("img => img.decode().then(() => img.naturalWidth)") == 1
    expect(out.get_by_text("outside")).to_be_visible()
    go.click()
    expect(out.locator(".clicked")).to_have_text("clicked 2")
    expect(out.get_by_text("second click").first).to_be_visible()

    out.get_by_role("button", name="Play").click()
    expect(row("follower").locator("output")).to_have_text("3")
    out.get_by_role("button", name="B", exact=True).click()
    expect(out.get_by_text("second page")).to_be_visible()
    expect(out.get_by_text("first page")).to_be_hidden()
    if os.environ.get("SCREENSHOTS"):
        out.screenshot(path=f"{os.environ['SCREENSHOTS']}/controls.png")
    page.set_viewport_size({"width": 390, "height": 800})
    assert page.evaluate("document.documentElement.scrollWidth - innerWidth") <= 0

    # Running it again starts over, and a crash turns controls off
    expect(run(page, 4).locator("output")).to_have_text("3")
    expect(run(page, 3).get_by_text("The kernel crashed")).to_be_visible()
    expect(page.locator(".output-widget:not([inert])")).to_have_count(0)
