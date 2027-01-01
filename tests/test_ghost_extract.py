"""Tests for the Ghost extraction engine shipped with the blog-to-zenodo skill."""

import importlib.util
import json
import types
from pathlib import Path

import pytest

REPO = Path(__file__).parents[1]
FIXTURES = Path(__file__).parent / "fixtures/ghost"
POST_URL = "https://openadmet.ghost.io/are-tabular-foundation-models-all-you-need/"
SLUG = "are-tabular-foundation-models-all-you-need"


def _load_engine() -> types.ModuleType:
    spec = importlib.util.spec_from_file_location(
        "ghost_extract", REPO / "shared/skills/blog-to-zenodo/scripts/ghost_extract.py"
    )
    if spec is None or spec.loader is None:
        raise ImportError("ghost engine module not found")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


engine = _load_engine()


@pytest.fixture
def post_html() -> str:
    return (FIXTURES / "post.html").read_text()


@pytest.fixture
def source_md(tmp_path: Path) -> Path:
    target = tmp_path / "blogpost.md"
    target.write_text((FIXTURES / "blogpost.md").read_text())
    return target


@pytest.fixture
def fake_render(monkeypatch: pytest.MonkeyPatch) -> None:
    """Write stub PNG bytes so the pipeline runs without kaleido."""

    def _render(plot: dict, out: Path, width: int = 1100) -> None:
        out.write_bytes(b"\x89PNG stub")

    monkeypatch.setattr(engine, "render_plot", _render)


@pytest.fixture
def fake_download(monkeypatch: pytest.MonkeyPatch) -> None:
    def _download(url: str, out: Path) -> None:
        out.write_bytes(b"\xff\xd8\xff stub img")

    monkeypatch.setattr(engine, "download_hero", _download)


def test_page_meta_fields(post_html: str) -> None:
    meta = engine.page_meta(post_html)
    assert meta["title"] == "Are tabular foundation models all you need?"
    assert meta["published"] == "2026-09-23T13:00:27.000Z"
    assert meta["authors"] == "Sean Colby"
    assert meta["doi"] == "pending"
    assert "entry's accuracy" in meta["summary"]
    assert meta["hero"].endswith("/content/images/2026/09/pca-chemeleon-tabicl.jpg")


def test_page_meta_handles_reversed_attributes_and_fallbacks() -> None:
    html = (
        "<html><head>"
        "<title>Fallback Title</title>"
        '<meta content="A concise summary." name="description">'
        '<meta content="https://example.org/img/size/w800/banner.webp" property="og:image">'
        '</head><body><div class="gh-content"><p>Hello</p></div></body></html>'
    )

    meta = engine.page_meta(html)

    assert meta["title"] == "Fallback Title"
    assert meta["summary"] == "A concise summary."
    assert meta["hero"] == "https://example.org/img/banner.webp"
    assert meta["authors"] == ""
    assert meta["doi"] == ""


def test_hero_original_strips_size_variant() -> None:
    url = "https://storage.ghost.io/x/content/images/size/w600/2026/09/a.png"
    assert engine.hero_original(url) == "https://storage.ghost.io/x/content/images/2026/09/a.png"


def test_extract_plots_decodes_in_page_order(post_html: str) -> None:
    plots = engine.extract_plots(engine.body_slice(post_html))
    assert [p["id"] for p in plots] == [
        "74bc1a08-474b-4afa-a7f3-bd366d7bc9a1",
        "2118217f-e041-4a6f-9b67-2735970d2221",
    ]
    assert plots[0]["data"][0]["y"] == [3, 4]
    assert plots[1]["layout"]["title"]["text"] == "fig2"


def test_extract_plots_accepts_non_uuid_ids() -> None:
    body = (
        '<script>Plotly.newPlot(\'chart-accuracy\', [{"x":[1],"y":[2]}], {"title":"ok"});</script>'
    )

    plots = engine.extract_plots(body)

    assert len(plots) == 1
    assert plots[0]["id"] == "chart-accuracy"


def test_body_slice_supports_alternate_ghost_theme_containers() -> None:
    html = (
        '<html><body><div class="post-content gh-canvas">'
        "<div><p>Nested paragraph</p></div>"
        "<p>Closing paragraph</p>"
        "</div><footer>Footer chrome</footer></body></html>"
    )

    body = engine.body_slice(html)

    assert "Nested paragraph" in body
    assert "Closing paragraph" in body
    assert "Footer chrome" not in body


def test_figure_name_from_caption() -> None:
    caption = "Figure 1. Graph neural network implementation performance. Whiskers."
    assert engine.figure_name(0, caption) == "01-fig1-graph-neural-network-implementation.png"


def test_figure_name_handles_custom_extension_and_plain_caption() -> None:
    assert engine.figure_name(2, "Pipeline overview --- v2", ext=".webp") == (
        "03-fig3-pipeline-overview-v2.webp"
    )


def test_body_slice_rejects_non_ghost_page() -> None:
    with pytest.raises(ValueError, match="not a Ghost post"):
        engine.body_slice("<html><body><p>plain page</p></body></html>")


@pytest.mark.parametrize("bad_url", ["file:///etc/passwd", "-K /tmp/x", "ftp://example.org/a"])
def test_fetch_html_rejects_non_http_urls(bad_url: str) -> None:
    with pytest.raises(ValueError, match="unsupported URL"):
        engine.fetch_html(bad_url)


