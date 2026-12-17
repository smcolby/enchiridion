"""Render a report page's Markdown prose into page HTML.

The prose is Markdown with the additions below, so it reads as plain text and
maps onto the report page components. Raw HTML in the prose is an error;
every component has a source form here.

Block directives open with ``::: kind [arguments] ["Label"]`` and close with a
line of the same colons. A directive nests inside another whose fences have
more colons.

- ``::: subtitle``: the subtitle under the page title.
- ``::: callout "Label"``: a callout for a derivation or an aside.
- ``::: finding "Label"``: a green callout that states a result.
- ``::: verdict KIND``: one verdict paragraph opened by its verdict span; KIND
  is ``rejected``, ``partial``, or ``accepted``.
- ``::: figure NAME [ID] "Title"``: the figure partial
  ``site/figures/NAME.html`` with its canvas id (default ``fig-NAME``), its
  title, and the body paragraphs as its reading guide.
- ``::: stats``: a stat row; each list item ``- Label: value`` is a stat box.
- ``::: entities``: the entity table, written as a Markdown table whose first
  column lists entity keys; labels and descriptions come from the reference.
- ``::: repro``: the reproducibility notes; the body lists every script in
  ``run/``, in order.
- ``::: reference equations`` and ``::: reference symbols``: the tables built
  from ``content/reference.yaml``.

Inline additions:

- ``## 3 Title {#s3}`` (or ``## 03 Title {#s03}``) is a numbered section heading.
- In inline code, an underscore after a single letter starts a subscript, so
  the code span ``σ_i`` renders as σ with subscript i, while ``model_sigma``
  and ``run/01_fit.py`` render unchanged.
- A code span followed by ``{eq=eq-metric}`` links its formula to the
  equation row ``eq-metric``.
- ``[Alpha]{.e-alpha}`` is the chip of entity ``alpha``, and ``[text]{.class}``
  is a span with those classes, such as ``[Rejected.]{.verdict .rejected}``.

Before rendering, the prose passes through Jinja with the analysis results in
scope, so a number written as ``{{ ex.rho | f2 }}`` always matches the results
it comes from. Jinja comments use ``<#-- --#>`` so heading anchors such as
``{#s03}`` pass through unchanged.
"""

from __future__ import annotations

import html
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from typing import Any

import jinja2
import markdown

CALLOUT_CLASSES = {"callout": "callout", "finding": "callout finding"}
VERDICTS = ("rejected", "partial", "accepted")
DIRECTIVE_OPEN = re.compile(
    r"^(?P<fence>:{3,})\s*(?P<kind>[\w-]+)(?P<args>(?:\s+[\w-]+)*)"
    r'(?:\s+"(?P<label>[^"]*)")?\s*$'
)
SPAN = re.compile(r"\[([^\]\n]+)\]\{((?:\.[\w-]+\s*)+)\}")
CODE = re.compile(r'<code(?: eq="([\w-]+)")?>(.*?)</code>', re.DOTALL)
SUBSCRIPT = re.compile(r"(?<![\ẁ-ͯ])([^\W\d_][̀-ͯ]*)_([A-Za-z0-9]+)(?![A-Za-z0-9_])")
STEP_HEADING = re.compile(r'<h2 id="([^"]+)">(\d{1,2}[a-z]?) ')
RAW_HTML = re.compile(r"<!--|</?[A-Za-z][\w-]*(?:\s[^<>]*)?/?>")
CODE_SPAN = re.compile(r"(`+).+?\1")
FENCE = re.compile(r"^\s*(```|~~~)")
TABLE_CELL = re.compile(r"(?<!\\)\|")


class RenderError(ValueError):
    """The prose could not be rendered as written."""


@dataclass(frozen=True)
class Entity:
    """One compared entity: a model, method, cohort, condition, or dataset.

    Attributes
    ----------
    key : str
        Short key used in chip classes and results, such as ``alpha``.
    label : str
        Display label on the chip.
    color : str
        Theme color token that colors the chip and the entity's marks.
    description : str
        One-line description as inline HTML.
    """

    key: str
    label: str
    color: str
    description: str


@dataclass(frozen=True)
class Directive:
    """One parsed block directive."""

    kind: str
    args: tuple[str, ...]
    label: str | None
    body: str
    line: int


def _decimal(value: float | Decimal) -> Decimal:
    """Convert a number to the Decimal of its shortest round-trip form."""
    if isinstance(value, bool):
        raise TypeError("a boolean is not a number to format")
    if isinstance(value, int | Decimal):
        return Decimal(value)
    return Decimal(repr(float(value)))


