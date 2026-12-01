"""Tests for the deck builder and verifier shipped with the build-slide-deck skill."""

from __future__ import annotations

import functools
import importlib.util
import io
import shutil
import struct
import sys
import types
import zipfile
import zlib
from pathlib import Path

import pytest

REPO = Path(__file__).parents[1]
SKILL = REPO / "shared/skills/build-slide-deck"

# Pixel sizes matching the cover (16:9) and content (12.60 x 5.83 in) slots
COVER_SIZE = (1600, 900)
CONTENT_SIZE = (1440, 666)


def _png_chunk(kind: bytes, data: bytes) -> bytes:
    """Frame one PNG chunk with its length and CRC."""
    crc = struct.pack(">I", zlib.crc32(kind + data))
    return struct.pack(">I", len(data)) + kind + data + crc


@functools.cache
def _solid_png(width: int, height: int) -> bytes:
    """Build a valid single-color RGB PNG with the standard library."""
    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    rows = (b"\x00" + b"\x28\x2a\x36" * width) * height
    return (
        b"\x89PNG\r\n\x1a\n"
        + _png_chunk(b"IHDR", header)
        + _png_chunk(b"IDAT", zlib.compress(rows))
        + _png_chunk(b"IEND", b"")
    )


def _gif_header(width: int, height: int) -> bytes:
    """Build the GIF signature and logical screen size, enough for size checks."""
    return b"GIF89a" + struct.pack("<HH", width, height) + b"\x00\x00\x00;"


def _jpeg_header(width: int, height: int) -> bytes:
    """Build a JPEG start marker, an APP0 segment, and a baseline SOF0 segment."""
    app0 = b"\xff\xe0" + struct.pack(">H", 16) + b"JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00"
    sof0 = b"\xff\xc0" + struct.pack(">HBHHB", 11, 8, height, width, 1) + b"\x01\x11\x00"
    return b"\xff\xd8" + app0 + sof0 + b"\xff\xd9"


def _png_size(path: Path) -> tuple[int, int]:
    """Read width and height from a PNG file's IHDR chunk."""
    width, height = struct.unpack(">II", path.read_bytes()[16:24])
    return width, height


def _require_cairosvg() -> None:
    """Skip unless cairosvg and its native cairo library both load."""
    try:
        importlib.import_module("cairosvg")
    except (ImportError, OSError) as exc:
        pytest.skip(f"cairosvg unavailable: {exc}")


def _has_rasterizer() -> bool:
    """Report whether rsvg-convert or a loadable cairosvg is available."""
    if shutil.which("rsvg-convert") is not None:
        return True
    try:
        importlib.import_module("cairosvg")
    except (ImportError, OSError):
        return False
    return True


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
    """Create a complete scratch deck folder with slot-sized PNG assets."""
    deck.init_deck(root)
    (root / "assets/png/slide00_title.png").write_bytes(_solid_png(*COVER_SIZE))
    (root / "assets/png/slide01_setup.png").write_bytes(_solid_png(*CONTENT_SIZE))
    (root / "assets/png/slide02_method.png").write_bytes(_solid_png(*CONTENT_SIZE))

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
    assert _png_size(outputs[0]) == (200, 100)


def test_render_svgs_falls_back_to_cairosvg(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _require_cairosvg()
    monkeypatch.setattr(deck.shutil, "which", lambda _name: None)
    deck.init_deck(tmp_path)
    (tmp_path / "assets/svg/slide01_setup.svg").write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 50">'
        '<rect width="100" height="50" fill="#282a36"/></svg>',
        encoding="utf-8",
    )

    outputs = deck.render_svgs(tmp_path, scale=3)

    assert _png_size(outputs[0]) == (300, 150)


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


def _swap_image(root: Path, old: str, new: str, data: bytes) -> None:
    """Point one manifest image at a new file written with the given bytes."""
    (root / "assets/png" / new).write_bytes(data)
    manifest = root / "deck.yaml"
    manifest.write_text(manifest.read_text(encoding="utf-8").replace(old, new), encoding="utf-8")


@pytest.mark.parametrize(
    ("filename", "data_uri"),
    [
        ("slide01_setup.png", "data:image/png;base64,"),
        ("slide01_setup.gif", "data:image/gif;base64,"),
        ("slide01_setup.jpg", "data:image/jpeg;base64,"),
        ("slide01_setup.JPEG", "data:image/jpeg;base64,"),
    ],
)
def test_build_preview_labels_each_image_type(tmp_path: Path, filename: str, data_uri: str) -> None:
    root = _write_sample_deck(tmp_path)
    _swap_image(root, "slide01_setup.png", filename, _solid_png(*CONTENT_SIZE))

    html = deck.build_preview(root).read_text(encoding="utf-8")

    assert data_uri in html


