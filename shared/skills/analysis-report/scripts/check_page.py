"""Check an analysis-report page against the series conventions.

The checker reads one HTML page and reports problems a reader or reviewer
would otherwise catch by hand: dashes and banned words in prose, links and
hover codes that point nowhere, forward references, figures without an
accessible label or a reading guide, entity chips repeated within a
paragraph, and malformed verdicts. It uses only the standard library, so any
agent can run it.

Run it as ``python check_page.py PAGE.html``. Errors exit with status 1;
warnings print but exit 0 unless ``--strict`` is given. With
``--source content/PAGE.md``, it also warns on decimal literals in the prose
outside quotations, code, and template expressions, so a number that should
come from the results surfaces in review.
"""

from __future__ import annotations

import argparse
import re
import sys
from dataclasses import dataclass, field
from html.parser import HTMLParser
from pathlib import Path

SKIP_TAGS = {"script", "style", "code", "pre", "title"}
VOID_TAGS = {
    "area",
    "base",
    "br",
    "col",
    "embed",
    "hr",
    "img",
    "input",
    "link",
    "meta",
    "source",
    "wbr",
}
VERDICTS = {"rejected", "partial", "accepted"}
END_SECTIONS = {"reproducibility", "reference", "appendix"}

BANNED_WORDS = (
    "own",
    "never",
    "decide",
    "decides",
    "decided",
    "get",
    "gets",
    "got",
    "carry",
    "carries",
    "carried",
    "sit",
    "sits",
    "sat",
    "lack",
    "lacks",
    "lacked",
    "keep",
    "keeps",
    "kept",
    "hold",
    "holds",
    "held",
    "set",
    "sets",
    "name",
    "names",
    "named",
    "take",
    "takes",
    "took",
    "taken",
    "alone",
    "either",
    "neither",
    "both",
    "delve",
    "tapestry",
    "beacon",
    "testament",
    "symphony",
    "pivotal",
    "landscape",
    "realm",
    "seamless",
)
BANNED_RE = re.compile(r"(?<!-)\b(" + "|".join(BANNED_WORDS) + r")\b(?!-)", re.IGNORECASE)

# Allow "set" as a technical noun after a data-split qualifier
SET_NOUN_RE = re.compile(
    r"\b(test|training|train|validation|calibration|data|feature|held-out|holdout|compound|"
    r"query|reference|candidate)\s+sets?\b",
    re.IGNORECASE,
)
DASH_RE = re.compile("[\u2013\u2014]|(?<!-)--(?!-)")

# Allow a lone dash as an empty-value placeholder that a script fills in
PLACEHOLDER_RE = re.compile("\\s*[\u2013\u2014-]\\s*")

# Spans of a prose source that may contain a literal number: template expressions,
# Jinja comments, code spans, quotations, and link targets
SOURCE_EXEMPT_RE = re.compile(
    r"""
    \{\{.*?\}\} | \{%.*?%\}       # template expressions and statements
    | <#--.*?--#>                 # single-line Jinja comments
    | (`+).+?\1                   # code spans
    | "[^"]*" | \u201c[^\u201d]*\u201d  # quotations
    | \]\([^)]*\)                 # link targets
    | \{[#.][^}]*\}               # heading anchors and span classes
    """,
    re.VERBOSE,
)
DECIMAL_RE = re.compile(r"(?<![\w.])\d+\.\d+(?!\w|\.\d)")
FENCE_RE = re.compile(r"^\s*(```|~~~)")

# Sections whose roadmap sentence may link forward to later sections
ROADMAP_SECTIONS = {"s00", "s01"}


@dataclass
class Finding:
    """One problem found on the page."""

    line: int
    level: str
    message: str

    def format(self, path: str) -> str:
        """Render the finding as ``path:line: level: message``."""
        return f"{path}:{self.line}: {self.level}: {self.message}"