def fixed(value: float | Decimal, digits: int) -> str:
    """Format a number with a fixed count of decimals.

    Rounding works on the shortest decimal form of the value, half away from
    zero, as ``fixed`` in the chart kit does, so a value quoted in the prose
    and drawn on a canvas shows the same digits on the page and the canvas.

    Parameters
    ----------
    value : float
        The number to format.
    digits : int
        Count of decimal places.

    Returns
    -------
    str
        The formatted number, with no negative sign on a value that rounds to 0.

    Examples
    --------
    >>> fixed(0.125, 2)
    '0.13'
    >>> fixed(-0.001, 2)
    '0.00'
    """
    rounded = _decimal(value).quantize(Decimal(1).scaleb(-digits), rounding=ROUND_HALF_UP)
    if rounded == 0:
        rounded = abs(rounded)
    return f"{rounded:.{digits}f}"


def pct(value: float, digits: int = 0) -> str:
    """Format a fraction as a percentage, such as 0.285 as ``29%``."""
    return fixed(_decimal(value).scaleb(2), digits) + "%"


def thousands(value: float) -> str:
    """Format a number rounded to an integer with comma separators."""
    return f"{int(Decimal(fixed(value, 0))):,}"


def ordinal(value: float) -> str:
    """Format a number rounded to an integer as an English ordinal, such as 34th."""
    n = int(Decimal(fixed(value, 0)))
    suffix = "th" if 10 <= n % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return f"{n}{suffix}"


def jinja_environment(loader_dir: Path | None = None) -> jinja2.Environment:
    """Return the Jinja environment for the prose, the reference, and figure partials.

    Parameters
    ----------
    loader_dir : path-like, optional
        Directory of figure partials. Omit it to render strings only.

    Returns
    -------
    jinja2.Environment
        An environment with undefined names as errors, the number filters
        ``f0`` to ``f3``, ``pct``, ``ordinal``, and ``thousands``, and comments
        moved to ``<#-- --#>``.
    """
    env = jinja2.Environment(
        loader=jinja2.FileSystemLoader(loader_dir) if loader_dir else None,
        undefined=jinja2.StrictUndefined,
        comment_start_string="<#--",
        comment_end_string="--#>",
        keep_trailing_newline=True,
        autoescape=False,
    )
    env.filters.update(
        f0=lambda v: fixed(v, 0),
        f1=lambda v: fixed(v, 1),
        f2=lambda v: fixed(v, 2),
        f3=lambda v: fixed(v, 3),
        pct=pct,
        ordinal=ordinal,
        thousands=thousands,
    )
    return env


def render_template(env: jinja2.Environment, text: str, context: Mapping[str, Any]) -> str:
    """Render a Jinja template string with the analysis results in scope."""
    return env.from_string(text).render(**context)


def check_no_raw_html(text: str) -> None:
    """Reject raw HTML tags in prose outside code.

    Raises
    ------
    RenderError
        If a line outside code spans and fenced blocks contains an HTML tag or
        comment.
    """
    in_fence = False
    for number, line in enumerate(text.splitlines(), start=1):
        if FENCE.match(line):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        found = RAW_HTML.search(CODE_SPAN.sub("", line))
        if found:
            raise RenderError(f"raw HTML {found[0]!r} on line {number}; use a directive or span")


def split_directives(text: str, first_line: int = 1) -> list[str | Directive]:
    """Split Markdown into plain segments and top-level directives.

    Parameters
    ----------
    text : str
        Markdown with directives.
    first_line : int, optional
        Line number of the first line, for error messages. Defaults to 1.

    Returns
    -------
    list of str or Directive
        Plain Markdown segments and directives, in document order.

    Raises
    ------
    RenderError
        If a directive is not closed.
    """
    lines = text.splitlines()
    out: list[str | Directive] = []
    plain: list[str] = []
    i = 0
    while i < len(lines):
        opened = DIRECTIVE_OPEN.match(lines[i])
        if not opened:
            plain.append(lines[i])
            i += 1
            continue

        # Find the closing fence of the same length
        fence = opened["fence"]
        j = i + 1
        while j < len(lines) and lines[j].strip() != fence:
            j += 1
        if j == len(lines):
            raise RenderError(f"unclosed directive on line {first_line + i}: {lines[i]}")
        if plain:
            out.append("\n".join(plain))
            plain = []
        out.append(
            Directive(
                kind=opened["kind"],
                args=tuple(opened["args"].split()),
                label=opened["label"],
                body="\n".join(lines[i + 1 : j]),
                line=first_line + i,
            )
        )
        i = j + 1
    if plain:
        out.append("\n".join(plain))
    return out


