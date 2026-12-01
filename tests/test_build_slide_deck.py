"""Tests for the deck builder and verifier shipped with the build-slide-deck skill."""

from __future__ import annotations

import base64
import importlib.util
import shutil
import sys
import types
import zipfile
from pathlib import Path

import pytest

REPO = Path(__file__).parents[1]
SKILL = REPO / "shared/skills/build-slide-deck"

# Minimal valid 1x1 RGB PNG fixture
TINY_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR4nGP4z8AAAAMBAQDJ/pLvAAAAAElFTkSuQmCC"
)


def _load_deck_module() -> types.ModuleType:
    spec = importlib.util.spec_from_file_location("build_slide_deck_cli", SKILL / "scripts/deck.py")
    if spec is None or spec.loader is None:
        raise ImportError("build-slide-deck script not found")
    module = importlib.util.module_from_spec(spec)

    # Register before executing so dataclasses can resolve the module namespace
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


deck = _load_deck_module()


def _write_sample_deck(
    root: Path,
    *,
    include_cover: bool = True,
    palette_bg: str = "#2e3440",
    slide_title: str = "Active voice takeaway for slide one",
) -> Path:
    """Create a complete scratch deck folder with tiny PNG assets."""
    deck.init_deck(root)
    (root / "assets/png/slide00_title.png").write_bytes(TINY_PNG)
    (root / "assets/png/slide01_setup.png").write_bytes(TINY_PNG)
    (root / "assets/png/slide02_method.png").write_bytes(TINY_PNG)

    cover_block = (
        "cover:\n"
        "  slide: 0\n"
        '  badge: "TEAM  ·  DEMO"\n'
        "  image: slide00_title.png\n"
        "  accent: accent_alt\n"
        if include_cover
        else "cover: null\n"
    )
    manifest = (
        "title: Sample Briefing\n"
        "subtitle: Verified visual deck\n"
        "output: dist/sample.pptx\n"
        "fonts:\n"
        "  sans: Helvetica Neue\n"
        "  mono: Menlo\n"
        "palette:\n"
        f'  bg: "{palette_bg}"\n'
        '  bg_deep: "#242933"\n'
        '  bg_card: "#3b4252"\n'
        '  border: "#4c566a"\n'
        '  fg: "#eceff4"\n'
        '  muted: "#d8dee9"\n'
        '  comment: "#81a1c1"\n'
        '  accent: "#88c0d0"\n'
        '  accent_alt: "#a3be8c"\n'
        f"{cover_block}"
        "slides:\n"
        "  - slide: 1\n"
        "    tag: SETUP\n"
        "    image: slide01_setup.png\n"
        "    accent: accent\n"
        "  - slide: 2\n"
        "    tag: METHOD\n"
        "    image: slide02_method.png\n"
        '    accent: "#ebcb8b"\n'
        "    caption: Custom contact-sheet caption.\n"
    )
    (root / "deck.yaml").write_text(manifest, encoding="utf-8")

    notes = (
        "# Speaker Notes\n\n"
        "## Slide 0: Cover\n"
        "**Title:** Sample Briefing\n"
        "**Subtitle:** Verified visual deck\n\n"
        "- Cover talking point with `code` and K<sub>p,uu</sub>.\n\n"
        "## Slide 1: Setup\n"
        f"**Title:** {slide_title}\n\n"
        "- First setup point.\n"
        "- Second setup point.\n\n"
        "## Slide 2: Method\n"
        "**Title:** Second slide explains the method cleanly\n\n"
        "- Method talking point.\n"
    )
    (root / "notes/speaker_notes.md").write_text(notes, encoding="utf-8")
    return root