def test_load_manifest_rejects_unsupported_image_type(tmp_path: Path) -> None:
    root = _write_sample_deck(tmp_path)
    _swap_image(root, "slide01_setup.png", "slide01_setup.webp", b"RIFF")

    with pytest.raises(ValueError, match=r"\.webp"):
        deck.load_manifest(root)
    assert any(f.level == "error" and ".webp" in f.message for f in deck.check_deck(root))


def test_check_deck_warns_when_media_exceeds_budget(tmp_path: Path) -> None:
    root = _write_sample_deck(tmp_path)

    findings = deck.check_deck(root, max_media_mib=0.001)

    warnings = [f.message for f in findings if f.level == "warning" and "MiB" in f.message]
    assert len(warnings) == 1
    assert "slide00_title.png" in warnings[0]


@pytest.mark.parametrize(
    ("old", "new", "data", "flagged"),
    [
        ("slide01_setup.png", "slide01_setup.png", _solid_png(*COVER_SIZE), "Slide 1"),
        ("slide00_title.png", "slide00_title.png", _solid_png(*CONTENT_SIZE), "Cover"),
        ("slide01_setup.png", "slide01_setup.jpg", _jpeg_header(*COVER_SIZE), "Slide 1"),
        ("slide00_title.png", "slide00_title.gif", _gif_header(1000, 1000), "Cover"),
    ],
    ids=["16x9-on-content", "content-on-cover", "jpeg-16x9-on-content", "square-gif-cover"],
)
def test_check_deck_warns_when_image_aspect_misses_its_slot(
    tmp_path: Path, old: str, new: str, data: bytes, flagged: str
) -> None:
    root = _write_sample_deck(tmp_path)
    _swap_image(root, old, new, data)

    findings = deck.check_deck(root)

    aspect = [f.message for f in findings if f.level == "warning" and "aspect" in f.message]
    assert len(aspect) == 1
    assert aspect[0].startswith(flagged)


@pytest.mark.parametrize(
    ("old", "new", "data"),
    [
        ("slide01_setup.png", "slide01_setup.gif", _gif_header(*CONTENT_SIZE)),
        ("slide00_title.png", "slide00_title.jpg", _jpeg_header(*COVER_SIZE)),
    ],
    ids=["content-gif", "cover-jpeg"],
)
def test_check_deck_accepts_images_matching_their_slot(
    tmp_path: Path, old: str, new: str, data: bytes
) -> None:
    root = _write_sample_deck(tmp_path)
    _swap_image(root, old, new, data)

    findings = deck.check_deck(root)

    assert [f for f in findings if "aspect" in f.message] == []


def test_build_pptx_keeps_every_frame_of_a_gif_cover(tmp_path: Path) -> None:
    pytest.importorskip("pptx")
    image_mod = pytest.importorskip("PIL.Image")
    root = _write_sample_deck(tmp_path)
    frames = [image_mod.new("RGB", COVER_SIZE, color) for color in ("#282a36", "#6272a4")]
    buffer = io.BytesIO()
    frames[0].save(buffer, format="GIF", save_all=True, append_images=frames[1:], loop=0)
    _swap_image(root, "slide00_title.png", "slide00_title.gif", buffer.getvalue())

    deck.build_pptx(root)
    findings = deck.check_deck(root)

    with zipfile.ZipFile(root / "dist/sample.pptx") as archive:
        gif_parts = [n for n in archive.namelist() if n.endswith(".gif")]
        with image_mod.open(io.BytesIO(archive.read(gif_parts[0]))) as embedded:
            n_frames = getattr(embedded, "n_frames", 1)
    assert len(gif_parts) == 1
    assert n_frames == 2
    assert findings == []


FIGURE_TEMPLATE = """\
import math
from dataclasses import dataclass

{imports}
from palette import BG, FG


@dataclass(frozen=True)
class Square:
    x: float
    y: float


def build_frame(t):
    square = Square(x={x}, y={y})
    return (
        '{prolog}<svg xmlns="http://www.w3.org/2000/svg"{viewbox}>'
        {background}
        f'<rect x="{{square.x:.2f}}" y="{{square.y:.2f}}" width="10" height="10" fill="{{FG}}"/>'
        '</svg>'
    )
"""

CIRCLE = ("235 + 100 * math.cos(2 * math.pi * t)", "106 + 80 * math.sin(2 * math.pi * t)")
LINEAR = ("40 + 400 * t", "106")


