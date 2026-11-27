"""The visible browser pass: one long-lived Chrome that commands connect to.

``lodging.py browser start`` opens Chrome on a dedicated saved profile with a
debugging port. ``lodging.py browse <url>`` connects to it, loads the page in a
new tab, and reads the text with slow pacing. On a challenge page the command
exits with status 3 and leaves the tab open, so the user can solve it in the
window and the agent can retry. Exactly one agent runs the browser pass, so a
second concurrent ``browse`` is refused.

Form rule: a script may enter the trip dates and guest counts in a listing's
availability box and press search or check availability, to see a dated price.
It never touches booking, hold, inquiry, contact, or login forms, and never
enters personal details. `safe_click` enforces the label half of that rule.
"""

import http.client
import json
import os
import platform
import re
import shutil
import subprocess
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from lodging_finder.locking import file_lock
from lodging_finder.net import default_cache_dir, looks_like_challenge
from lodging_finder.render import BrowserUnavailable, load_playwright

PORT_ENV = "LODGING_FINDER_CDP_PORT"
CHROME_ENV = "LODGING_FINDER_CHROME"
DEFAULT_PORT = 9333
BROWSE_GAP_SECONDS = 8.0
START_TIMEOUT_SECONDS = 20.0
NAVIGATION_TIMEOUT_MS = 45_000
CHALLENGE_EXIT = 3
FORBIDDEN_CONTROL = re.compile(
    r"\b(book|reserve|request to book|inquir|enquir|contact|message|send|log ?in|sign ?in|"
    r"sign ?up|register|pay|payment|checkout|check out|hold|apply|submit)\b",
    re.IGNORECASE,
)
ALLOWED_CONTROL = re.compile(
    r"\b(check availability|show prices?|search|update|apply dates|view prices?|get quote|"
    r"see prices?|done|close|accept cookies?|accept all|ok)\b",
    re.IGNORECASE,
)


class ChallengeShown(RuntimeError):
    """A page showed a challenge; the tab was left open for the user."""


@dataclass(frozen=True)
class BrowseResult:
    """What one browse wrote."""

    folder: Path
    status: int | None
    title: str
    final_url: str
    text_chars: int


def cdp_port() -> int:
    """Return the debugging port, from the environment or the default."""
    return int(os.environ.get(PORT_ENV, DEFAULT_PORT))


def profile_dir() -> Path:
    """Return the dedicated Chrome profile folder, kept between runs."""
    return default_cache_dir() / "chrome-profile"


def find_chrome() -> Path | None:
    """Locate the installed Chrome.

    Returns
    -------
    Path or None
        The ``LODGING_FINDER_CHROME`` override when set, otherwise a Chrome in
        the usual place for the platform, otherwise None.
    """
    override = os.environ.get(CHROME_ENV)
    if override:
        return Path(override).expanduser()
    system = platform.system()
    candidates: list[str] = []
    if system == "Darwin":
        candidates = ["/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"]
    elif system == "Windows":
        for root in (os.environ.get("PROGRAMFILES"), os.environ.get("PROGRAMFILES(X86)")):
            if root:
                candidates.append(str(Path(root) / "Google/Chrome/Application/chrome.exe"))
    for path in candidates:
        if Path(path).is_file():
            return Path(path)
    for name in ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "chrome"):
        found = shutil.which(name)
        if found:
            return Path(found)
    return None


def is_running(port: int | None = None) -> bool:
    """Return whether the long-lived Chrome answers on its debugging port."""
    connection = http.client.HTTPConnection("127.0.0.1", port or cdp_port(), timeout=1.5)
    try:
        connection.request("GET", "/json/version")
        return connection.getresponse().status == 200
    except (OSError, http.client.HTTPException):
        return False
    finally:
        connection.close()


