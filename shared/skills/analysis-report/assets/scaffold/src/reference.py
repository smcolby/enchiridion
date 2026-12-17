"""Render the entities, equations, and symbols from content/reference.yaml.

One file feeds the reference tables, the source legend, the entity chips, and
the page's hover definitions, so a definition reads the same everywhere.

Equation sides use a small notation so the source stays plain text: ``{x_i}``
is a symbol linked to its definition, ``_{...}`` and ``^{...}`` are a
subscript and a superscript, and ``frac{A}{B}`` is a stacked fraction. Text
fields (labels, meanings, descriptions, and the source legend) are inline
Markdown.
"""

from __future__ import annotations

import html
import re
from collections.abc import Callable, Mapping
from typing import Any

from render import Entity, RenderError, inline_fragment

SYMBOL = re.compile(r"(?<![_^])\{([^{}]+)\}")
FRACTION = re.compile(r"frac\{((?:[^{}]|\{[^{}]*\})*)\}\{((?:[^{}]|\{[^{}]*\})*)\}")
SOURCES = {
    "Measured": "src-measured",
    "Predicted": "src-predicted",
    "Computed": "src-computed",
    "Literature": "src-literature",
    "Simulated": "src-simulated",
    "Toy": "src-toy",
    "Notation": "src-notation",
}
COLORS = ("orange", "pink", "cyan", "purple", "muted", "fg", "green", "yellow", "red")


def render_reference_fields(
    reference: Mapping[str, Any], render_text: Callable[[str], str]
) -> dict[str, Any]:
    """Render Jinja templates inside prose fields of a parsed reference mapping.

    Equation ``lhs`` and ``rhs`` strings use brace notation such as
    ``frac{{a}}{{b}}``, so parsing YAML first and rendering only text fields
    prevents Jinja brace collisions.

    Parameters
    ----------
    reference : mapping of str to Any
        Parsed contents of ``content/reference.yaml``.
    render_text : callable
        Function accepting one string and returning the rendered text.

    Returns
    -------
    dict of str to Any
        A shallow copy of ``reference`` with prose fields rendered.
    """
    out: dict[str, Any] = dict(reference)
    if "entities" in out:
        out["entities"] = [
            {
                **entry,
                **{
                    k: render_text(str(entry[k]))
                    for k in ("label", "description")
                    if entry.get(k) is not None
                },
            }
            for entry in out["entities"]
        ]
    if "sources" in out:
        out["sources"] = {badge: render_text(str(text)) for badge, text in out["sources"].items()}
    if "equations" in out:
        out["equations"] = [
            {**entry, "group": render_text(str(entry["group"]))}
            if "group" in entry
            else {**entry, "label": render_text(str(entry["label"]))}
            for entry in out["equations"]
        ]
    if "symbols" in out:
        out["symbols"] = [
            {**entry, "group": render_text(str(entry["group"]))}
            if "group" in entry
            else {
                **entry,
                **{
                    k: render_text(str(entry[k]))
                    for k in ("meaning", "default")
                    if entry.get(k) is not None
                },
            }
            for entry in out["symbols"]
        ]
    return out


def entities(reference: Mapping[str, Any]) -> dict[str, Entity]:
    """Return the page's entities in reference order, keyed by entity key.

    Raises
    ------
    RenderError
        If an entity repeats a key or uses a color outside the theme tokens.
    """
    found: dict[str, Entity] = {}
    for entry in reference.get("entities", []):
        key, color = entry["key"], entry["color"]
        if key in found:
            raise RenderError(f"entity '{key}' is listed twice")
        if color not in COLORS:
            raise RenderError(f"entity '{key}' has color '{color}'; use one of {COLORS}")
        found[key] = Entity(key, entry["label"], color, inline_fragment(entry["description"]))
    return found


def entity_css(page_entities: Mapping[str, Entity]) -> str:
    """Return one chip color rule per entity."""
    return "".join(
        f"  .tag.e-{e.key} {{ color: var(--{e.color}); }}\n" for e in page_entities.values()
    )


def symbol_html(key: str) -> str:
    """Return a symbol's display HTML, placing trailing superscripts outside ``<sub>``."""
    base, sep, rest = key.partition("_")
    if not sep:
        return html.escape(key)
    match = re.match(r"([A-Za-z0-9]+)(.*)", rest)
    if match is None:
        return html.escape(base) + f"<sub>{html.escape(rest)}</sub>"
    sub, tail = match.groups()
    return f"{html.escape(base)}<sub>{html.escape(sub)}</sub>{html.escape(tail)}"


