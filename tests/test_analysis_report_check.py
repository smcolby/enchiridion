"""Tests for the page checker shipped with the analysis-report skill."""

import importlib.util
import shutil
import subprocess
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


@pytest.fixture
def scaffold_page(tmp_path: Path) -> Path:
    """Build the untouched scaffold in a scratch copy and return the page."""
    pytest.importorskip("jinja2")
    pytest.importorskip("markdown")
    repo = tmp_path / "page"
    shutil.copytree(SKILL / "assets/scaffold", repo, ignore=shutil.ignore_patterns(".venv"))
    subprocess.run([sys.executable, "run/02_build.py"], cwd=repo, check=True, capture_output=True)
    return repo / "dist/page.html"


def test_scaffold_page_is_clean(scaffold_page: Path) -> None:
    findings = checker.check_page(scaffold_page.read_text(encoding="utf-8"))

    assert findings == []


def test_scaffold_prose_has_no_untemplated_decimals() -> None:
    source = (SKILL / "assets/scaffold/content/page.md").read_text(encoding="utf-8")

    assert checker.check_source(source) == []


def test_scaffold_rebuild_is_byte_identical(scaffold_page: Path) -> None:
    first = scaffold_page.read_bytes()

    subprocess.run([sys.executable, "run/02_build.py"], cwd=scaffold_page.parents[1], check=True)

    assert scaffold_page.read_bytes() == first


@pytest.mark.parametrize(
    "line",
    [
        'Quoted "0.26" stays.',
        "Code `0.26` stays.",
        "Template {{ ex.rho | f2 }} stays.",
        "A [link](#s0.1) target stays.",
        "> 0.26 in a block quote stays.",
    ],
)
def test_source_check_skips_exempt_spans(line: str) -> None:
    assert checker.check_source(line) == []


def test_source_check_warns_on_decimal_in_prose() -> None:
    findings = checker.check_source("Intro.\nThe correlation is 0.26 here.")

    assert [(f.line, f.message) for f in findings] == [
        (2, "decimal literal '0.26'; template it from the results")
    ]


def test_source_check_skips_fenced_blocks() -> None:
    assert checker.check_source("```\nx = 0.26\n```") == []


def test_source_check_skips_jinja_comments() -> None:
    source = "<#-- threshold 0.50 --#>\n<#--\nmultiline 0.75\n--#>\nPlain text 0.26."

    findings = checker.check_source(source)

    assert [(f.line, f.message) for f in findings] == [
        (5, "decimal literal '0.26'; template it from the results")
    ]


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


def test_matches_explicit_squared_symbol_keys() -> None:
    html = _page(
        "<p><code>R²</code>, <code>ΔR²</code>, and <code>R<sub>0</sub>²</code></p>"
        '<table class="symtable">'
        '<tr data-sym="R²"><td><code>R²</code></td><td>fit</td></tr>'
        '<tr data-sym="ΔR²"><td><code>ΔR²</code></td><td>gain</td></tr>'
        '<tr data-sym="R_0²"><td><code>R<sub>0</sub>²</code></td><td>baseline</td></tr>'
        "</table>"
    )

    assert _messages(html) == []


def test_flags_explicit_squared_key_when_only_bare_symbol_appears() -> None:
    html = _page(
        '<p><code>R</code></p><table class="symtable">'
        '<tr data-sym="R²"><td><code>R²</code></td><td>fit</td></tr></table>'
    )

    assert _messages(html) == ["symbol row 'R²' is not used"]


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


def test_main_reports_source_warnings_without_failing(tmp_path: Path) -> None:
    page = tmp_path / "page.html"
    page.write_text(_page("<p>Clean.</p>"), encoding="utf-8")
    source = tmp_path / "page.md"
    source.write_text("The value is 0.26.", encoding="utf-8")

    assert checker.main([str(page), "--source", str(source)]) == 0
    assert checker.main([str(page), "--source", str(source), "--strict"]) == 1


def test_main_exits_nonzero_only_on_errors(tmp_path: Path) -> None:
    warn_only = tmp_path / "warn.html"
    warn_only.write_text(_page("<p>The model kept its ranking.</p>"), encoding="utf-8")

    assert checker.main([str(warn_only)]) == 0
    assert checker.main([str(warn_only), "--strict"]) == 1