def _write_synthetic_pptx(
    path: Path,
    *,
    include_notes_master_id_lst: bool = False,
    stale_screen_type: bool = True,
    notes_text: str = "First setup point.",
    include_image_rel: bool = True,
) -> Path:
    """Write a minimal synthetic OOXML PPTX archive for patching and checker tests."""
    p_ns = deck.P_NS
    a_ns = deck.A_NS
    r_ns = deck.R_NS
    rel_ns = deck.REL_NS

    nm_block = (
        '<p:notesMasterIdLst><p:notesMasterId r:id="rId3"/></p:notesMasterIdLst>'
        if include_notes_master_id_lst
        else ""
    )
    sld_sz_attr = ' type="screen4x3"' if stale_screen_type else ""
    presentation_xml = (
        '<?xml version="1.0" encoding="utf-8"?>'
        f'<p:presentation xmlns:a="{a_ns}" xmlns:p="{p_ns}" xmlns:r="{r_ns}">'
        '<p:sldMasterIdLst><p:sldMasterId id="2147483648" r:id="rId1"/></p:sldMasterIdLst>'
        f"{nm_block}"
        '<p:sldIdLst><p:sldId id="256" r:id="rId2"/></p:sldIdLst>'
        f'<p:sldSz cx="12192000" cy="6858000"{sld_sz_attr}/>'
        "</p:presentation>"
    )
    sm_rel = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideMaster"
    sl_rel = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/slide"
    pres_rels_xml = (
        '<?xml version="1.0" encoding="utf-8"?>'
        f'<Relationships xmlns="{rel_ns}">'
        f'<Relationship Id="rId1" Type="{sm_rel}" Target="slideMasters/slideMaster1.xml"/>'
        f'<Relationship Id="rId2" Type="{sl_rel}" Target="slides/slide1.xml"/>'
        f'<Relationship Id="rId3" Type="{deck.NOTES_MASTER_REL}" '
        'Target="notesMasters/notesMaster1.xml"/>'
        "</Relationships>"
    )
    slide_xml = f'<?xml version="1.0" encoding="utf-8"?><p:sld xmlns:p="{p_ns}"/>'
    img_rel = (
        f'<Relationship Id="rId1" Type="{deck.IMAGE_REL}" Target="../media/image1.png"/>'
        if include_image_rel
        else ""
    )
    slide_rels_xml = (
        '<?xml version="1.0" encoding="utf-8"?>'
        f'<Relationships xmlns="{rel_ns}">'
        f"{img_rel}"
        f'<Relationship Id="rId2" Type="{deck.NOTES_SLIDE_REL}" '
        'Target="../notesSlides/notesSlide1.xml"/>'
        "</Relationships>"
    )
    notes_xml = (
        '<?xml version="1.0" encoding="utf-8"?>'
        f'<p:notes xmlns:a="{a_ns}" xmlns:p="{p_ns}">'
        "<p:cSld><p:spTree><p:sp>"
        '<p:nvSpPr><p:nvPr><p:ph type="body"/></p:nvPr></p:nvSpPr>'
        f"<p:txBody><a:p><a:r><a:t>{notes_text}</a:t></a:r></a:p></p:txBody>"
        "</p:sp></p:spTree></p:cSld>"
        "</p:notes>"
    )

    with zipfile.ZipFile(path, "w") as zout:
        zout.writestr("ppt/presentation.xml", presentation_xml)
        zout.writestr("ppt/_rels/presentation.xml.rels", pres_rels_xml)
        zout.writestr("ppt/slides/slide1.xml", slide_xml)
        zout.writestr("ppt/slides/_rels/slide1.xml.rels", slide_rels_xml)
        zout.writestr("ppt/notesSlides/notesSlide1.xml", notes_xml)
    return path


@pytest.mark.parametrize(
    ("raw", "expected"),
    [("#282A36", "#282a36"), (" #f8f8f2 ", "#f8f8f2"), ("#00FF10", "#00ff10")],
)
def test_normalize_hex_accepts_six_digit_colors(raw: str, expected: str) -> None:
    assert deck.normalize_hex(raw, "bg") == expected


@pytest.mark.parametrize("raw", ["282a36", "#fff", "#gggggg", "purple", ""])
def test_normalize_hex_rejects_malformed_values(raw: str) -> None:
    with pytest.raises(ValueError, match="#RRGGBB"):
        deck.normalize_hex(raw, "bg")


def test_resolve_within_rejects_absolute_and_parent_escape(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="relative"):
        deck.resolve_within(tmp_path, "/etc/passwd", "output")

    with pytest.raises(ValueError, match="escapes"):
        deck.resolve_within(tmp_path, "../outside.pptx", "output")


