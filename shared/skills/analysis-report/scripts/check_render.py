"""Check a built analysis-report HTML page in headless Chrome.

Runs three views on temporary instrumented copies of the page: dark theme at
desktop width, light theme at desktop width, and a narrow phone-width layout
constrained via ``.page { max-width: ... }`` (avoiding headless Chrome's
minimum window width floor and ``file://`` cross-origin iframe limits). Reports
JavaScript console errors, horizontal overflow, canvas dimensions, and hover
point counts, and optionally writes screenshots.

Uses only the Python standard library plus a local Chrome or Chromium binary.
"""

from __future__ import annotations

import argparse
import html as html_lib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

CHROME_CANDIDATES = (
    "google-chrome",
    "chromium",
    "chromium-browser",
    "chrome",
)
MACOS_CHROME_PATHS = (
    Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"),
    Path("/Applications/Chromium.app/Contents/MacOS/Chromium"),
    Path("/Applications/Brave Browser.app/Contents/MacOS/Brave Browser"),
)
REPORT_RE = re.compile(r'<pre id="__RENDER_REPORT__">(.*?)</pre>', re.DOTALL)
HTML_TAG_RE = re.compile(r"<html\b([^>]*)>", re.IGNORECASE)

ERROR_COLLECTOR = """<script>
window.__renderErrors = [];
window.onerror = (m, u, l) => {
  window.__renderErrors.push(String(m) + (l ? ' @' + l : ''));
};
window.addEventListener('unhandledrejection', e => {
  window.__renderErrors.push('rejection: ' + String(e.reason));
});
</script>"""

REPORT_EMITTER = """<script>
window.addEventListener('load', () => setTimeout(() => {
  const page = document.querySelector('.page') || document.documentElement;
  const canvases = Array.from(document.querySelectorAll('canvas')).map(c => ({
    id: c.id || '', width: c.width, height: c.height, pts: (c._pts || []).length
  }));
  const report = {
    errors: window.__renderErrors || [],
    scrollWidth: Math.ceil(page.scrollWidth),
    clientWidth: Math.ceil(page.clientWidth),
    docScrollWidth: Math.ceil(document.documentElement.scrollWidth),
    innerWidth: Math.ceil(window.innerWidth),
    canvases: canvases
  };
  const pre = document.createElement('pre');
  pre.id = '__RENDER_REPORT__';
  pre.textContent = JSON.stringify(report);
  document.body.appendChild(pre);
}, 400));
</script>"""


@dataclass(frozen=True)
class ViewSpec:
    """One browser check configuration."""

    label: str
    theme: str
    window_size: str
    narrow_width: int | None = None


def find_chrome(explicit: Path | None = None) -> Path | None:
    """Locate a Chrome or Chromium executable.

    Parameters
    ----------
    explicit : path-like, optional
        User-supplied executable path. Checked first when provided.

    Returns
    -------
    Path or None
        Resolved executable path, or ``None`` when no binary is found.
    """
    if explicit is not None:
        return explicit if explicit.is_file() else None
    env_chrome = os.environ.get("CHROME")
    if env_chrome:
        candidate = Path(env_chrome)
        if candidate.is_file():
            return candidate
    for binary in CHROME_CANDIDATES:
        found = shutil.which(binary)
        if found:
            return Path(found)
    for app_path in MACOS_CHROME_PATHS:
        if app_path.is_file():
            return app_path
    return None


def _pin_theme(page_html: str, theme: str) -> str:
    """Apply ``data-theme`` on the root ``<html>`` tag."""

    def repl(match: re.Match[str]) -> str:
        attrs = re.sub(r'\s*data-theme="[^"]*"', "", match.group(1))
        return f'<html{attrs} data-theme="{theme}">'

    if HTML_TAG_RE.search(page_html):
        return HTML_TAG_RE.sub(repl, page_html, count=1)
    return page_html


def instrument_html(
    page_html: str,
    theme: str,
    narrow_width: int | None = None,
    include_report: bool = True,
) -> str:
    """Return a scratch HTML copy with theme, optional narrow CSS, and error hooks.

    Parameters
    ----------
    page_html : str
        Original built page HTML.
    theme : str
        Theme token applied to ``<html>`` (``"dark"`` or ``"light"``).
    narrow_width : int, optional
        When provided, constrains ``.page`` to this pixel width.
    include_report : bool, optional
        When True (default), injects the console error collector and DOM report.

    Returns
    -------
    str
        The modified HTML ready for headless Chrome.
    """
    out = _pin_theme(page_html, theme)
    head_bits: list[str] = []
    if include_report:
        head_bits.append(ERROR_COLLECTOR)
    if narrow_width is not None:
        head_bits.append(
            f"<style>.page{{max-width:{narrow_width}px!important;margin:0!important;}}</style>"
        )
    injection = "\n".join(head_bits)
    if injection:
        if "<head>" in out:
            out = out.replace("<head>", f"<head>\n{injection}", 1)
        else:
            out = f"{injection}\n{out}"
    if include_report:
        if "</body>" in out:
            out = out.replace("</body>", f"{REPORT_EMITTER}\n</body>", 1)
        else:
            out = f"{out}\n{REPORT_EMITTER}"
    return out


