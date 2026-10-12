"""Render a JavaScript page in headless Chrome and snapshot it to disk.

The snapshot holds the rendered DOM, the visible text, the page metadata, and
every JSON response the page loaded, which is where most booking engines return
rates and availability. Images, fonts, media, and known tracking hosts are
blocked to keep a page light.

The browser is the installed Chrome with Playwright's default behavior. No
automation flag is hidden and no user agent is faked; a site that blocks that
goes to the visible browser pass instead.
"""

import json
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

BLOCKED_TYPES = ("image", "media", "font")
BLOCKED_HOSTS = re.compile(
    r"(doubleclick|googlesyndication|googletagmanager|googletagservices|google-analytics|"
    r"googleadservices|analytics\.google|facebook|fbcdn|hotjar|segment\.(io|com)|optimizely|"
    r"newrelic|nr-data|criteo|adsrvr|taboola|outbrain|bat\.bing|clarity\.ms|tiktok|pinterest|"
    r"snapchat|linkedin|licdn|quantserve|scorecardresearch|amazon-adsystem|adnxs|rubiconproject|"
    r"pubmatic|casalemedia|demdex|omtrdc|krxd|bluekai|rlcdn|mathtag|openx|cookielaw|onetrust|"
    r"trustarc|sentry|datadoghq|fullstory|mouseflow|crazyegg|intercom|zendesk|livechatinc|"
    r"mixpanel|amplitude|braze|klaviyo|hubspot|marketo|tealium|ensighten|qualtrics|medallia)",
    re.IGNORECASE,
)
MAX_XHR_BYTES = 2_000_000
NAVIGATION_TIMEOUT_MS = 45_000
SETTLE_TIMEOUT_MS = 20_000


class BrowserUnavailable(RuntimeError):
    """Playwright or Chrome is missing, so pages must be read another way."""


@dataclass(frozen=True)
class Snapshot:
    """What a render wrote."""

    folder: Path
    status: int | None
    title: str
    final_url: str
    text_chars: int
    xhr: int


def should_block(url: str, resource_type: str, allow_images: bool = False) -> bool:
    """Return whether a request should be aborted before it loads.

    Parameters
    ----------
    url : str
        Request URL.
    resource_type : str
        Playwright resource type such as ``image`` or ``script``.
    allow_images : bool, optional
        Load images, for runs where a photo is the goal.

    Returns
    -------
    bool
        True for heavy media and known advertising or analytics hosts.
    """
    host = urlsplit(url).hostname or ""
    if BLOCKED_HOSTS.search(host):
        return True
    return resource_type in BLOCKED_TYPES and not allow_images


def load_playwright() -> Any:
    """Import Playwright's sync API or raise ``BrowserUnavailable`` with a fallback hint."""
    try:
        from playwright import sync_api
    except ImportError as err:
        raise BrowserUnavailable(
            "Playwright is not installed. Install the lodging extra, or open the page in "
            'your own browser and save its text. Run: python -m pip install -e ".[lodging]"'
        ) from err
    return sync_api


def render(
    url: str,
    out_dir: Path,
    *,
    wait_seconds: float = 3.0,
    scroll: bool = False,
    headed: bool = False,
    allow_images: bool = False,
) -> Snapshot:
    """Load a page in Chrome and write ``page.html``, ``page.txt``, ``meta.json`` and ``xhr/``.

    Parameters
    ----------
    url : str
        Page to load.
    out_dir : path-like
        Folder for the snapshot; created when missing.
    wait_seconds : float, optional
        Extra time after the page settles, for late data calls.
    scroll : bool, optional
        Scroll down to trigger lazy-loaded sections.
    headed : bool, optional
        Show the window instead of running hidden.
    allow_images : bool, optional
        Load images.

    Returns
    -------
    Snapshot
        Summary of the files written.

    Raises
    ------
    BrowserUnavailable
        If Playwright or Chrome cannot be started.
    """
    sync_api = load_playwright()
    xhr_dir = out_dir / "xhr"
    xhr_dir.mkdir(parents=True, exist_ok=True)
    xhr_index: list[dict[str, Any]] = []

    def on_response(response: Any) -> None:
        if "json" not in response.headers.get("content-type", ""):
            return
        try:
            body = response.body()
        except sync_api.Error:
            return
        if len(body) > MAX_XHR_BYTES:
            return
        name = f"{len(xhr_index):03d}.json"
        (xhr_dir / name).write_bytes(body)
        xhr_index.append(
            {"file": name, "url": response.url, "status": response.status, "bytes": len(body)}
        )

    def gate(route: Any) -> None:
        request = route.request
        if should_block(request.url, request.resource_type, allow_images):
            route.abort()
        else:
            route.continue_()

    with sync_api.sync_playwright() as playwright:
        try:
            browser = playwright.chromium.launch(channel="chrome", headless=not headed)
        except sync_api.Error as err:
            raise BrowserUnavailable(
                f"could not start Chrome ({str(err).splitlines()[0]}); install Google Chrome "
                "or use the visible browser pass"
            ) from err
        context = browser.new_context()
        context.route("**/*", gate)
        page = context.new_page()
        page.on("response", on_response)

        status = None
        try:
            response = page.goto(url, wait_until="domcontentloaded", timeout=NAVIGATION_TIMEOUT_MS)
            status = response.status if response else None
            page.wait_for_load_state("networkidle", timeout=SETTLE_TIMEOUT_MS)
        except sync_api.Error:
            pass
        page.wait_for_timeout(int(wait_seconds * 1000))
        if scroll:
            for _ in range(12):
                page.mouse.wheel(0, 2500)
                page.wait_for_timeout(400)
            page.wait_for_timeout(1500)

        (out_dir / "page.html").write_text(page.content(), encoding="utf-8")
        text = page.evaluate("document.body ? document.body.innerText : ''")
        (out_dir / "page.txt").write_text(text, encoding="utf-8")
        title, final_url = page.title(), page.url
        browser.close()

    meta = {
        "requested_url": url,
        "final_url": final_url,
        "title": title,
        "http_status": status,
        "fetched_at": datetime.now(tz=UTC).isoformat(),
        "text_chars": len(text),
        "xhr": xhr_index,
    }
    (out_dir / "meta.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    return Snapshot(out_dir, status, title, final_url, len(text), len(xhr_index))
