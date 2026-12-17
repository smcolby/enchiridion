"""Tests for the prose dialect, the Jinja filters, and the directives."""

from __future__ import annotations

import jinja2
import pytest

import render

ENTITIES = {"alpha": render.Entity("alpha", "Alpha", "cyan", "First entity")}
SCRIPTS = ["run/00_import.py", "run/01_fit.py", "run/02_build.py"]


def _renderer() -> render.Renderer:
    return render.Renderer(
        figure=lambda name, fid, title, guide: f"<fig {name}|{fid}|{title}|{guide}>",
        reference=lambda which: f"<ref {which}>",
        entities=ENTITIES,
        scripts=SCRIPTS,
    )


def test_code_subscripts_and_equation_link():
    html = render.markdown_fragment("See `e_i = |y_i − ŷ_i|`{eq=eq-resid}.")

    assert '<code data-eq="eq-resid">e<sub>i</sub> = |y<sub>i</sub> − ŷ<sub>i</sub>|</code>' in html


@pytest.mark.parametrize(
    "name", ["`model_sigma`", "`run/00_import.py`", "`x_train_scaled`", "`__init__`"]
)
def test_identifiers_in_code_keep_their_underscores(name):
    assert "<sub>" not in render.markdown_fragment(name)


def test_digit_subscript():
    assert render.markdown_fragment("`x_1`") == "<p><code>x<sub>1</sub></code></p>"


def test_greek_symbol_with_word_subscript():
    assert render.markdown_fragment("`σ_null`") == "<p><code>σ<sub>null</sub></code></p>"


def test_subscript_leaves_trailing_superscript_outside_sub():
    html = render.markdown_fragment("Compare `R_0²` against `R_1²`.")

    assert html == "<p>Compare <code>R<sub>0</sub>²</code> against <code>R<sub>1</sub>²</code>.</p>"


def test_step_heading_gets_its_number_badge():
    html = render.markdown_fragment("## 04 The one-flip problem {#s04}")

    assert html == '<h2 id="s04"><span class="step-num">04</span> The one-flip problem</h2>'


def test_single_digit_step_heading_gets_its_number_badge():
    html = render.markdown_fragment("## 3 Where each entity falls {#s3}")

    assert html == '<h2 id="s3"><span class="step-num">3</span> Where each entity falls</h2>'


def test_entity_span_becomes_a_chip():
    html = render.markdown_fragment("[Alpha]{.e-alpha} rises.", ENTITIES)

    assert '<span class="tag dot e-alpha">Alpha</span>' in html


def test_unknown_entity_chip_is_an_error():
    with pytest.raises(render.RenderError, match="unknown entity 'gamma'"):
        render.markdown_fragment("[Gamma]{.e-gamma}", ENTITIES)


def test_class_span_keeps_its_classes():
    html = render.markdown_fragment("[Rejected.]{.verdict .rejected} Text.")

    assert '<span class="verdict rejected">Rejected.</span>' in html


def test_table_is_wrapped_and_right_aligned_columns_are_numeric():
    html = render.markdown_fragment("| a | b |\n|---|--:|\n| x | 1 |")

    assert html.startswith('<div class="table-wrap">\n<table>')
    assert '<td class="num">1</td>' in html
    assert "style=" not in html


def test_raw_html_in_prose_is_an_error():
    with pytest.raises(render.RenderError, match="raw HTML '<span class=\"x\">' on line 2"):
        _renderer().render('Fine.\nA <span class="x">b</span>.')


def test_html_inside_code_is_allowed():
    assert "&lt;b&gt;" in _renderer().render("Write `<b>` for bold.")


def test_callout_renders_its_label_and_body():
    html = _renderer().render('::: finding "Result"\nIt **rises**.\n:::')

    assert html.startswith('<div class="callout finding">\n<div class="callout-label">Result</div>')
    assert "<strong>rises</strong>" in html


def test_callout_without_label_is_an_error():
    with pytest.raises(render.RenderError, match="needs a"):
        _renderer().render("::: callout\nBody.\n:::")


def test_verdict_opens_its_paragraph_with_the_span():
    html = _renderer().render("::: verdict partial\nTwo of three fit.\n:::")

    assert html == '<p><span class="verdict partial">Partial.</span> Two of three fit.</p>'


@pytest.mark.parametrize(
    "text", ["::: verdict maybe\nX.\n:::", "::: verdict rejected\nOne.\n\nTwo.\n:::"]
)
def test_malformed_verdict_is_an_error(text):
    with pytest.raises(render.RenderError, match="verdict directive"):
        _renderer().render(text)