def _span(match: re.Match[str], entities: Mapping[str, Entity] | None) -> str:
    """Render one bracketed span, giving entity classes the chip classes."""
    classes = [c.lstrip(".") for c in match[2].split()]
    keys = [c.removeprefix("e-") for c in classes if c.startswith("e-")]
    for key in keys:
        if entities is not None and key not in entities:
            raise RenderError(f"unknown entity '{key}' in {match[0]!r}")
    if keys:
        classes = ["tag", "dot", *(c for c in classes if c not in {"tag", "dot"})]
    return f'<span class="{" ".join(classes)}">{match[1]}</span>'


def _postprocess(fragment: str) -> str:
    """Apply code subscripts, equation links, step numbers, and table classes."""

    def code(match: re.Match[str]) -> str:
        body = SUBSCRIPT.sub(r"\1<sub>\2</sub>", match[2])
        eq = f' data-eq="{match[1]}"' if match[1] else ""
        return f"<code{eq}>{body}</code>"

    fragment = CODE.sub(code, fragment)
    fragment = STEP_HEADING.sub(r'<h2 id="\1"><span class="step-num">\2</span> ', fragment)
    fragment = fragment.replace(' style="text-align: right;"', ' class="num"')
    fragment = fragment.replace(' style="text-align: left;"', "")
    return fragment.replace("<table>", '<div class="table-wrap">\n<table>').replace(
        "</table>", "</table>\n</div>"
    )


def markdown_fragment(text: str, entities: Mapping[str, Entity] | None = None) -> str:
    """Render Markdown with spans, chips, code subscripts, and equation links.

    Parameters
    ----------
    text : str
        Markdown without directives.
    entities : mapping of str to Entity, optional
        Known entities. When given, a chip for any other key is an error.

    Returns
    -------
    str
        The HTML fragment.
    """
    text = SPAN.sub(lambda m: _span(m, entities), text)
    rendered = markdown.markdown(text, extensions=["tables", "attr_list"], output_format="html")
    return _postprocess(rendered)


def inline_fragment(text: str, entities: Mapping[str, Entity] | None = None) -> str:
    """Render one paragraph of Markdown without its paragraph wrapper."""
    rendered = markdown_fragment(text, entities).strip()
    return re.sub(r"^<p>(.*)</p>$", r"\1", rendered, flags=re.DOTALL)


def _paragraphs(body: str) -> list[str]:
    """Split a directive body into its paragraphs."""
    return [p.strip() for p in re.split(r"\n\s*\n", body) if p.strip()]


def _table_rows(body: str) -> tuple[list[str], list[str], list[list[str]]]:
    """Parse a pipe table into header cells, column alignments, and body rows."""
    lines = [line.strip() for line in body.splitlines() if line.strip()]
    if len(lines) < 3:
        raise RenderError("the entity table needs a header, a separator, and one row or more")

    def cells(line: str) -> list[str]:
        parts = TABLE_CELL.split(line.strip().strip("|"))
        return [part.strip().replace("\\|", "|") for part in parts]

    header, separator, *rows = (cells(line) for line in lines)
    aligns = ["num" if s.endswith(":") and not s.startswith(":") else "" for s in separator]
    if any(len(row) != len(header) for row in rows) or len(aligns) != len(header):
        raise RenderError("every entity table row needs one cell per header column")
    return header, aligns, rows