def test_parse_speaker_notes_strips_inline_markup_and_joins_bullets(tmp_path: Path) -> None:
    notes_path = tmp_path / "speaker_notes.md"
    notes_path.write_text(
        "## Slide 1: Intro\n"
        "**Title:** Barrier blocks most drugs\n"
        "**Subtitle:** Context\n\n"
        "- Measured K<sub>p,uu</sub> in `rat` brain.\n"
        "- Second <b>key</b> point.\n",
        encoding="utf-8",
    )

    parsed = deck.parse_speaker_notes(notes_path)

    assert parsed[1].title == "Barrier blocks most drugs"
    assert parsed[1].subtitle == "Context"
    assert parsed[1].text == "Measured Kp,uu in rat brain.\n\nSecond key point."


def test_parse_speaker_notes_keeps_wrapped_bullets_and_plain_paragraphs(tmp_path: Path) -> None:
    notes_path = tmp_path / "speaker_notes.md"
    notes_path.write_text(
        "## Slide 1: Intro\n"
        "**Title:** Barrier blocks most drugs\n\n"
        "- First point wraps onto\n"
        "  an indented second line.\n"
        "- Second point continues\n"
        "without indentation.\n"
        "  - Nested point.\n\n"
        "A plain paragraph that\n"
        "spans two lines.\n",
        encoding="utf-8",
    )

    parsed = deck.parse_speaker_notes(notes_path)

    assert parsed[1].paragraphs == (
        "First point wraps onto an indented second line.",
        "Second point continues without indentation.",
        "Nested point.",
        "A plain paragraph that spans two lines.",
    )


def test_parse_speaker_notes_rejects_duplicate_slide_numbers(tmp_path: Path) -> None:
    notes_path = tmp_path / "speaker_notes.md"
    notes_path.write_text(
        "## Slide 1: First\n**Title:** A\n\n## Slide 1: Duplicate\n**Title:** B\n",
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="Duplicate section for Slide 1"):
        deck.parse_speaker_notes(notes_path)


def test_load_manifest_resolves_accents_and_default_footers(tmp_path: Path) -> None:
    root = _write_sample_deck(tmp_path)

    spec = deck.load_manifest(root)

    assert spec.cover is not None
    assert spec.cover.accent == "#a3be8c"
    assert [s.footer for s in spec.slides] == ["01 / 02", "02 / 02"]
    assert [s.accent for s in spec.slides] == ["#88c0d0", "#ebcb8b"]


def test_load_manifest_rejects_duplicate_slide_numbers(tmp_path: Path) -> None:
    deck.init_deck(tmp_path)
    (tmp_path / "deck.yaml").write_text(
        "title: Dup\ncover:\n  slide: 1\n  image: a.png\nslides:\n  - slide: 1\n    image: b.png\n",
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="Duplicate slide number 1"):
        deck.load_manifest(tmp_path)


def test_init_deck_preserves_existing_files_unless_forced(tmp_path: Path) -> None:
    deck.init_deck(tmp_path)
    manifest = tmp_path / "deck.yaml"
    manifest.write_text("title: Custom\n", encoding="utf-8")

    deck.init_deck(tmp_path, force=False)
    assert manifest.read_text(encoding="utf-8") == "title: Custom\n"

    deck.init_deck(tmp_path, force=True)
    assert "Deck Title" in manifest.read_text(encoding="utf-8")


def test_patch_ooxml_for_keynote_fixes_missing_notes_master_and_screen_type(tmp_path: Path) -> None:
    pptx_path = _write_synthetic_pptx(
        tmp_path / "broken.pptx",
        include_notes_master_id_lst=False,
        stale_screen_type=True,
    )

    before = [f.message for f in deck.check_pptx_archive(pptx_path, [(1, "First setup point.")])]
    assert any("screen4x3" in msg for msg in before)
    assert any("notesMasterIdLst" in msg for msg in before)

    deck.patch_ooxml_for_keynote(pptx_path)
    deck.patch_ooxml_for_keynote(pptx_path)

    after = deck.check_pptx_archive(pptx_path, [(1, "First setup point.")])
    assert after == []

    with zipfile.ZipFile(pptx_path, "r") as zin:
        root = deck._safe_xml_fromstring(zin.read("ppt/presentation.xml"))
    tags = [child.tag for child in root]
    assert tags.count(f"{{{deck.P_NS}}}notesMasterIdLst") == 1
    assert tags.index(f"{{{deck.P_NS}}}notesMasterIdLst") == (
        tags.index(f"{{{deck.P_NS}}}sldMasterIdLst") + 1
    )


