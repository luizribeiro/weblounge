"""Check, at a phone's width and a desktop's, signed out and in, that in
weblounge's Mac app, which says so in its User-Agent, the header stretches
across the window as a strip to drag it by, keeps every control clear of
the window's traffic lights and leaves the page laid out as in a browser,
and that only what members type or copy can be selected; and that browsers
get no such strip, and select anything. Saves screenshots in SCREENS."""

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
PAGES = {
    "signin": "/signin",
    "rules": "/rules",
    "certificate": "/help/apps/weechat/certificate",
    "help": "/help/make-a-bot",
}
INTERFACE = {
    "signin": ["h1", "label", ".brand", "button[type=submit]", ".site-footer a"],
    "rules": [".brand", ".site-footer a"],
    "certificate": ["h1", ".steps h2", ".tabs a", ".session-nick", ".session button", ".copy-button"],
    "help": ["h1", ".help-crumbs a", ".help-aside h2"],
}
COPYABLE = {
    "signin": ["#nick", "#password"],
    "rules": [".prose h1", ".rules li"],
    "certificate": ["pre code", "figcaption code", ".steps p", ".steps p code"],
    "help": [".help-article .lede", ".help-article li"],
}
# user-select isn't inherited, but auto takes after the nearest ancestor's.
SELECTION = """element => {
    for (let at = element; at; at = at.parentElement) {
        const value = getComputedStyle(at).userSelect;
        if (value !== "auto") return value;
    }
    return "auto";
}"""


def overlaps(box, other):
    return (
        box["x"] < other["x"] + other["width"]
        and other["x"] < box["x"] + box["width"]
        and box["y"] < other["y"] + other["height"]
        and other["y"] < box["y"] + box["height"]
    )


def selection(page, name):
    """How each of name's interface and copyable elements can be selected."""

    def of(selectors):
        return {selector: page.locator(selector).first.evaluate(SELECTION) for selector in selectors}

    return of(INTERFACE[name]), of(COPYABLE[name])


def check_browser(page, name, width):
    expect(page.locator(DRAG_REGION)).to_have_count(0)
    assert page.evaluate("document.documentElement.className") == "", width
    brand, main = page.locator(".brand").bounding_box(), page.locator("main").bounding_box()
    assert brand["x"] == main["x"], f"the header and the page don't line up at {width}px"
    interface, copyable = selection(page, name)
    assert "none" not in {**interface, **copyable}.values(), f"{name} has unselectable text at {width}px"


def check_app(page, name, width):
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
    interface, copyable = selection(page, name)
    assert set(interface.values()) == {"none"}, f"{name}'s interface is selectable at {width}px: {interface}"
    assert set(copyable.values()) == {"text"}, f"{name}'s values can't be selected at {width}px: {copyable}"


def visit(page, name, check, mode):
    """Checks page at each width, and answers where its main column lay."""
    columns = {}
    for width_name, width in WIDTHS.items():
        page.set_viewport_size({"width": width, "height": 800})
        page.goto(f"{MEMBERS}{PAGES[name]}")
        assert fits(page), f"{name} overflows at {width}px"
        check(page, name, width)
        columns[width] = page.locator("main").bounding_box()
        if mode == "app":
            for scheme in ["light", "dark"]:
                page.emulate_media(color_scheme=scheme)
                page.screenshot(path=f"{SCREENS}/mac-app-{name}-{width_name}-{scheme}.png", full_page=True)
    return columns


def columns_in(mode, nick, password):
    user_agent, check = {"browser": (None, check_browser), "app": (APP, check_app)}[mode]
    with browsing(user_agent=user_agent) as page:
        columns = {name: visit(page, name, check, mode) for name in ["signin", "rules"]}
        sign_in(page, nick, password)
        for name in ["certificate", "help"]:
            columns[name] = visit(page, name, check, mode)
    return columns


def main():
    nick, password = sys.argv[1:]
    os.makedirs(SCREENS, exist_ok=True)
    in_browser = columns_in("browser", nick, password)
    in_app = columns_in("app", nick, password)
    assert in_app == in_browser, f"the app moves the page: {in_app} != {in_browser}"
    print("in the Mac app, pages drag the window, clear the traffic lights and select only values")


if __name__ == "__main__":
    main()