@dataclass
class Element:
    """An open element tracked while parsing."""

    tag: str
    attrs: dict[str, str]
    line: int
    classes: set[str] = field(default_factory=set)


@dataclass
class Panel:
    """A figure panel and the parts it contains."""

    line: int
    has_reading_guide: bool = False


class PageParser(HTMLParser):
    """Collect the page facts the checks need in one pass."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.stack: list[Element] = []
        self.ids: dict[str, int] = {}
        self.order: list[str] = []
        self.links: list[tuple[str, int, str | None]] = []
        self.eq_refs: list[tuple[str, int]] = []
        self.eq_rows: set[str] = set()
        self.sym_rows: list[tuple[list[str], int]] = []
        self.sym_uses: list[str] = []
        self.verdicts: list[tuple[set[str], int]] = []
        self.figures: list[tuple[str, dict[str, str], int]] = []
        self.panels: list[Panel] = []
        self.text: list[tuple[str, int]] = []
        self.section: str | None = None
        self.repeated_chips: list[tuple[str, int]] = []
        self._code_buffer: list[str] | None = None
        self._chip_buffer: list[str] | None = None
        self._paragraph_chips: set[str] | None = None

    # Track structure

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        """Record ids, links, references, and figure parts as elements open."""
        attr = {k: v or "" for k, v in attrs}
        line = self.getpos()[0]
        classes = set(attr.get("class", "").split())
        if "id" in attr:
            self.ids.setdefault(attr["id"], line)
            self.order.append(attr["id"])
        if tag == "h2" and "id" in attr:
            self.section = attr["id"]
        if tag == "a" and attr.get("href", "").startswith("#"):
            self.links.append((attr["href"][1:], line, self.section))
        if "data-eq" in attr:
            if tag == "tr":
                self.eq_rows.add(attr["data-eq"])
            else:
                self.eq_refs.append((attr["data-eq"], line))
        if tag == "tr" and "data-sym" in attr and not self._inside("entity-table"):
            self.sym_rows.append(([k.strip() for k in attr["data-sym"].split(",")], line))
        if "data-key" in attr:
            self.sym_uses.append(attr["data-key"])
        if "verdict" in classes:
            self.verdicts.append((classes - {"verdict"}, line))
        if "chart-panel" in classes:
            self.panels.append(Panel(line))
        if classes & {"chart-legend", "chart-caption"} and self._inside("chart-panel"):
            self.panels[-1].has_reading_guide = True
        if tag in {"p", "li"}:
            self._paragraph_chips = set()
        if "tag" in classes and self._paragraph_chips is not None:
            self._chip_buffer = []
        if tag in {"canvas", "svg", "img"}:
            self.figures.append((tag, attr, line))
        if tag == "code" and self._code_buffer is None:
            self._code_buffer = []
        if tag == "sub" and self._code_buffer is not None:
            self._code_buffer.append("_")
        if tag not in VOID_TAGS:
            self.stack.append(Element(tag, attr, line, classes))

    def handle_endtag(self, tag: str) -> None:
        """Close the most recent matching element."""
        for i in range(len(self.stack) - 1, -1, -1):
            if self.stack[i].tag == tag:
                closed = self.stack[i]
                del self.stack[i:]
                self._close_chip(closed)
                break
        if tag in {"p", "li"}:
            self._paragraph_chips = None
        if tag == "code" and self._code_buffer is not None and not self._in_tag("code"):
            if not self._inside("symtable"):
                self.sym_uses.append("".join(self._code_buffer))
            self._code_buffer = None

    def _close_chip(self, closed: Element) -> None:
        """Record a chip that repeats an earlier chip in the same paragraph."""
        if "tag" not in closed.classes or self._chip_buffer is None:
            return
        label = "".join(self._chip_buffer).strip()
        self._chip_buffer = None
        if self._paragraph_chips is None:
            return
        if label in self._paragraph_chips:
            self.repeated_chips.append((label, closed.line))
        self._paragraph_chips.add(label)

    def handle_data(self, data: str) -> None:
        """Keep prose text and code text apart."""
        if self._code_buffer is not None:
            self._code_buffer.append(data)
        if self._chip_buffer is not None:
            self._chip_buffer.append(data)
        if any(el.tag in SKIP_TAGS for el in self.stack):
            return
        if not data.strip():
            return
        self.text.append((data, self.getpos()[0]))

        # Count plain-text terms outside the symbol table as uses of their rows
        if not self._inside("symtable"):
            self.sym_uses.append(data)

    def _inside(self, cls: str) -> bool:
        return any(cls in el.classes for el in self.stack)

    def _in_tag(self, tag: str) -> bool:
        return any(el.tag == tag for el in self.stack)


def check_prose(parser: PageParser) -> list[Finding]:
    """Flag dashes, banned words, and in-section figure pointers in prose."""
    findings: list[Finding] = []
    for text, line in parser.text:
        if DASH_RE.search(text) and not PLACEHOLDER_RE.fullmatch(text):
            findings.append(Finding(line, "error", "em dash, en dash, or '--' in prose"))
        masked = SET_NOUN_RE.sub("", text)
        for word in sorted({m.group(1).lower() for m in BANNED_RE.finditer(masked)}):
            findings.append(Finding(line, "warning", f"banned word '{word}'"))
        if "(figure)" in text.lower():
            findings.append(Finding(line, "warning", "'(figure)' pointer; the figure is adjacent"))
    return findings


def check_links(parser: PageParser) -> list[Finding]:
    """Flag links to missing ids and links forward to a later section."""
    findings: list[Finding] = []
    position = {id_: i for i, id_ in enumerate(parser.order)}
    end_starts = [position[s] for s in END_SECTIONS if s in position]
    end_start = min(end_starts) if end_starts else len(parser.order)
    for target, line, section in parser.links:
        if target not in parser.ids:
            findings.append(Finding(line, "error", f"link to missing id '#{target}'"))
            continue
        if section is None or section in END_SECTIONS:
            continue

        # Allow the setup roadmap to link whole later sections
        if section in ROADMAP_SECTIONS and _is_section_id(target):
            continue
        here = position.get(section, -1)
        there = position[target]
        if there > here and there < end_start and not _same_section(parser, section, target):
            findings.append(Finding(line, "warning", f"forward reference to '#{target}'"))
    return findings


def _same_section(parser: PageParser, section: str, target: str) -> bool:
    """Return True when the target id lies inside the given h2 section."""
    order = parser.order
    start = order.index(section)
    h2_ids = [s for s in order[start + 1 :] if _is_section_id(s)]
    stop = order.index(h2_ids[0]) if h2_ids else len(order)
    return start <= order.index(target) < stop


def _is_section_id(id_: str) -> bool:
    return bool(re.fullmatch(r"s\d+[a-z]?", id_)) or id_ in END_SECTIONS


def check_references(parser: PageParser) -> list[Finding]:
    """Flag hover codes with no equation row and symbol rows nothing uses."""
    findings = [
        Finding(line, "error", f"data-eq '{eq}' has no row in the equation table")
        for eq, line in parser.eq_refs
        if eq not in parser.eq_rows
    ]
    raw_uses = " ".join(parser.sym_uses)
    stripped_uses = raw_uses.replace("²", "")
    for keys, line in parser.sym_rows:
        if not any(_token_in(key, raw_uses) or _token_in(key, stripped_uses) for key in keys):
            findings.append(Finding(line, "warning", f"symbol row '{keys[0]}' is not used"))
    return findings


def _token_in(key: str, text: str) -> bool:
    return re.search(r"(?<![A-Za-z_])" + re.escape(key) + r"(?![A-Za-z0-9_])", text) is not None


def check_figures(parser: PageParser) -> list[Finding]:
    """Flag figures without an accessible label and panels without a reading guide."""
    findings: list[Finding] = []
    for tag, attr, line in parser.figures:
        if tag == "img" and attr.get("alt"):
            continue
        if not attr.get("aria-label"):
            findings.append(Finding(line, "error", f"<{tag}> has no aria-label"))
    for panel in parser.panels:
        if not panel.has_reading_guide:
            findings.append(Finding(panel.line, "warning", "figure panel has no legend or caption"))
    return findings


def check_chips(parser: PageParser) -> list[Finding]:
    """Flag an entity chip repeated within one paragraph."""
    return [
        Finding(
            line, "warning", f"chip '{label}' repeated in one paragraph; chip first mention only"
        )
        for label, line in parser.repeated_chips
    ]


def check_verdicts(parser: PageParser) -> list[Finding]:
    """Flag verdict spans whose class is not exactly one known verdict."""
    return [
        Finding(line, "error", "verdict needs exactly one of rejected, partial, accepted")
        for classes, line in parser.verdicts
        if len(classes & VERDICTS) != 1
    ]


def check_page(html: str) -> list[Finding]:
    """Run every check on a page and return its findings in line order.

    Parameters
    ----------
    html : str
        The page source.

    Returns
    -------
    list of Finding
        Errors and warnings, sorted by line.
    """
    parser = PageParser()
    parser.feed(html)
    parser.close()
    findings = [
        *check_prose(parser),
        *check_links(parser),
        *check_references(parser),
        *check_figures(parser),
        *check_chips(parser),
        *check_verdicts(parser),
    ]
    return sorted(findings, key=lambda f: (f.line, f.level, f.message))


def check_source(markdown: str) -> list[Finding]:
    """Warn on decimal literals in a page's prose source.

    Template expressions, code spans, fenced blocks, block quotes, quoted
    text, link targets, and attribute blocks are skipped.

    Parameters
    ----------
    markdown : str
        The prose source, such as ``content/page.md``.

    Returns
    -------
    list of Finding
        One warning per decimal literal, in line order.
    """
    findings: list[Finding] = []
    in_fence = False
    in_comment = False
    for number, line in enumerate(markdown.splitlines(), start=1):
        if FENCE_RE.match(line):
            in_fence = not in_fence
            continue
        if in_fence:
            continue

        # Strip single-line and multiline Jinja comments before inspecting prose
        cleaned = re.sub(r"<#--.*?--#>", " ", line)
        if in_comment:
            if "--#>" not in cleaned:
                continue
            cleaned = cleaned.split("--#>", 1)[1]
            in_comment = False
        if "<#--" in cleaned:
            cleaned = cleaned.split("<#--", 1)[0]
            in_comment = True
        if cleaned.lstrip().startswith(">"):
            continue
        prose = SOURCE_EXEMPT_RE.sub(" ", cleaned)
        for literal in DECIMAL_RE.finditer(prose):
            message = f"decimal literal '{literal.group()}'; template it from the results"
            findings.append(Finding(number, "warning", message))
    return findings


def main(argv: list[str] | None = None) -> int:
    """Check one page and return the process exit status."""
    ap = argparse.ArgumentParser(
        description="Check an analysis-report page against the series conventions."
    )
    ap.add_argument("page", type=Path, help="the HTML page to check")
    ap.add_argument("--strict", action="store_true", help="exit 1 on warnings too")
    ap.add_argument(
        "--source", type=Path, help="the page's prose source, checked for untemplated numbers"
    )
    args = ap.parse_args(argv)
    reports = [(args.page, check_page(args.page.read_text(encoding="utf-8")))]
    if args.source:
        reports.append((args.source, check_source(args.source.read_text(encoding="utf-8"))))
    for path, path_findings in reports:
        for finding in path_findings:
            print(finding.format(str(path)))
    findings = [finding for _, path_findings in reports for finding in path_findings]
    errors = sum(f.level == "error" for f in findings)
    warnings = len(findings) - errors
    print(f"{errors} error(s), {warnings} warning(s)")
    if errors or (args.strict and warnings):
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