class Renderer:
    """Render prose into page HTML, inserting figures, entities, and reference tables.

    Parameters
    ----------
    figure : callable
        Called as ``figure(name, figure_id, title_html, guide_html)``; returns
        the figure panel HTML.
    reference : callable
        Called as ``reference(which)`` with ``equations`` or ``symbols``;
        returns the table HTML.
    entities : mapping of str to Entity
        The page's entities, keyed by entity key.
    scripts : sequence of str
        The step scripts in run order, such as ``run/01_fit.py``; the
        reproducibility block lists each one.
    """

    def __init__(
        self,
        figure: Callable[[str, str, str, str], str],
        reference: Callable[[str], str],
        entities: Mapping[str, Entity],
        scripts: Sequence[str],
    ) -> None:
        self.figure = figure
        self.reference = reference
        self.entities = entities
        self.scripts = list(scripts)

    def render(self, text: str) -> str:
        """Render a Markdown document with directives.

        Raises
        ------
        RenderError
            If the prose contains raw HTML, an unclosed or unknown directive, a
            malformed directive body, or an unknown entity.
        """
        check_no_raw_html(text)
        return self._render(text, 1)

    def _render(self, text: str, first_line: int) -> str:
        parts = []
        for piece in split_directives(text, first_line):
            if isinstance(piece, Directive):
                parts.append(self.directive(piece))
            elif piece.strip():
                parts.append(markdown_fragment(piece, self.entities))
        return "\n".join(parts)

    def _inline(self, text: str) -> str:
        return inline_fragment(text, self.entities)

    def directive(self, d: Directive) -> str:
        """Render one directive.

        Raises
        ------
        RenderError
            If the directive kind is unknown or its arguments or body do not
            fit its kind.
        """
        where = f"{d.kind} directive on line {d.line}"
        if d.kind in CALLOUT_CLASSES:
            if not d.label:
                raise RenderError(f'{where} needs a "Label"')
            return (
                f'<div class="{CALLOUT_CLASSES[d.kind]}">\n'
                f'<div class="callout-label">{self._inline(d.label)}</div>\n'
                f"{self._render(d.body, d.line + 1)}\n</div>"
            )
        if d.kind == "subtitle":
            return f'<p class="subtitle">{self._inline(d.body)}</p>'
        if d.kind == "verdict":
            return self._verdict(d, where)
        if d.kind == "figure":
            return self._figure(d, where)
        if d.kind == "stats":
            return self._stats(d, where)
        if d.kind == "entities":
            return self._entity_table(d)
        if d.kind == "repro":
            return self._repro(d, where)
        if d.kind == "reference":
            if len(d.args) != 1:
                raise RenderError(f"{where} needs one table name")
            return self.reference(d.args[0])
        raise RenderError(f"unknown directive {d.kind!r} on line {d.line}")

    def _verdict(self, d: Directive, where: str) -> str:
        if len(d.args) != 1 or d.args[0] not in VERDICTS:
            raise RenderError(f"{where} needs one of {', '.join(VERDICTS)}")
        paragraphs = _paragraphs(d.body)
        if len(paragraphs) != 1:
            raise RenderError(f"{where} needs exactly one paragraph")
        kind = d.args[0]
        span = f'<span class="verdict {kind}">{kind.capitalize()}.</span>'
        return f"<p>{span} {self._inline(paragraphs[0])}</p>"

    def _figure(self, d: Directive, where: str) -> str:
        if not 1 <= len(d.args) <= 2:
            raise RenderError(f"{where} needs a partial name and an optional canvas id")
        if not d.label:
            raise RenderError(f'{where} needs a "Title"')
        name = d.args[0]
        figure_id = d.args[1] if len(d.args) == 2 else f"fig-{name}"
        guide = "\n".join(
            f'<div class="chart-caption">{self._inline(p)}</div>' for p in _paragraphs(d.body)
        )
        return self.figure(name, figure_id, self._inline(d.label), guide)

    def _stats(self, d: Directive, where: str) -> str:
        boxes = []
        for line in filter(str.strip, d.body.splitlines()):
            label, sep, value = line.strip().removeprefix("- ").partition(": ")
            if not line.lstrip().startswith("- ") or not sep:
                raise RenderError(f"{where}: write each stat as '- Label: value'")
            boxes.append(
                f'  <div class="stat-box"><div class="stat-label">{self._inline(label)}</div>'
                f'<div class="stat-value">{self._inline(value)}</div></div>'
            )
        return '<div class="stats-row">\n' + "\n".join(boxes) + "\n</div>"

    def _entity_table(self, d: Directive) -> str:
        header, aligns, rows = _table_rows(d.body)

        def cls(i: int) -> str:
            return f' class="{aligns[i]}"' if aligns[i] else ""

        head = "".join(f"<th{cls(i)}>{self._inline(cell)}</th>" for i, cell in enumerate(header))
        body = []
        for key, *values in rows:
            if key not in self.entities:
                raise RenderError(f"unknown entity '{key}' in the entity table on line {d.line}")
            entity = self.entities[key]
            first = (
                f'<td><span class="tag dot e-{key}">{html.escape(entity.label)}</span>'
                f'<div class="entity-desc">{entity.description}</div></td>'
            )
            rest = "".join(
                f"<td{cls(i)}>{self._inline(v)}</td>" for i, v in enumerate(values, start=1)
            )
            body.append(f'    <tr data-sym="{html.escape(entity.label)}">{first}{rest}</tr>')
        rows_html = "\n".join(body)
        return (
            '<div class="table-wrap">\n<table class="entity-table">\n'
            f"  <thead><tr>{head}</tr></thead>\n  <tbody>\n{rows_html}\n  </tbody>\n"
            "</table>\n</div>"
        )

    def _repro(self, d: Directive, where: str) -> str:
        positions = [d.body.find(f"`{script}`") for script in self.scripts]
        missing = [s for s, at in zip(self.scripts, positions, strict=True) if at < 0]
        if missing:
            raise RenderError(f"{where} does not list {', '.join(missing)}")
        if positions != sorted(positions):
            raise RenderError(f"{where} names the scripts out of run order")
        return self._render(d.body, d.line + 1)