def parse_report(dumped_dom: str) -> dict[str, Any]:
    """Extract the JSON render report emitted into the dumped DOM.

    Raises
    ------
    ValueError
        If the report marker is missing or contains invalid JSON.
    """
    match = REPORT_RE.search(dumped_dom)
    if match is None:
        raise ValueError("render report marker not found in dumped DOM")
    return json.loads(html_lib.unescape(match.group(1)))


def evaluate_report(view: ViewSpec, report: dict[str, Any]) -> list[str]:
    """Return error strings for one view's render report (empty when clean)."""
    failures: list[str] = []
    for err in report.get("errors", []):
        failures.append(f"{view.label}: JS error: {err}")
    scroll_w = int(report.get("scrollWidth", 0))
    client_w = int(report.get("clientWidth", 0))
    if scroll_w > client_w:
        failures.append(
            f"{view.label}: horizontal overflow in .page "
            f"(scrollWidth={scroll_w} > clientWidth={client_w})"
        )
    if view.narrow_width is None:
        doc_w = int(report.get("docScrollWidth", 0))
        inner_w = int(report.get("innerWidth", 0))
        if doc_w > inner_w:
            failures.append(
                f"{view.label}: document overflow (scrollWidth={doc_w} > innerWidth={inner_w})"
            )
    for canvas in report.get("canvases", []):
        if int(canvas.get("width", 0)) <= 0 or int(canvas.get("height", 0)) <= 0:
            failures.append(
                f"{view.label}: canvas '{canvas.get('id', '')}' has zero drawn dimensions"
            )
    return failures


def _run_chrome(
    chrome: Path,
    html_path: Path,
    window_size: str,
    timeout: int,
    screenshot_path: Path | None = None,
) -> subprocess.CompletedProcess[str]:
    """Invoke headless Chrome for DOM dump or screenshot capture."""
    cmd = [
        str(chrome),
        "--headless=new",
        "--disable-gpu",
        "--no-first-run",
        f"--window-size={window_size}",
        "--virtual-time-budget=3000",
    ]
    if screenshot_path is not None:
        cmd.append(f"--screenshot={screenshot_path}")
    else:
        cmd.append("--dump-dom")
    cmd.append(html_path.resolve().as_uri())
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, check=False)


def main(argv: list[str] | None = None) -> int:
    """Run headless Chrome render checks and return the process exit status."""
    parser = argparse.ArgumentParser(
        description="Check an analysis-report HTML page across dark, light, and narrow views."
    )
    parser.add_argument("page", type=Path, help="the built HTML page to check")
    parser.add_argument("--chrome", type=Path, help="path to Chrome or Chromium binary")
    parser.add_argument(
        "--screenshots", type=Path, help="directory to write dark, light, and narrow PNGs"
    )
    parser.add_argument(
        "--narrow-width", type=int, default=360, help="phone width in px for narrow check"
    )
    parser.add_argument("--timeout", type=int, default=20, help="seconds per Chrome run")
    args = parser.parse_args(argv)

    chrome = find_chrome(args.chrome)
    if chrome is None:
        print("error: Chrome or Chromium not found; pass --chrome PATH", file=sys.stderr)
        return 2

    page_html = args.page.read_text(encoding="utf-8")
    views = (
        ViewSpec("dark", "dark", "900,1400"),
        ViewSpec("light", "light", "900,1400"),
        ViewSpec("narrow", "dark", "600,1400", narrow_width=args.narrow_width),
    )
    if args.screenshots is not None:
        args.screenshots.mkdir(parents=True, exist_ok=True)

    all_failures: list[str] = []
    with tempfile.TemporaryDirectory(prefix="check-render-") as tmp:
        tmp_dir = Path(tmp)
        for view in views:
            scratch = tmp_dir / f"{view.label}.html"
            scratch.write_text(
                instrument_html(page_html, view.theme, view.narrow_width, include_report=True),
                encoding="utf-8",
            )
            proc = _run_chrome(chrome, scratch, view.window_size, args.timeout)
            if proc.returncode != 0:
                all_failures.append(f"{view.label}: Chrome exited with status {proc.returncode}")
                continue
            try:
                report = parse_report(proc.stdout)
            except ValueError as err:
                all_failures.append(f"{view.label}: {err}")
                continue
            failures = evaluate_report(view, report)
            all_failures.extend(failures)
            canvases = report.get("canvases", [])
            pts_summary = ", ".join(f"{c['id'] or '?'}:{c['pts']}pts" for c in canvases) or "none"
            status = "FAIL" if failures else "OK"
            print(
                f"{view.label}: {status} "
                f"(page={report['scrollWidth']}/{report['clientWidth']}px, "
                f"errors={len(report['errors'])}, canvases=[{pts_summary}])"
            )

            if args.screenshots is not None:
                shot_html = tmp_dir / f"{view.label}-shot.html"
                shot_html.write_text(
                    instrument_html(page_html, view.theme, view.narrow_width, include_report=False),
                    encoding="utf-8",
                )
                shot_size = "420,2400" if view.narrow_width is not None else "900,4000"
                shot_path = args.screenshots / f"{view.label}.png"
                _run_chrome(chrome, shot_html, shot_size, args.timeout, screenshot_path=shot_path)

    for failure in all_failures:
        print(f"error: {failure}", file=sys.stderr)
    return 1 if all_failures else 0


if __name__ == "__main__":
    sys.exit(main())