def test_figure_passes_id_title_and_each_guide_paragraph():
    html = _renderer().render('::: figure scatter fig-a "`m` against `n`"\nOne.\n\nTwo.\n:::')

    assert html == (
        "<fig scatter|fig-a|<code>m</code> against <code>n</code>|"
        '<div class="chart-caption">One.</div>\n<div class="chart-caption">Two.</div>>'
    )


def test_figure_id_defaults_to_the_partial_name():
    assert _renderer().render('::: figure scatter "T"\n:::') == "<fig scatter|fig-scatter|T|>"


def test_stats_render_one_box_per_item():
    html = _renderer().render("::: stats\n- Median `σ`: 0.42\n- Observations: 1,200\n:::")

    assert html == (
        '<div class="stats-row">\n'
        '  <div class="stat-box"><div class="stat-label">Median <code>σ</code></div>'
        '<div class="stat-value">0.42</div></div>\n'
        '  <div class="stat-box"><div class="stat-label">Observations</div>'
        '<div class="stat-value">1,200</div></div>\n</div>'
    )


def test_stat_without_value_is_an_error():
    with pytest.raises(render.RenderError, match="Label: value"):
        _renderer().render("::: stats\n- Observations\n:::")


def test_entity_table_fills_chip_and_description():
    html = _renderer().render("::: entities\n| Entity | `n` |\n|---|--:|\n| alpha | 12 |\n:::")

    assert '<table class="entity-table">' in html
    assert '<th class="num"><code>n</code></th>' in html
    assert (
        '<tr data-sym="Alpha"><td><span class="tag dot e-alpha">Alpha</span>'
        '<div class="entity-desc">First entity</div></td><td class="num">12</td></tr>'
    ) in html


def test_entity_table_with_unknown_key_is_an_error():
    with pytest.raises(render.RenderError, match="unknown entity 'gamma'"):
        _renderer().render("::: entities\n| Entity | n |\n|---|---|\n| gamma | 1 |\n:::")


def test_repro_renders_when_every_script_is_named_in_order():
    body = "\n".join(f"- `{script}`" for script in SCRIPTS)

    html = _renderer().render(f"::: repro\n{body}\n:::")

    assert "<code>run/02_build.py</code>" in html


def test_repro_missing_a_script_is_an_error():
    with pytest.raises(render.RenderError, match="does not list run/01_fit.py"):
        _renderer().render("::: repro\n`run/00_import.py`, `run/02_build.py`\n:::")


def test_repro_out_of_order_is_an_error():
    with pytest.raises(render.RenderError, match="out of run order"):
        _renderer().render("::: repro\n`run/01_fit.py`, `run/00_import.py`, `run/02_build.py`\n:::")


def test_nested_directive_renders_inside_its_parent():
    html = _renderer().render(':::: callout "Outer"\n::: verdict accepted\nFits.\n:::\n::::')

    assert '<div class="callout-label">Outer</div>\n<p><span class="verdict accepted">' in html


def test_unclosed_directive_is_an_error():
    with pytest.raises(render.RenderError, match="unclosed directive on line 2"):
        _renderer().render('Intro.\n::: callout "Note"\nNo end.')


def test_unknown_directive_is_an_error():
    with pytest.raises(render.RenderError, match="unknown directive 'sidebar'"):
        _renderer().render("::: sidebar\nText.\n:::")


def test_jinja_fills_numbers_and_leaves_heading_anchors():
    env = render.jinja_environment()

    text = render.render_template(env, "## 05 Result {#s05}\nρ = {{ r | f2 }}", {"r": 0.2616})

    assert text == "## 05 Result {#s05}\nρ = 0.26"


def test_missing_result_is_an_error():
    env = render.jinja_environment()

    with pytest.raises(jinja2.UndefinedError):
        render.render_template(env, "{{ missing.value }}", {})


@pytest.mark.parametrize(
    ("value", "digits", "expected"),
    [
        (0.125, 2, "0.13"),
        (2.675, 2, "2.68"),
        (-0.125, 2, "-0.13"),
        (-0.001, 2, "0.00"),
        (7, 1, "7.0"),
    ],
)
def test_fixed_rounds_the_shortest_decimal_half_away_from_zero(value, digits, expected):
    assert render.fixed(value, digits) == expected


@pytest.mark.parametrize(
    ("name", "value", "expected"),
    [
        ("pct", 0.285, "29%"),
        ("thousands", 1234567.5, "1,234,568"),
        ("ordinal", 34.25, "34th"),
        ("ordinal", 1, "1st"),
        ("ordinal", 12, "12th"),
        ("ordinal", 23, "23rd"),
    ],
)
def test_filters(name, value, expected):
    assert render.jinja_environment().filters[name](value) == expected
