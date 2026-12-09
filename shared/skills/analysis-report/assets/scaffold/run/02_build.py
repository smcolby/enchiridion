"""Build the page from its prose, its analysis results, and its chart code.

Reads content/page.md (the prose), content/reference.yaml (the entities,
equations, and symbols), results/*.json (written by the analysis steps),
data/*.provenance.json (written by step 00), and site/ (the stylesheet, the
figure partials, and the chart scripts). Writes dist/page.html, one
self-contained page that loads nothing from the network and opens from disk.
The same sources always build the same bytes.
"""

from __future__ import annotations

import html
import json
import re
import sys
from pathlib import Path
from typing import Any

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import page_data
import reference as reference_module
import render

REPO = Path(__file__).resolve().parents[1]
CONTENT = REPO / "content"
SITE = REPO / "site"
SLUG = "page"
OUT_PATH = REPO / "dist" / f"{SLUG}.html"

# Each results file the page reads, and the name the prose and partials use for it
RESULTS = {"example": "ex"}

# Significant digits that results are rounded to where they enter the page
PAGE_DIGITS = 8

# Names the build passes to figure partials, which results aliases must not reuse
RESERVED = {"id", "title", "guide", "entities", "provenance"}


def _script_json(value: Any) -> str:
    """Serialize a value for an inline script, so no string can close the script tag."""
    text = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return text.replace("</", "<\\/")


def build() -> str:
    """Return the page HTML.

    Raises
    ------
    render.RenderError
        If the prose or the reference does not render as written.
    jinja2.UndefinedError
        If the prose or a partial names a result that does not exist.
    """
    clash = RESERVED & set(RESULTS.values())
    if clash:
        raise render.RenderError(f"results aliases reuse reserved names: {sorted(clash)}")

    # Read the results once, rounded where they enter the page
    data = {stem: page_data.read_result(stem) for stem in RESULTS}
    data = page_data.round_floats(data, PAGE_DIGITS)
    context: dict[str, Any] = {alias: data[stem] for stem, alias in RESULTS.items()}
    context["provenance"] = page_data.read_provenance()
    env = render.jinja_environment(SITE / "figures")

    # Parse YAML first and render Jinja only on text fields so equation braces stay raw
    raw_ref = yaml.safe_load((CONTENT / "reference.yaml").read_text("utf-8"))
    ref = reference_module.render_reference_fields(
        raw_ref, lambda text: render.render_template(env, text, context)
    )
    entities = reference_module.entities(ref)
    tables = {
        "equations": lambda: reference_module.equations_table(ref),
        "symbols": lambda: reference_module.symbols_table(ref),
    }

    def reference_table(which: str) -> str:
        if which not in tables:
            raise render.RenderError(f"unknown reference table '{which}'; use {sorted(tables)}")
        return tables[which]()

    def figure(name: str, figure_id: str, title: str, guide: str) -> str:
        partial = env.get_template(f"{name}.html")
        return partial.render(
            id=figure_id, title=title, guide=guide, entities=list(entities.values()), **context
        ).strip()

    # Render the prose with its numbers filled in, then its directives and Markdown
    prose = render.render_template(env, (CONTENT / f"{SLUG}.md").read_text("utf-8"), context)
    title = re.search(r"^# (.+)$", prose, flags=re.MULTILINE)
    if title is None:
        raise render.RenderError(f"content/{SLUG}.md has no '# Title' line")
    scripts = [f"run/{p.name}" for p in sorted((REPO / "run").glob("*.py"))]
    body = render.Renderer(figure, reference_table, entities, scripts).render(prose)

    # Assemble the document with the stylesheet, the results bundle, and the chart scripts
    css = (SITE / "style.css").read_text("utf-8") + reference_module.entity_css(entities)
    palette = [{"key": e.key, "label": e.label, "color": e.color} for e in entities.values()]
    chart_scripts = "".join(
        f"<script>\n{p.read_text('utf-8')}</script>\n" for p in sorted((SITE / "js").glob("*.js"))
    )
    return (
        '<!doctype html>\n<html lang="en">\n<head>\n<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">\n'
        f"<title>{html.escape(title[1].strip())}</title>\n<style>\n{css}</style>\n</head>\n"
        f'<body>\n<div class="page">\n\n{body}\n\n</div>\n\n'
        '<div class="tooltip" id="tip"></div>\n\n'
        f"<script>\nconst BUNDLE = {_script_json(data)};\n"
        f"const ENTITIES = {_script_json(palette)};\n</script>\n"
        f"{chart_scripts}</body>\n</html>\n"
    )


def main() -> None:
    """Build the page and write it."""
    page = build()
    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUT_PATH.write_text(page, encoding="utf-8")
    print(f"Wrote {OUT_PATH.relative_to(REPO)} ({len(page.encode()) / 1024:.0f} KB)")


if __name__ == "__main__":
    main()
