"""Tests for the page checker shipped with the analysis-report skill."""

import importlib.util
import sys
import types
from pathlib import Path

import pytest

REPO = Path(__file__).parents[1]
SKILL = REPO / "shared/skills/analysis-report"


def _load_checker() -> types.ModuleType:
    spec = importlib.util.spec_from_file_location("check_page", SKILL / "scripts/check_page.py")
    if spec is None or spec.loader is None:
        raise ImportError("page checker module not found")
    module = importlib.util.module_from_spec(spec)

    # Register before executing so dataclasses can resolve the module namespace
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


checker = _load_checker()


def _page(body: str) -> str:
    return f"<!doctype html><html><body>{body}</body></html>"


def _messages(html: str, level: str | None = None) -> list[str]:
    return [f.message for f in checker.check_page(html) if level in (None, f.level)]


def test_template_is_clean() -> None:
    html = (SKILL / "assets/template.html").read_text(encoding="utf-8")

    findings = checker.check_page(html)

    assert findings == []


@pytest.mark.parametrize(
    "text", ["a claim — an aside", "range 5–10", "first -- second"], ids=["em", "en", "double"]
)
def test_flags_dashes_in_prose(text: str) -> None:
    assert _messages(_page(f"<p>{text}</p>"), "error") == ["em dash, en dash, or '--' in prose"]


def test_allows_dashes_inside_code_and_script() -> None:
    html = _page("<p><code>a -- b</code></p><script>x--;</script><style>a{--c:1}</style>")

    assert _messages(html) == []


def test_allows_lone_dash_placeholder() -> None:
    assert _messages(_page('<div class="stat-value">&mdash;</div>')) == []


def test_warns_on_banned_word() -> None:
    assert _messages(_page("<p>The model kept its ranking.</p>"), "warning") == [
        "banned word 'kept'"
    ]


@pytest.mark.parametrize(
    "text", ["on the test set", "the training sets", "held-out compounds", "a test-set size"]
)
def test_allows_set_nouns_and_hyphenated_compounds(text: str) -> None:
    assert _messages(_page(f"<p>{text}</p>")) == []


def test_flags_link_to_missing_id() -> None:
    html = _page('<h2 id="s00">A</h2><p><a href="#nowhere">x</a></p>')

    assert _messages(html, "error") == ["link to missing id '#nowhere'"]


def test_warns_on_forward_reference_outside_setup() -> None:
    html = _page('<h2 id="s02">A</h2><p><a href="#s03">section 03</a></p><h2 id="s03">B</h2>')

    assert _messages(html) == ["forward reference to '#s03'"]


def test_allows_backward_reference() -> None:
    html = _page(
        '<h2 id="s02">A</h2><h3 id="t">T</h3><h2 id="s03">B</h2><p><a href="#t">test</a></p>'
    )

    assert _messages(html) == []


def test_allows_setup_roadmap_to_later_sections() -> None:
    html = _page('<h2 id="s01">Setup</h2><p><a href="#s02">02</a></p><h2 id="s02">B</h2>')

    assert _messages(html) == []


def test_allows_forward_link_to_reference_section() -> None:
    html = _page('<h2 id="s02">A</h2><p><a href="#reference">07</a></p><h2 id="reference">R</h2>')

    assert _messages(html) == []


def test_flags_hover_code_without_equation_row() -> None:
    html = _page('<p><code data-eq="eq-missing">m</code></p>')

    assert _messages(html, "error") == ["data-eq 'eq-missing' has no row in the equation table"]


def test_warns_on_unused_symbol_row() -> None:
    html = _page(
        '<p><code>x<sub>i</sub></code></p><table class="symtable">'
        '<tr data-sym="x,x_i"><td><code>x<sub>i</sub></code></td><td>value</td></tr>'
        '<tr data-sym="w"><td><code>w</code></td><td>weight</td></tr></table>'
    )

    assert _messages(html) == ["symbol row 'w' is not used"]


def test_counts_squared_symbol_as_use() -> None:
    html = _page(
        '<p><code>u² ratio</code></p><table class="symtable">'
        '<tr data-sym="u ratio"><td><code>u² ratio</code></td><td>ratio</td></tr></table>'
    )

    assert _messages(html) == []


def test_flags_canvas_without_label() -> None:
    html = _page(
        '<div class="chart-panel"><canvas id="f"></canvas><div class="chart-caption">c</div></div>'
    )

    assert _messages(html) == ["<canvas> has no aria-label"]


def test_warns_on_panel_without_reading_guide() -> None:
    html = _page('<div class="chart-panel"><canvas aria-label="f"></canvas></div>')

    assert _messages(html) == ["figure panel has no legend or caption"]


def test_warns_on_chip_repeated_in_paragraph() -> None:
    html = _page('<p><span class="tag">A</span> and <span class="tag">A</span></p>')

    assert _messages(html) == ["chip 'A' repeated in one paragraph; chip first mention only"]


def test_allows_same_chip_in_separate_paragraphs() -> None:
    html = _page('<p><span class="tag">A</span></p><p><span class="tag">A</span></p>')

    assert _messages(html) == []


@pytest.mark.parametrize("classes", ["verdict", "verdict maybe", "verdict partial accepted"])
def test_flags_malformed_verdict(classes: str) -> None:
    html = _page(f'<p><span class="{classes}">X.</span></p>')

    assert _messages(html, "error") == ["verdict needs exactly one of rejected, partial, accepted"]


def test_main_exits_nonzero_only_on_errors(tmp_path: Path) -> None:
    warn_only = tmp_path / "warn.html"
    warn_only.write_text(_page("<p>The model kept its ranking.</p>"), encoding="utf-8")

    assert checker.main([str(warn_only)]) == 0
    assert checker.main([str(warn_only), "--strict"]) == 1
