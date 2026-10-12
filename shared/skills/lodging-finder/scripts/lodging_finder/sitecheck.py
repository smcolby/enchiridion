"""Check the built report: static structure, and layout at phone and desktop widths.

Layout checks run in hidden Chrome through Playwright. Without Playwright or
Chrome, the static checks still run and say that layout was not tested.
"""

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from lodging_finder.render import BrowserUnavailable, load_playwright

PHONE_WIDTH = 390
DESKTOP_WIDTH = 1280
WIDTHS = (PHONE_WIDTH, DESKTOP_WIDTH)
MAX_BYTES = 16_000_000
MAX_TAGS = 8

_MEASURE = """
() => {
  const visible = (el) => el.offsetParent !== null || el.getClientRects().length > 0;
  const clipped = [];
  const sel = ".tag .k, .tag .v, .tag .d, .pricebox .big, .pill, h3, .chip, .group";
  for (const el of document.querySelectorAll(sel)) {
    if (!visible(el)) continue;
    const style = getComputedStyle(el);
    const hides = style.overflow !== "visible" || style.webkitLineClamp !== "none";
    if (!hides) continue;
    if (el.scrollHeight > el.clientHeight + 1 || el.scrollWidth > el.clientWidth + 1) {
      clipped.push((el.className || el.tagName) + ": " + el.textContent.trim().slice(0, 60));
    }
  }
  const heights = [];
  for (const grid of document.querySelectorAll(".tags")) {
    const boxes = [...grid.querySelectorAll(".tag")];
    const hs = boxes.map((t) => Math.round(t.getBoundingClientRect().height));
    if (hs.length) heights.push([Math.min(...hs), Math.max(...hs)]);
  }
  return {
    scrollWidth: document.documentElement.scrollWidth,
    innerWidth: window.innerWidth,
    clipped: clipped.slice(0, 12),
    heights,
    cards: document.querySelectorAll(".card").length,
    tagCounts: [...document.querySelectorAll(".card .tags")].map((g) => g.children.length),
  };
}
"""


@dataclass
class SiteReport:
    """Problems found in a built report."""

    problems: list[str] = field(default_factory=list)
    layout_tested: bool = False
    widths: tuple[int, ...] = ()

    @property
    def ok(self) -> bool:
        """Whether no problem was found."""
        return not self.problems


def _data(html: str) -> dict[str, Any] | None:
    match = re.search(r'<script type="application/json" id="data">(.*?)</script>', html, re.DOTALL)
    if not match:
        return None
    try:
        return json.loads(match.group(1).replace("<\\/", "</"))
    except json.JSONDecodeError:
        return None


def static_checks(html: str) -> list[str]:
    """Check a report's structure without a browser.

    Parameters
    ----------
    html : str
        The built report.

    Returns
    -------
    list of str
        One entry per problem: size, character set, title, data, tag grid
        consistency, and remote resources.
    """
    problems: list[str] = []
    if len(html.encode("utf-8")) > MAX_BYTES:
        problems.append("report is larger than 16 MB")
    if not html.lstrip().lower().startswith("<!doctype html>"):
        problems.append("missing doctype")
    if not re.search(r'<meta charset="utf-8"', html, re.IGNORECASE):
        problems.append("character set is not declared")
    if not re.search(r"<title>[^<]+</title>", html):
        problems.append("missing title")
    if not re.search(r'<html[^>]+lang="[^"]+"', html):
        problems.append("missing language")
    if not re.search(r'name="viewport"', html):
        problems.append("missing viewport")

    data = _data(html)
    if data is None:
        problems.append("report data is missing or not valid JSON")
        return problems
    for key in ("meta", "strings", "cards", "picks", "ruled_out"):
        if key not in data:
            problems.append(f"report data has no {key!r}")
    cards = data.get("cards", [])
    orders = {tuple(tag["id"] for tag in card.get("tags", [])) for card in cards}
    if len(orders) > 1:
        problems.append("cards do not share one tag order")
    if any(len(order) > MAX_TAGS for order in orders):
        problems.append(f"a card has more than {MAX_TAGS} tags")
    for card in cards:
        for photo in card.get("photos", []):
            if photo.startswith("http"):
                problems.append(f"{card.get('slug')}: photo is a remote URL, not embedded")
                break
    if re.search(r'<(?:link|script)[^>]+(?:href|src)="https?://', html):
        problems.append("report loads a remote stylesheet or script")
    return problems


def layout_checks(path: Path, widths: tuple[int, ...] = WIDTHS) -> list[str]:
    """Test the report's layout in hidden Chrome at each width.

    Parameters
    ----------
    path : path-like
        The built report.
    widths : tuple of int, optional
        Viewport widths in pixels. Defaults to a phone and a desktop.

    Returns
    -------
    list of str
        Script errors, sideways scrolling, tag boxes of unequal height, and
        clipped text, each tagged with the width.

    Raises
    ------
    BrowserUnavailable
        If Playwright or Chrome cannot be started.
    """
    sync_api = load_playwright()
    problems: list[str] = []
    with sync_api.sync_playwright() as playwright:
        try:
            browser = playwright.chromium.launch(channel="chrome", headless=True)
        except sync_api.Error as err:
            raise BrowserUnavailable(f"could not start Chrome: {str(err).splitlines()[0]}") from err
        for width in widths:
            page = browser.new_page(viewport={"width": width, "height": 900})
            errors: list[str] = []
            page.on("pageerror", lambda err, sink=errors: sink.append(str(err)))
            page.on(
                "console",
                lambda msg, sink=errors: sink.append(msg.text) if msg.type == "error" else None,
            )
            page.goto(path.resolve().as_uri(), wait_until="load")
            page.wait_for_timeout(300)
            measured = page.evaluate(_MEASURE)
            page.close()
            label = f"{width}px"
            problems.extend(f"{label}: script error: {error}" for error in errors)
            if measured["scrollWidth"] > measured["innerWidth"] + 1:
                wide, narrow = measured["scrollWidth"], measured["innerWidth"]
                problems.append(f"{label}: page scrolls sideways ({wide} > {narrow})")
            for low, high in measured["heights"]:
                if high - low > 1:
                    problems.append(f"{label}: tag boxes differ in height ({low} to {high} px)")
                    break
            problems.extend(f"{label}: clipped text in {item}" for item in measured["clipped"])
            if len(set(measured["tagCounts"])) > 1:
                problems.append(f"{label}: cards show different numbers of tags")
        browser.close()
    return problems


def check_site(path: Path, *, layout: bool = True) -> SiteReport:
    """Run the static checks and, when possible, the layout checks.

    Parameters
    ----------
    path : path-like
        The built report.
    layout : bool, optional
        Try the browser layout checks. When Playwright or Chrome is missing the
        static checks still run and ``layout_tested`` stays False.

    Returns
    -------
    SiteReport
        Problems found and whether layout was tested.
    """
    report = SiteReport()
    report.problems.extend(static_checks(path.read_text(encoding="utf-8")))
    if layout:
        try:
            report.problems.extend(layout_checks(path))
            report.layout_tested = True
            report.widths = WIDTHS
        except BrowserUnavailable:
            report.layout_tested = False
    return report
