"""Tests for the reference notation, tables, and entities."""

from __future__ import annotations

import pytest

import reference
from render import RenderError


def _reference(**overrides):
    base = {
        "sources": {"Measured": "values come from the assays."},
        "equations": [
            {"group": "Metric"},
            {"id": "eq-m", "label": "Mean", "lhs": "{m}", "op": "=", "rhs": "frac{Σ_{i} {x_i}}{n}"},
        ],
        "symbols": [
            {"symbol": "x_i", "keys": ["x", "x_i"], "meaning": "Value", "source": "Measured"},
            {"symbol": "m", "keys": ["m"], "meaning": "Mean", "source": "Measured"},
        ],
    }
    return base | overrides


def test_math_links_symbols_and_stacks_fractions():
    html = reference.math_html("frac{({y_i} − {ŷ_i})²}{2{σ_i}²} + Σ_{k}")

    assert html.startswith(
        '<span class="frac"><span>(<span class="sym" data-key="y_i">y<sub>i</sub></span>'
    )
    assert html.endswith("Σ<sub>k</sub>")


def test_math_escapes_comparison_signs():
    assert reference.math_html("{m} < 1") == '<span class="sym" data-key="m">m</span> &lt; 1'


@pytest.mark.parametrize(
    ("symbol", "expected"),
    [("R_0²", "R<sub>0</sub>²"), ("ΔR_0²", "ΔR<sub>0</sub>²"), ("R²", "R²")],
)
def test_symbol_html_leaves_superscript_outside_sub(symbol: str, expected: str) -> None:
    assert reference.symbol_html(symbol) == expected


def test_equation_row_links_its_symbols():
    html = reference.equations_table(_reference())

    assert '<tr data-eq="eq-m"><td class="lbl">Mean</td>' in html
    assert '<span class="sym" data-key="x_i">x<sub>i</sub></span>' in html


def test_equation_linking_an_undefined_symbol_is_an_error():
    equations = [{"id": "eq-w", "label": "W", "lhs": "{w}", "op": "=", "rhs": "1"}]

    with pytest.raises(RenderError, match="links 'w', which has no symbol row"):
        reference.equations_table(_reference(equations=equations))


def test_symbol_rows_carry_keys_badge_and_legend():
    html = reference.symbols_table(_reference())

    assert '<tr data-sym="x,x_i"><td><code>x<sub>i</sub></code></td>' in html
    assert '<span class="src src-measured">Measured</span> values come from the assays.' in html


def test_unknown_source_badge_is_an_error():
    symbols = [{"symbol": "m", "keys": ["m"], "meaning": "Mean", "source": "Guessed"}]

    with pytest.raises(RenderError, match="source 'Guessed'"):
        reference.symbols_table(_reference(symbols=symbols))


def test_unused_legend_entry_is_an_error():
    sources = {"Measured": "from assays.", "Notation": "conventions."}

    with pytest.raises(RenderError, match="unused badges: Notation"):
        reference.symbols_table(_reference(sources=sources))


def test_entity_with_unknown_color_is_an_error():
    ref = {"entities": [{"key": "a", "label": "A", "color": "teal", "description": "x"}]}

    with pytest.raises(RenderError, match="color 'teal'"):
        reference.entities(ref)


def test_entity_css_colors_each_chip():
    ref = {"entities": [{"key": "a", "label": "A", "color": "pink", "description": "x"}]}

    assert reference.entity_css(reference.entities(ref)) == "  .tag.e-a { color: var(--pink); }\n"