def start_browser(
    *,
    launcher: Callable[[list[str]], object] | None = None,
    wait: Callable[[], bool] | None = None,
) -> int:
    """Open the long-lived Chrome unless it is already running.

    Parameters
    ----------
    launcher : callable, optional
        Receives the command and starts the process. Defaults to a detached
        subprocess.
    wait : callable, optional
        Returns True once the debugging port answers. Defaults to polling.

    Returns
    -------
    int
        The debugging port.

    Raises
    ------
    BrowserUnavailable
        If Chrome cannot be found or does not open its port in time.
    """
    port = cdp_port()
    if is_running(port):
        return port
    chrome = find_chrome()
    if chrome is None or not chrome.exists():
        raise BrowserUnavailable(
            "Google Chrome was not found. Install it, set LODGING_FINDER_CHROME to its "
            "path, or open the pages in your own browser and paste what they show"
        )
    command = [
        str(chrome),
        f"--remote-debugging-port={port}",
        f"--user-data-dir={profile_dir()}",
        "--no-first-run",
        "--no-default-browser-check",
        "about:blank",
    ]
    profile_dir().mkdir(parents=True, exist_ok=True)
    if launcher is None:
        subprocess.Popen(
            command,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
    else:
        launcher(command)
    ready = wait or (lambda: is_running(port))
    deadline = time.monotonic() + START_TIMEOUT_SECONDS
    while time.monotonic() < deadline:
        if ready():
            return port
        time.sleep(0.5)
    raise BrowserUnavailable(f"Chrome did not open its debugging port {port} in time")


def is_forbidden_control(label: str) -> bool:
    """Return whether a button or link label belongs to a form the browser must not touch.

    Parameters
    ----------
    label : str
        Visible text or accessible name of a control.

    Returns
    -------
    bool
        True for booking, hold, inquiry, contact, login, and payment controls.
        A label that only names an availability or price search is allowed
        even when it also contains a general word such as ``search``.
    """
    if ALLOWED_CONTROL.search(label) and not re.search(
        r"\b(book|reserve|inquir|enquir|contact|log ?in|sign ?in|pay|checkout)\b",
        label,
        re.IGNORECASE,
    ):
        return False
    return bool(FORBIDDEN_CONTROL.search(label))


def safe_click(page: Any, name: str, timeout_ms: int = 10_000) -> None:
    """Click a button or link by its name unless the form rule forbids it.

    Parameters
    ----------
    page : Page
        A Playwright page.
    name : str
        Visible name of the control.
    timeout_ms : int, optional
        How long to wait for the control.

    Raises
    ------
    PermissionError
        If the name belongs to a booking, hold, inquiry, contact, login, or
        payment control.
    """
    if is_forbidden_control(name):
        raise PermissionError(f"refusing to click {name!r}: the browser never touches that form")
    page.get_by_role("button", name=name).or_(page.get_by_role("link", name=name)).first.click(
        timeout=timeout_ms
    )


def evaluate_challenge(status: int | None, title: str, text: str) -> bool:
    """Return whether a loaded page is a challenge or block page."""
    return looks_like_challenge(status or 200, f"{title}\n{text}")


@contextmanager
def session(*, gap_state: Path | None = None) -> Iterator[Any]:
    """Connect to the long-lived Chrome and yield a new tab for a script.

    Parameters
    ----------
    gap_state : path-like, optional
        File that records the last browse time, so scripts and commands keep
        the slow pacing together. Defaults to the cache folder.

    Yields
    ------
    Page
        A new tab. It is closed on exit unless the script raised, so a challenge
        stays visible.

    Raises
    ------
    BrowserUnavailable
        If Playwright is missing or Chrome is not running.
    """
    sync_api = load_playwright()
    port = cdp_port()
    if not is_running(port):
        raise BrowserUnavailable(
            "the visible browser is not running; run `lodging.py browser start` first"
        )
    state = gap_state or default_cache_dir() / "browse-last.json"
    try:
        with file_lock(default_cache_dir() / "browse.lock", timeout=1.0):
            _pace(state)
            with sync_api.sync_playwright() as playwright:
                browser = playwright.chromium.connect_over_cdp(f"http://127.0.0.1:{port}")
                context = browser.contexts[0] if browser.contexts else browser.new_context()
                page = context.new_page()
                yield page
                page.close()
    except TimeoutError as err:
        raise BrowserUnavailable(
            "another browse is running; exactly one agent runs the browser pass"
        ) from err


def _pace(state: Path) -> None:
    state.parent.mkdir(parents=True, exist_ok=True)
    last = 0.0
    try:
        last = float(json.loads(state.read_text(encoding="utf-8")).get("at", 0.0))
    except (OSError, ValueError):
        pass
    wait = last + BROWSE_GAP_SECONDS - time.time()
    if wait > 0:
        time.sleep(wait)
    state.write_text(json.dumps({"at": time.time()}), encoding="utf-8")


def browse(url: str, out_dir: Path, *, wait_seconds: float = 3.0) -> BrowseResult:
    """Read one page in the visible browser and write a snapshot.

    Parameters
    ----------
    url : str
        Page to load.
    out_dir : path-like
        Folder for ``page.txt``, ``page.html`` and ``meta.json``.
    wait_seconds : float, optional
        Extra time for the page to settle.

    Returns
    -------
    BrowseResult
        Summary of the snapshot.

    Raises
    ------
    ChallengeShown
        If the page is a challenge. The tab stays open for the user to solve.
    BrowserUnavailable
        If Playwright or Chrome is missing.
    """
    out_dir.mkdir(parents=True, exist_ok=True)
    with session() as page:
        response = page.goto(url, wait_until="domcontentloaded", timeout=NAVIGATION_TIMEOUT_MS)
        page.wait_for_timeout(int(wait_seconds * 1000))
        status = response.status if response else None
        title = page.title()
        text = page.evaluate("document.body ? document.body.innerText : ''")
        if evaluate_challenge(status, title, text):
            raise ChallengeShown(
                f"challenge on {url}: solve it in the open Chrome window, then retry"
            )
        (out_dir / "page.html").write_text(page.content(), encoding="utf-8")
        (out_dir / "page.txt").write_text(text, encoding="utf-8")
        final_url = page.url
    meta = {
        "requested_url": url,
        "final_url": final_url,
        "title": title,
        "http_status": status,
        "fetched_at": datetime.now(tz=UTC).isoformat(),
        "text_chars": len(text),
        "method": "visible browser",
    }
    (out_dir / "meta.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    return BrowseResult(out_dir, status, title, final_url, len(text))


def add_to_checklist(root: Path, url: str, reason: str) -> Path:
    """Append a URL to the trip's browser checklist.

    Used when Playwright or Chrome is missing, so the user can open each page
    and paste what it shows.

    Parameters
    ----------
    root : path-like
        Trip project folder.
    url : str
        Page that needs reading.
    reason : str
        Why the browser pass could not read it.

    Returns
    -------
    Path
        The checklist file.
    """
    path = root / "queue" / "browser-checklist.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    existing = path.read_text(encoding="utf-8") if path.is_file() else "# Pages to open by hand\n\n"
    line = f"- [ ] {url} ({reason})\n"
    if line not in existing:
        path.write_text(existing + line, encoding="utf-8")
    return path


def stop_message() -> str:
    """Return how to close the long-lived browser."""
    return (
        f"Close the Chrome window to end the browser pass; the profile in {profile_dir()} "
        "keeps its sign-ins for the next run"
    )
