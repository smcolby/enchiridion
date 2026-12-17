"""Tests for the reference notation, tables, and entities."""

from __future__ import annotations

import pytest

import reference
from render import RenderError


def _reference(**overrides):
    base = {
        "sources": {"Measured": "values come from direct observations."},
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
    assert (
        '<span class="src src-measured">Measured</span> values come from direct observations.'
        in html
    )


def test_unknown_source_badge_is_an_error():
    symbols = [{"symbol": "m", "keys": ["m"], "meaning": "Mean", "source": "Guessed"}]

    with pytest.raises(RenderError, match="source 'Guessed'"):
        reference.symbols_table(_reference(symbols=symbols))


def test_unused_legend_entry_is_an_error():
    sources = {"Measured": "from observations.", "Notation": "conventions."}

    with pytest.raises(RenderError, match="unused badges: Notation"):
        reference.symbols_table(_reference(sources=sources))


def test_entity_with_unknown_color_is_an_error():
    ref = {"entities": [{"key": "a", "label": "A", "color": "teal", "description": "x"}]}

    with pytest.raises(RenderError, match="color 'teal'"):
        reference.entities(ref)


def test_entity_css_colors_each_chip():
    ref = {"entities": [{"key": "a", "label": "A", "color": "pink", "description": "x"}]}

    assert reference.entity_css(reference.entities(ref)) == "  .tag.e-a { color: var(--pink); }\n"


def test_render_reference_fields_preserves_nested_equation_braces():
    raw = {
        "entities": [{"key": "a", "label": "Alpha", "color": "cyan", "description": "n={{ n }}"}],
        "sources": {"Computed": "across {{ n }} rows."},
        "equations": [
            {
                "id": "eq-frac",
                "label": "Ratio over {{ n }}",
                "lhs": "{m}",
                "op": "=",
                "rhs": "frac{{a}}{{b}}",
            }
        ],
        "symbols": [
            {
                "symbol": "a",
                "keys": ["a"],
                "meaning": "Numerator ({{ n }})",
                "source": "Computed",
                "default": "{{ n }}",
            },
            {"symbol": "b", "keys": ["b"], "meaning": "Denominator", "source": "Computed"},
            {"symbol": "m", "keys": ["m"], "meaning": "Ratio", "source": "Computed"},
        ],
    }

    rendered = reference.render_reference_fields(raw, lambda s: s.replace("{{ n }}", "42"))

    assert rendered["entities"][0]["description"] == "n=42"
    assert rendered["sources"]["Computed"] == "across 42 rows."
    assert rendered["equations"][0]["label"] == "Ratio over 42"
    assert rendered["equations"][0]["rhs"] == "frac{{a}}{{b}}"
    assert rendered["symbols"][0]["meaning"] == "Numerator (42)"
    assert rendered["symbols"][0]["default"] == "42"
    assert 'class="frac"' in reference.equations_table(rendered)
