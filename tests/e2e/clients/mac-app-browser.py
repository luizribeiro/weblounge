"""Check, at a phone's width and a desktop's, signed out and in, that in
weblounge's Mac app, which says so in its User-Agent, the header stretches
across the window as a strip to drag it by, keeps every control clear of
the window's traffic lights and leaves the page laid out as in a browser,
and that browsers get no such strip. Saves screenshots in SCREENS."""

import os
import sys

from playwright.sync_api import expect

from browser import MEMBERS, SCREENS, WIDTHS, browsing, fits, sign_in

APP = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) weblounge-macos-app/0.4.0"
)
TRAFFIC_LIGHTS = {"x": 0, "y": 0, "width": 84, "height": 48}
CONTROLS = "a, button, input, select, textarea, summary, [tabindex]"
DRAG_REGION = "[data-tauri-drag-region]"


def overlaps(box, other):
    return (
        box["x"] < other["x"] + other["width"]
        and other["x"] < box["x"] + box["width"]
        and box["y"] < other["y"] + other["height"]
        and other["y"] < box["y"] + box["height"]
    )


def check_browser(page, width):
    expect(page.locator(DRAG_REGION)).to_have_count(0)
    assert page.evaluate("document.documentElement.className") == "", width
    brand, main = page.locator(".brand").bounding_box(), page.locator("main").bounding_box()
    assert brand["x"] == main["x"], f"the header and the page don't line up at {width}px"


def check_app(page, width):
    strip = page.locator(DRAG_REGION)
    expect(strip).to_have_count(1)
    expect(strip).to_have_attribute("data-tauri-drag-region", "deep")
    box = strip.bounding_box()
    window = page.evaluate("document.documentElement.clientWidth")
    assert (box["x"], box["y"], box["width"]) == (0, 0, window), f"the strip isn't full-width at {width}px: {box}"
    assert box["height"] >= 48, f"the strip is too short at {width}px: {box}"
    expect(page.get_by_role("link", name="weblounge.org")).to_be_visible()
    for control in page.locator(CONTROLS).all():
        control_box = control.bounding_box()
        if control_box and overlaps(control_box, TRAFFIC_LIGHTS):
            raise AssertionError(f"{control.evaluate('e => e.outerHTML')} is under the traffic lights at {width}px")


def visit(page, name, path, check, mode):
    """Checks page at each width, and answers where its main column lay."""
    columns = {}
    for width_name, width in WIDTHS.items():
        page.set_viewport_size({"width": width, "height": 800})
        page.goto(f"{MEMBERS}{path}")
        assert fits(page), f"{name} overflows at {width}px"
        check(page, width)
        columns[width] = page.locator("main").bounding_box()
        if mode == "app":
            for scheme in ["light", "dark"]:
                page.emulate_media(color_scheme=scheme)
                page.screenshot(path=f"{SCREENS}/mac-app-{name}-{width_name}-{scheme}.png", full_page=True)
    return columns


def columns_in(mode, nick, password):
    user_agent, check = {"browser": (None, check_browser), "app": (APP, check_app)}[mode]
    with browsing(user_agent=user_agent) as page:
        columns = {"signin": visit(page, "signin", "/signin", check, mode)}
        sign_in(page, nick, password)
        certificate = "/help/apps/weechat/certificate"
        columns["certificate"] = visit(page, "certificate", certificate, check, mode)
    return columns


def main():
    nick, password = sys.argv[1:]
    os.makedirs(SCREENS, exist_ok=True)
    in_browser = columns_in("browser", nick, password)
    in_app = columns_in("app", nick, password)
    assert in_app == in_browser, f"the app moves the page: {in_app} != {in_browser}"
    print("the Mac app's pages have a strip to drag the window by, clear of the traffic lights")


if __name__ == "__main__":
    main()