def test_extract_pipeline(
    post_html: str,
    source_md: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    fake_render: None,
    fake_download: None,
) -> None:
    monkeypatch.setattr(engine, "fetch_html", lambda url: post_html)
    out = tmp_path / SLUG
    manifest = engine.extract(
        POST_URL, out, source_md, "https://github.com/OpenADMET/pxr-challenge-tabicl"
    )
    assert manifest["figures"] == [
        "01-fig1-graph-neural-network-implementation.png",
        "02-fig2-dimensionality-reduction-impact.png",
    ]
    assert manifest["hero"] == "00-hero-pca-chemeleon-tabicl.jpg"
    for name in [manifest["hero"]] + manifest["figures"]:
        assert (out / name).exists()
    markdown = (out / "are-tabular-foundation-models-all-you-need.md").read_text()
    assert markdown.startswith("# Are tabular foundation models all you need?")
    assert "**DOI:** pending" in markdown
    assert "paste" not in markdown
    fig1 = markdown.index("](01-fig1-graph-neural-network-implementation.png)")
    fig2 = markdown.index("](02-fig2-dimensionality-reduction-impact.png)")
    cap1 = markdown.index("\n**Figure 1.")
    assert fig1 < cap1 < fig2
    assert markdown.count("static snapshots") == 1


def test_extract_static_and_mixed_figures_preserves_extensions_and_order(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    fake_render: None,
    fake_download: None,
) -> None:
    html = (
        '<html><head><meta property="og:title" content="Mixed post">'
        '<meta property="og:image" content="https://cdn.example.org/size/w1000/hero.png">'
        '</head><body><div class="gh-content">'
        "<p>Intro.</p>"
        '<figure class="kg-card kg-image-card">'
        '<img src="https://cdn.example.org/size/w800/arch.webp">'
        "</figure>"
        "<p><strong>Figure 1. Architecture overview.</strong></p>"
        '<script>Plotly.newPlot("plot-2", [{"x":[1],"y":[2]}], {});</script>'
        "<p><strong>Figure 2. Training curve.</strong></p>"
        "</div></body></html>"
    )
    md = tmp_path / "post.md"
    md.write_text(
        "# Mixed post\n\nIntro.\n\n"
        "**Figure 1. Architecture overview.**\n\n"
        "**Figure 2. Training curve.**\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(engine, "fetch_html", lambda url: html)
    out = tmp_path / "mixed-post"

    manifest = engine.extract("https://example.org/mixed-post/", out, md, "")

    assert manifest["hero"] == "00-hero-hero.png"
    assert manifest["figures"] == [
        "01-fig1-architecture-overview.webp",
        "02-fig2-training-curve.png",
    ]
    text = (out / "mixed-post.md").read_text(encoding="utf-8")
    assert "**Authors:**" not in text
    assert "**DOI:**" not in text
    assert "static snapshots" in text


def test_extract_static_only_post_omits_plotly_snapshot_note(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    fake_download: None,
) -> None:
    html = (
        '<html><head><meta property="og:title" content="Static post"></head>'
        '<body><div class="gh-content">'
        '<figure class="kg-card kg-image-card">'
        '<img src="https://cdn.example.org/diagram.svg">'
        "</figure>"
        "<p><strong>Figure 1. System diagram.</strong></p>"
        "</div></body></html>"
    )
    md = tmp_path / "static.md"
    md.write_text("# Static post\n\n**Figure 1. System diagram.**\n", encoding="utf-8")
    monkeypatch.setattr(engine, "fetch_html", lambda url: html)
    out = tmp_path / "static-post"

    manifest = engine.extract("https://example.org/static-post/", out, md, "")

    assert manifest["figures"] == ["01-fig1-system-diagram.svg"]
    text = (out / "static-post.md").read_text(encoding="utf-8")
    assert "static snapshots" not in text


def test_extract_prose_only_post_succeeds_without_figures(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    html = (
        '<html><head><meta property="og:title" content="Notes"></head>'
        '<body><section class="gh-content"><p>Just words.</p></section></body></html>'
    )
    md = tmp_path / "notes.md"
    md.write_text("# Notes\n\nJust words.\n", encoding="utf-8")
    monkeypatch.setattr(engine, "fetch_html", lambda url: html)
    out = tmp_path / "notes"

    manifest = engine.extract("https://example.org/notes/", out, md, "")

    assert manifest["figures"] == []
    assert manifest["hero"] == ""
    assert (out / "notes.md").read_text(encoding="utf-8") == "# Notes\n\nJust words.\n"


def test_extract_caption_mismatch_raises(
    post_html: str,
    source_md: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    fake_render: None,
    fake_download: None,
) -> None:
    broken = post_html.replace("Figure 2.", "Table 2.")
    monkeypatch.setattr(engine, "fetch_html", lambda url: broken)
    out = tmp_path / "broken"
    with pytest.raises(ValueError, match="2 plot embeds, 1 figure captions"):
        engine.extract(POST_URL, out, source_md, "")


def test_manifest_records_post_provenance(
    post_html: str,
    source_md: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    fake_render: None,
    fake_download: None,
) -> None:
    monkeypatch.setattr(engine, "fetch_html", lambda url: post_html)
    out = tmp_path / SLUG
    engine.extract(POST_URL, out, source_md, "https://github.com/OpenADMET/pxr-challenge-tabicl")
    manifest = json.loads((tmp_path / f"{SLUG}.manifest.json").read_text())
    assert manifest["post_url"] == POST_URL
    assert manifest["title"] == "Are tabular foundation models all you need?"
    assert manifest["markdown"] == f"{SLUG}.md"
    # Release folder contains Markdown plus images only, no manifest inside
    assert not (out / "manifest.json").exists()