def _write_figure(
    root: Path,
    motion: tuple[str, str] = CIRCLE,
    *,
    imports: str = "",
    prolog: str = "",
    viewbox: str = ' viewBox="0 0 480 222"',
    background: bool = True,
) -> str:
    """Write a figure module and its sibling palette into src/figures/."""
    figures = root / "src/figures"
    (figures / "palette.py").write_text('BG = "#282a36"\nFG = "#f8f8f2"\n', encoding="utf-8")
    fill = 'f\'<rect width="480" height="222" fill="{BG}"/>\'' if background else ""
    source = FIGURE_TEMPLATE.format(
        imports=imports,
        x=motion[0],
        y=motion[1],
        prolog=prolog,
        viewbox=viewbox,
        background=fill,
    )
    (figures / "motion.py").write_text(source, encoding="utf-8")
    return "src/figures/motion.py"


@pytest.fixture
def animated_deck(tmp_path: Path) -> Path:
    """Create a sample deck, skipping when Pillow or an SVG rasterizer is missing."""
    pytest.importorskip("PIL")
    if not _has_rasterizer():
        pytest.skip("no SVG rasterizer installed")
    return _write_sample_deck(tmp_path)


def test_animate_writes_a_looping_gif_at_viewbox_size(animated_deck: Path) -> None:
    from PIL import Image

    module = _write_figure(animated_deck)

    result = deck.animate_slide(animated_deck, module, name="cover_motion", frames=6)

    assert result.gif == animated_deck / "assets/png/cover_motion.gif"
    with Image.open(result.gif) as gif:
        assert gif.size == (480, 222)
        assert getattr(gif, "n_frames", 1) == 6
        assert gif.info["loop"] == 0
    assert result.seam_ok


def test_animate_spreads_frame_delays_to_match_fps(animated_deck: Path) -> None:
    from PIL import Image

    module = _write_figure(animated_deck)

    result = deck.animate_slide(animated_deck, module, name="cover_motion", frames=6, fps=15)

    delays = []
    with Image.open(result.gif) as gif:
        for index in range(getattr(gif, "n_frames", 1)):
            gif.seek(index)
            delays.append(gif.info["duration"])
    assert delays == [70, 60, 70, 70, 60, 70]


def test_animate_writes_marked_master_and_sample_frames(animated_deck: Path) -> None:
    module = _write_figure(animated_deck)

    result = deck.animate_slide(animated_deck, module, name="cover_motion", frames=6)

    master = (animated_deck / "assets/svg/cover_motion.svg").read_text(encoding="utf-8")
    assert result.master == animated_deck / "assets/svg/cover_motion.svg"
    assert master.startswith(deck.GENERATED_MARKER)
    assert [p.name for p in result.samples] == ["frame_000.png", "frame_002.png", "frame_004.png"]
    assert all(p.parent == animated_deck / "dist/cover_motion_frames" for p in result.samples)


def test_animate_restores_import_state_and_keeps_outside_modules(animated_deck: Path) -> None:
    numpy = pytest.importorskip("numpy")
    module = _write_figure(animated_deck, imports="import numpy")
    path_before = list(sys.path)

    deck.animate_slide(animated_deck, module, name="cover_motion", frames=3)

    assert sys.path == path_before
    assert "palette" not in sys.modules
    assert not [key for key in sys.modules if key.startswith("_deck_animate_")]
    assert sys.modules["numpy"] is numpy


@pytest.mark.parametrize("frames", [4, 48])
def test_animate_flags_motion_that_jumps_at_the_loop_point(
    animated_deck: Path, frames: int
) -> None:
    module = _write_figure(animated_deck, LINEAR)

    result = deck.animate_slide(animated_deck, module, name="cover_motion", frames=frames)

    assert not result.seam_ok
    assert result.seam_before >= 150


@pytest.mark.parametrize("frames", [3, 48])
def test_animate_passes_smooth_periodic_motion(animated_deck: Path, frames: int) -> None:
    module = _write_figure(animated_deck, CIRCLE)

    result = deck.animate_slide(animated_deck, module, name="cover_motion", frames=frames)

    assert result.seam_ok


def test_animate_marks_master_after_an_xml_declaration(animated_deck: Path) -> None:
    module = _write_figure(animated_deck, prolog='<?xml version="1.0" encoding="UTF-8"?>\\n')

    deck.animate_slide(animated_deck, module, name="cover_motion", frames=3)
    outputs = deck.render_svgs(animated_deck, scale=2)

    master = (animated_deck / "assets/svg/cover_motion.svg").read_text(encoding="utf-8")
    assert master.startswith("<?xml")
    assert deck.GENERATED_MARKER in master[:200]
    assert _png_size(outputs[0]) == (960, 444)