def math_html(text: str) -> str:
    """Render one side of an equation from the reference notation.

    Examples
    --------
    >>> math_html("frac{a}{b^{2}}")
    '<span class="frac"><span>a</span><span>b<sup>2</sup></span></span>'
    >>> math_html("{x_i}")
    '<span class="sym" data-key="x_i">x<sub>i</sub></span>'
    """
    out = FRACTION.sub(
        r'<span class="frac"><span>\1</span><span>\2</span></span>', html.escape(text, quote=False)
    )
    out = SYMBOL.sub(
        lambda m: f'<span class="sym" data-key="{m[1]}">{symbol_html(m[1])}</span>', out
    )
    out = re.sub(r"_\{([^{}]*)\}", r"<sub>\1</sub>", out)
    return re.sub(r"\^\{([^{}]*)\}", r"<sup>\1</sup>", out)


def _symbol_keys(reference: Mapping[str, Any]) -> set[str]:
    """Return every key the symbol table defines."""
    return {key for entry in reference["symbols"] if "keys" in entry for key in entry["keys"]}


def equations_table(reference: Mapping[str, Any]) -> str:
    """Return the equation table.

    Raises
    ------
    RenderError
        If an equation id repeats or a linked symbol has no row in the symbol
        table.
    """
    keys = _symbol_keys(reference)
    rows, seen = [], set()
    for entry in reference["equations"]:
        if "group" in entry:
            rows.append(f'    <tr class="grp"><td colspan="4">{entry["group"]}</td></tr>')
            continue
        eq_id = entry["id"]
        if eq_id in seen:
            raise RenderError(f"equation '{eq_id}' is listed twice")
        seen.add(eq_id)
        for side in (entry["lhs"], entry["rhs"]):
            for key in re.findall(r'data-key="([^"]+)"', math_html(side)):
                if key not in keys and key.partition("_")[0] not in keys:
                    raise RenderError(f"equation '{eq_id}' links '{key}', which has no symbol row")
        rows.append(
            f'    <tr data-eq="{eq_id}">'
            f'<td class="lbl">{inline_fragment(entry["label"])}</td>'
            f'<td class="lhs">{math_html(entry["lhs"])}</td>'
            f'<td class="op">{html.escape(entry["op"])}</td>'
            f'<td class="rhs">{math_html(entry["rhs"])}</td></tr>'
        )
    body = "\n".join(rows)
    return (
        '<div class="table-wrap">\n<table class="eqtable">\n  <tbody>\n'
        f"{body}\n  </tbody>\n</table>\n</div>"
    )


def _badge(source: str) -> str:
    return f'<span class="src {SOURCES[source]}">{source}</span>'


def symbols_table(reference: Mapping[str, Any]) -> str:
    """Return the symbol table and the legend that explains its source badges.

    Raises
    ------
    RenderError
        If a symbol's source is not a known badge or has no legend entry, or a
        legend entry explains a badge no symbol uses.
    """
    legend: Mapping[str, str] = reference["sources"]
    rows, used = [], set()
    for entry in reference["symbols"]:
        if "group" in entry:
            rows.append(f'    <tr class="grp"><td colspan="4">{entry["group"]}</td></tr>')
            continue
        source = entry["source"]
        if source not in SOURCES:
            raise RenderError(f"symbol '{entry['symbol']}' has source '{source}'; use {SOURCES}")
        if source not in legend:
            raise RenderError(f"source '{source}' has no entry in the source legend")
        used.add(source)
        rows.append(
            f'    <tr data-sym="{",".join(entry["keys"])}">'
            f"<td><code>{symbol_html(entry['symbol'])}</code></td>"
            f"<td>{inline_fragment(entry['meaning'])}</td>"
            f"<td>{_badge(source)}</td>"
            f'<td class="num">{entry.get("default", "")}</td></tr>'
        )
    unused = sorted(set(legend) - used)
    if unused:
        raise RenderError(f"the source legend explains unused badges: {', '.join(unused)}")
    note = " ".join(f"{_badge(source)} {inline_fragment(text)}" for source, text in legend.items())
    body = "\n".join(rows)
    return (
        '<div class="table-wrap">\n<table class="symtable">\n'
        "  <thead><tr><th>Symbol</th><th>Meaning</th><th>Source</th>"
        '<th class="num">Default</th></tr></thead>\n  <tbody>\n'
        f"{body}\n  </tbody>\n</table>\n</div>\n"
        f'<p class="chart-caption" style="margin-top:-0.8rem">{note}</p>'
    )