def test_check_pptx_archive_catches_notes_drift_and_missing_image(tmp_path: Path) -> None:
    pptx_path = _write_synthetic_pptx(
        tmp_path / "drifted.pptx",
        include_notes_master_id_lst=True,
        stale_screen_type=False,
        notes_text="Stale notes.",
        include_image_rel=False,
    )

    messages = [f.message for f in deck.check_pptx_archive(pptx_path, [(1, "Fresh notes.")])]

    assert any("has no image" in msg for msg in messages)
    assert any("speaker notes differ" in msg for msg in messages)


def test_safe_xml_rejects_doctype_declarations() -> None:
    payload = b'<!DOCTYPE foo [<!ENTITY xxe "bad">]><root/>'

    with pytest.raises(ValueError, match="DOCTYPE"):
        deck._safe_xml_fromstring(payload)


def test_build_preview_applies_palette_and_escapes_html(tmp_path: Path) -> None:
    root = _write_sample_deck(
        tmp_path,
        palette_bg="#fbf1c7",
        slide_title="Compare <A & B> directly on one axis",
    )

    html_path = deck.build_preview(root)
    html = html_path.read_text(encoding="utf-8")

    assert "--bg: #fbf1c7;" in html
    assert "Compare &lt;A &amp; B&gt; directly on one axis" in html
    assert "First setup point." in html
    assert "Custom contact-sheet caption." in html
    assert "data:image/png;base64," in html


def test_check_deck_warns_on_long_title_and_strict_mode_exits_nonzero(tmp_path: Path) -> None:
    long_title = (
        "This active-voice takeaway title intentionally exceeds seventy-five characters total"
    )
    root = _write_sample_deck(tmp_path, slide_title=long_title)

    assert deck.main(["check", str(root)]) == 0
    assert deck.main(["check", str(root), "--strict"]) == 1


def test_check_deck_errors_on_missing_png(tmp_path: Path) -> None:
    root = _write_sample_deck(tmp_path)
    (root / "assets/png/slide02_method.png").unlink()

    findings = deck.check_deck(root)

    assert any(f.level == "error" and "slide02_method.png" in f.message for f in findings)
    assert deck.main(["check", str(root)]) == 1


def test_render_svgs_rasterizes_viewbox_at_scale(tmp_path: Path) -> None:
    if shutil.which("rsvg-convert") is None:
        pytest.skip("rsvg-convert not installed")
    deck.init_deck(tmp_path)
    svg = tmp_path / "assets/svg/slide01_setup.svg"
    svg.write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 50">'
        '<rect width="100" height="50" fill="#282a36"/></svg>',
        encoding="utf-8",
    )

    outputs = deck.render_svgs(tmp_path, scale=2)

    assert outputs == [tmp_path / "assets/png/slide01_setup.png"]
    assert outputs[0].read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"


def test_build_pptx_end_to_end_passes_keynote_and_notes_checks(tmp_path: Path) -> None:
    pytest.importorskip("pptx")
    root = _write_sample_deck(tmp_path, include_cover=True)

    pptx_path = deck.build_pptx(root)
    findings = deck.check_deck(root)

    assert pptx_path == root / "dist/sample.pptx"
    assert findings == []


def test_build_pptx_supports_deck_without_cover_slide(tmp_path: Path) -> None:
    pytest.importorskip("pptx")
    root = _write_sample_deck(tmp_path, include_cover=False)

    pptx_path = deck.build_pptx(root)
    findings = deck.check_deck(root)

    assert pptx_path.exists()
    assert [f for f in findings if f.level == "error"] == []