def test_animate_fills_transparent_areas_with_the_deck_background(animated_deck: Path) -> None:
    from PIL import Image

    module = _write_figure(animated_deck, background=False)

    result = deck.animate_slide(animated_deck, module, name="cover_motion", frames=3)

    with Image.open(result.gif) as gif:
        corner = gif.convert("RGB").getpixel((0, 0))
    expected = (0x2E, 0x34, 0x40)
    assert isinstance(corner, tuple)
    assert all(abs(a - b) <= 4 for a, b in zip(corner, expected, strict=True))


@pytest.mark.parametrize("name", ["../x", "a/b", "x.gif", "x\n", ""])
def test_animate_rejects_unsafe_output_names(animated_deck: Path, name: str) -> None:
    module = _write_figure(animated_deck)

    with pytest.raises(ValueError, match="name"):
        deck.animate_slide(animated_deck, module, name=name, frames=3)


@pytest.mark.parametrize(
    "options",
    [{"frames": 2}, {"fps": 0}, {"scale": 0}],
    ids=["frames", "fps", "scale"],
)
def test_animate_rejects_out_of_range_options(animated_deck: Path, options: dict[str, int]) -> None:
    module = _write_figure(animated_deck)
    settings = {"frames": 3, **options}

    with pytest.raises(ValueError, match=next(iter(options))):
        deck.animate_slide(animated_deck, module, name="cover_motion", **settings)


@pytest.mark.parametrize(
    ("module", "message"),
    [("../outside.py", "escapes"), ("src/figures/palette.txt", r"\.py")],
    ids=["outside-deck", "not-python"],
)
def test_animate_rejects_modules_outside_the_deck_or_not_python(
    animated_deck: Path, module: str, message: str
) -> None:
    _write_figure(animated_deck)
    (animated_deck / "src/figures/palette.txt").write_text("", encoding="utf-8")

    with pytest.raises(ValueError, match=message):
        deck.animate_slide(animated_deck, module, name="cover_motion", frames=3)


def test_animate_refuses_to_replace_a_hand_written_master(animated_deck: Path) -> None:
    module = _write_figure(animated_deck)
    master = animated_deck / "assets/svg/cover_motion.svg"
    master.write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 4 4"/>', encoding="utf-8"
    )

    with pytest.raises(FileExistsError, match="--force"):
        deck.animate_slide(animated_deck, module, name="cover_motion", frames=3)
    deck.animate_slide(animated_deck, module, name="cover_motion", frames=3, force=True)

    assert master.read_text(encoding="utf-8").startswith(deck.GENERATED_MARKER)


def test_animate_replaces_its_own_or_identical_masters(animated_deck: Path) -> None:
    module = _write_figure(animated_deck)
    master = animated_deck / "assets/svg/cover_motion.svg"
    deck.animate_slide(animated_deck, module, name="cover_motion", frames=3)
    deck.animate_slide(animated_deck, module, name="cover_motion", frames=3)
    unmarked = master.read_text(encoding="utf-8").replace(deck.GENERATED_MARKER, "", 1)
    master.write_text(unmarked, encoding="utf-8")

    deck.animate_slide(animated_deck, module, name="cover_motion", frames=3)

    assert master.read_text(encoding="utf-8").startswith(deck.GENERATED_MARKER)


def test_animate_rejects_a_master_without_viewbox(animated_deck: Path) -> None:
    module = _write_figure(animated_deck, viewbox=' width="480" height="222"')

    with pytest.raises(ValueError, match="viewBox"):
        deck.animate_slide(animated_deck, module, name="cover_motion", frames=3)


def test_animate_rejects_frames_that_are_not_text(animated_deck: Path) -> None:
    figures = animated_deck / "src/figures"
    (figures / "motion.py").write_text(
        "def build_frame(t):\n    return b'<svg/>'\n", encoding="utf-8"
    )

    with pytest.raises(TypeError, match="str"):
        deck.animate_slide(animated_deck, "src/figures/motion.py", name="cover_motion", frames=3)


def test_animate_cli_reports_the_gif(
    animated_deck: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    module = _write_figure(animated_deck)

    code = deck.main(
        ["animate", str(animated_deck), module, "--name", "cover_motion", "--frames", "3"]
    )

    assert code == 0
    assert "cover_motion.gif" in capsys.readouterr().out
