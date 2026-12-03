"""Tests for the deck builder and verifier shipped with the build-slide-deck skill."""

from __future__ import annotations

import functools
import importlib.util
import io
import shutil
import struct
import subprocess
import sys
import types
import zipfile
import zlib
from pathlib import Path
from typing import Any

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
    """Skip unless cairosvg and its native cairo library load."""
    try:
        importlib.import_module("cairosvg")
    except (ImportError, OSError) as exc:
        pytest.skip(f"cairosvg unavailable: {exc}")


def _has_rasterizer() -> bool:
    """Report whether rsvg-convert, or a cairosvg that loads, is available."""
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


WEBP_BYTES = b"RIFF\x1a\x00\x00\x00WEBPVP8 "


def _encoded_image(fmt: str, size: tuple[int, int]) -> bytes:
    """Encode a solid image with Pillow, skipping the test when Pillow is missing."""
    image_mod = pytest.importorskip("PIL.Image")
    buffer = io.BytesIO()
    image_mod.new("RGB", size, "#282a36").save(buffer, format=fmt)
    return buffer.getvalue()


@pytest.mark.parametrize(
    ("filename", "data", "data_uri"),
    [
        ("slide01_setup.png", _solid_png(*CONTENT_SIZE), "data:image/png;base64,"),
        ("slide01_setup.gif", _gif_header(*CONTENT_SIZE), "data:image/gif;base64,"),
        ("slide01_setup.jpg", _jpeg_header(*CONTENT_SIZE), "data:image/jpeg;base64,"),
        ("slide01_setup.JPEG", _jpeg_header(*CONTENT_SIZE), "data:image/jpeg;base64,"),
    ],
    ids=["png", "gif", "jpg", "uppercase-jpeg"],
)
def test_build_preview_labels_each_image_type(
    tmp_path: Path, filename: str, data: bytes, data_uri: str
) -> None:
    root = _write_sample_deck(tmp_path)
    _swap_image(root, "slide01_setup.png", filename, data)

    html = deck.build_preview(root).read_text(encoding="utf-8")

    assert data_uri in html


@pytest.mark.parametrize(
    ("data", "size"),
    [
        (_solid_png(*CONTENT_SIZE), CONTENT_SIZE),
        (_gif_header(*COVER_SIZE), COVER_SIZE),
        (_jpeg_header(*COVER_SIZE), COVER_SIZE),
    ],
    ids=["png", "gif", "jpeg"],
)
def test_image_header_reads_pixel_size_without_pillow(
    tmp_path: Path, data: bytes, size: tuple[int, int]
) -> None:
    path = tmp_path / "image.bin"
    path.write_bytes(data)

    header = deck._image_header(path)

    assert header is not None
    assert header[1] == size


def test_load_manifest_rejects_unsupported_image_type(tmp_path: Path) -> None:
    root = _write_sample_deck(tmp_path)
    _swap_image(root, "slide01_setup.png", "slide01_setup.webp", WEBP_BYTES)

    with pytest.raises(ValueError, match=r"\.webp"):
        deck.load_manifest(root)


def test_check_deck_reports_unsupported_image_type_as_error(tmp_path: Path) -> None:
    root = _write_sample_deck(tmp_path)
    _swap_image(root, "slide01_setup.png", "slide01_setup.webp", WEBP_BYTES)

    findings = deck.check_deck(root)

    assert any(f.level == "error" and ".webp" in f.message for f in findings)


@pytest.mark.parametrize(
    ("data", "problem"),
    [
        (WEBP_BYTES, "is not PNG, GIF, or JPEG data"),
        (_solid_png(*CONTENT_SIZE)[:20], "has a truncated or malformed image/png header"),
    ],
    ids=["webp-bytes", "short-header"],
)
def test_check_deck_errors_on_data_python_pptx_cannot_embed(
    tmp_path: Path, data: bytes, problem: str
) -> None:
    root = _write_sample_deck(tmp_path)
    _swap_image(root, "slide01_setup.png", "slide01_setup.png", data)

    findings = deck.check_deck(root)

    errors = [f.message for f in findings if f.level == "error"]
    assert errors == [f"Slide 1 image slide01_setup.png {problem}"]


def _png_with_header(header: bytes) -> bytes:
    """Build PNG bytes from a raw IHDR payload, an empty image stream, and an end chunk."""
    return (
        b"\x89PNG\r\n\x1a\n"
        + _png_chunk(b"IHDR", header)
        + _png_chunk(b"IDAT", zlib.compress(b""))
        + _png_chunk(b"IEND", b"")
    )


@pytest.mark.parametrize(
    "data",
    [
        _png_with_header(struct.pack(">II", *CONTENT_SIZE) + b"\x08\x02\x00\x00\x00")[:11]
        + b"\x06"
        + _png_with_header(struct.pack(">II", *CONTENT_SIZE) + b"\x08\x02\x00\x00\x00")[12:],
        _png_with_header(struct.pack(">IIBBBBB", 20000, 40000 // 3, 8, 2, 0, 0, 0)),
    ],
    ids=["short-ihdr-length", "decompression-bomb"],
)
def test_check_deck_reports_malformed_pngs_instead_of_crashing(tmp_path: Path, data: bytes) -> None:
    pytest.importorskip("PIL")
    root = _write_sample_deck(tmp_path)
    _swap_image(root, "slide01_setup.png", "slide01_setup.png", data)

    findings = deck.check_deck(root)

    errors = [f.message for f in findings if f.level == "error"]
    assert len(errors) == 1
    assert errors[0].startswith("Slide 1 image slide01_setup.png cannot be decoded")


def test_check_deck_errors_on_a_png_truncated_after_its_header(tmp_path: Path) -> None:
    pytest.importorskip("PIL")
    root = _write_sample_deck(tmp_path)
    _swap_image(root, "slide01_setup.png", "slide01_setup.png", _solid_png(*CONTENT_SIZE)[:60])

    findings = deck.check_deck(root)

    errors = [f.message for f in findings if f.level == "error"]
    assert len(errors) == 1
    assert errors[0].startswith("Slide 1 image slide01_setup.png cannot be decoded")


def test_check_deck_warns_on_content_its_suffix_mislabels(tmp_path: Path) -> None:
    root = _write_sample_deck(tmp_path)
    jpeg = _encoded_image("JPEG", CONTENT_SIZE)
    _swap_image(root, "slide01_setup.png", "slide01_setup.png", jpeg)

    findings = deck.check_deck(root)

    assert [(f.level, f.message) for f in findings] == [
        (
            "warning",
            "Slide 1 image slide01_setup.png contains image/jpeg data; rename it to match, "
            "since the preview labels it by suffix",
        )
    ]


def test_check_deck_warns_when_media_exceeds_budget(tmp_path: Path) -> None:
    root = _write_sample_deck(tmp_path)

    findings = deck.check_deck(root, max_media_mib=0.001)

    warnings = [f.message for f in findings if f.level == "warning" and "MiB" in f.message]
    assert len(warnings) == 1
    assert "slide00_title.png" in warnings[0]


def test_check_deck_counts_a_repeated_image_once(tmp_path: Path) -> None:
    root = _write_sample_deck(tmp_path)
    manifest = root / "deck.yaml"
    text = manifest.read_text(encoding="utf-8").replace("slide02_method.png", "slide01_setup.png")
    manifest.write_text(text, encoding="utf-8")
    cover, content = len(_solid_png(*COVER_SIZE)), len(_solid_png(*CONTENT_SIZE))
    budget_mib = (cover + content + content / 2) / (1024 * 1024)

    findings = deck.check_deck(root, max_media_mib=budget_mib)

    assert [f for f in findings if "MiB" in f.message] == []


@pytest.mark.parametrize(
    ("old", "new", "fmt", "size", "flagged"),
    [
        ("slide01_setup.png", "slide01_setup.png", "PNG", COVER_SIZE, "Slide 1"),
        ("slide00_title.png", "slide00_title.png", "PNG", CONTENT_SIZE, "Cover"),
        ("slide01_setup.png", "slide01_setup.jpg", "JPEG", COVER_SIZE, "Slide 1"),
        ("slide00_title.png", "slide00_title.gif", "GIF", (1000, 1000), "Cover"),
    ],
    ids=["16x9-on-content", "content-on-cover", "jpeg-16x9-on-content", "square-gif-cover"],
)
def test_check_deck_warns_when_image_aspect_misses_its_slot(
    tmp_path: Path, old: str, new: str, fmt: str, size: tuple[int, int], flagged: str
) -> None:
    data = _solid_png(*size) if fmt == "PNG" else _encoded_image(fmt, size)
    root = _write_sample_deck(tmp_path)
    _swap_image(root, old, new, data)

    findings = deck.check_deck(root)

    aspect = [f.message for f in findings if f.level == "warning" and "aspect" in f.message]
    assert len(aspect) == 1
    assert aspect[0].startswith(flagged)


@pytest.mark.parametrize(
    ("old", "new", "fmt", "size"),
    [
        ("slide01_setup.png", "slide01_setup.gif", "GIF", CONTENT_SIZE),
        ("slide00_title.png", "slide00_title.jpg", "JPEG", COVER_SIZE),
    ],
    ids=["content-gif", "cover-jpeg"],
)
def test_check_deck_accepts_images_matching_their_slot(
    tmp_path: Path, old: str, new: str, fmt: str, size: tuple[int, int]
) -> None:
    data = _encoded_image(fmt, size)
    root = _write_sample_deck(tmp_path)
    _swap_image(root, old, new, data)

    findings = deck.check_deck(root)

    assert findings == []


def test_build_pptx_keeps_every_frame_of_a_gif_cover(tmp_path: Path) -> None:
    pytest.importorskip("pptx")
    image_mod = pytest.importorskip("PIL.Image")
    root = _write_sample_deck(tmp_path)
    frames = [image_mod.new("RGB", COVER_SIZE, color) for color in ("#282a36", "#6272a4")]
    buffer = io.BytesIO()
    frames[0].save(buffer, format="GIF", save_all=True, append_images=frames[1:], loop=0)
    _swap_image(root, "slide00_title.png", "slide00_title.gif", buffer.getvalue())

    deck.build_pptx(root)
    with zipfile.ZipFile(root / "dist/sample.pptx") as archive:
        gifs = [archive.read(n) for n in archive.namelist() if n.endswith(".gif")]
    frame_counts = [getattr(image_mod.open(io.BytesIO(g)), "n_frames", 1) for g in gifs]

    assert frame_counts == [2]


def test_check_deck_accepts_a_gif_cover_build(tmp_path: Path) -> None:
    pytest.importorskip("pptx")
    image_mod = pytest.importorskip("PIL.Image")
    root = _write_sample_deck(tmp_path)
    frames = [image_mod.new("RGB", COVER_SIZE, color) for color in ("#282a36", "#6272a4")]
    buffer = io.BytesIO()
    frames[0].save(buffer, format="GIF", save_all=True, append_images=frames[1:], loop=0)
    _swap_image(root, "slide00_title.png", "slide00_title.gif", buffer.getvalue())
    deck.build_pptx(root)

    findings = deck.check_deck(root)

    assert findings == []


def test_render_svgs_raises_runtime_error_when_cairosvg_cannot_load(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    stand_in = tmp_path / "site"
    (stand_in / "cairosvg").mkdir(parents=True)
    (stand_in / "cairosvg/__init__.py").write_text(
        "raise OSError('no library called \"cairo-2\" was found')\n", encoding="utf-8"
    )
    monkeypatch.syspath_prepend(str(stand_in))
    monkeypatch.delitem(sys.modules, "cairosvg", raising=False)
    monkeypatch.setattr(deck.shutil, "which", lambda _name: None)
    deck.init_deck(tmp_path)
    (tmp_path / "assets/svg/slide01_setup.svg").write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 50"/>', encoding="utf-8"
    )

    with pytest.raises(RuntimeError, match="rasterizer"):
        deck.render_svgs(tmp_path)


FIGURE_TEMPLATE = """\
import math
from dataclasses import dataclass

from palette import BG, FG
{header}


@dataclass(frozen=True)
class Square:
    x: float
    y: float
    size: float


def build_frame(t):
{prefix}    square = Square(x={x}, y={y}, size=10)
    return (
        '{prolog}<svg xmlns="http://www.w3.org/2000/svg"{viewbox}>'
        {background}
        {extra}
        f'<rect x="{{square.x:.2f}}" y="{{square.y:.2f}}" '
        f'width="{{square.size}}" height="{{square.size}}" fill="{{FG}}"/>'
        '</svg>'
    )
"""

CIRCLE = ("235 + 100 * math.cos(2 * math.pi * t)", "106 + 80 * math.sin(2 * math.pi * t)")
LINEAR = ("40 + 400 * t", "106")
STILL = ("235", "106")

# A faint square whose red channel rises 40 levels over the loop without coming back
FAINT_DRIFT = (
    'f\'<rect x="300" y="20" width="60" height="60" fill="#{int(40 + 40 * t):02x}2a36"/>\''
)


def _write_figure(
    root: Path,
    motion: tuple[str, str] = CIRCLE,
    *,
    header: str = "",
    prefix: str = "",
    prolog: str = "",
    viewbox: str = ' viewBox="0 0 480 222"',
    background: bool = True,
    extra: str = "",
) -> str:
    """Write a figure module and its sibling palette into src/figures/."""
    figures = root / "src/figures"
    (figures / "palette.py").write_text('BG = "#282a36"\nFG = "#f8f8f2"\n', encoding="utf-8")
    fill = 'f\'<rect width="480" height="222" fill="{BG}"/>\'' if background else ""
    source = FIGURE_TEMPLATE.format(
        header=header,
        prefix=prefix,
        x=motion[0],
        y=motion[1],
        prolog=prolog,
        viewbox=viewbox,
        background=fill,
        extra=extra,
    )
    (figures / "motion.py").write_text(source, encoding="utf-8")
    return "src/figures/motion.py"


def _animate(root: Path, module: str, **options: Any) -> Any:
    """Run animate_slide with the test output stem and a small default frame count."""
    return deck.animate_slide(root, module, name="cover_motion", **{"frames": 3, **options})


@pytest.fixture
def animated_deck(tmp_path: Path) -> Path:
    """Create a sample deck, skipping when Pillow or an SVG rasterizer is missing."""
    pytest.importorskip("PIL")
    if not _has_rasterizer():
        pytest.skip("no SVG rasterizer installed")
    return _write_sample_deck(tmp_path)


def _modules_loaded_from(folder: Path) -> list[str]:
    """List loaded module keys whose file or package path lies inside ``folder``."""
    resolved = folder.resolve()
    loaded = []
    for key, module in list(sys.modules.items()):
        origins = [getattr(module, "__file__", None), *(getattr(module, "__path__", None) or [])]
        if any(isinstance(o, str) and Path(o).resolve().is_relative_to(resolved) for o in origins):
            loaded.append(key)
    return loaded


def test_animate_writes_a_looping_gif_at_viewbox_size(animated_deck: Path) -> None:
    from PIL import Image

    module = _write_figure(animated_deck)

    result = _animate(animated_deck, module, frames=6)

    with Image.open(result.gif) as gif:
        stored = (gif.size, getattr(gif, "n_frames", 1), gif.info["loop"])
    assert result.gif == animated_deck / "assets/png/cover_motion.gif"
    assert stored == ((480, 222), 6, 0)


def test_animate_spreads_frame_delays_to_match_fps(animated_deck: Path) -> None:
    from PIL import Image

    module = _write_figure(animated_deck)

    result = _animate(animated_deck, module, frames=6, fps=15)

    delays = []
    with Image.open(result.gif) as gif:
        for index in range(getattr(gif, "n_frames", 1)):
            gif.seek(index)
            delays.append(gif.info["duration"])
    assert delays == [70, 60, 70, 70, 60, 70]


def test_animate_reports_the_stored_frame_count_for_a_still_figure(animated_deck: Path) -> None:
    module = _write_figure(animated_deck, STILL)

    result = _animate(animated_deck, module, frames=6)

    assert result.frames == 1


def test_animate_writes_a_marked_static_master(animated_deck: Path) -> None:
    module = _write_figure(animated_deck)

    result = _animate(animated_deck, module)

    assert result.master == animated_deck / "assets/svg/cover_motion.svg"
    assert result.master.read_text(encoding="utf-8").startswith(deck.GENERATED_MARKER)


def test_animate_writes_sample_frames_for_inspection(animated_deck: Path) -> None:
    module = _write_figure(animated_deck)

    result = _animate(animated_deck, module, frames=6)

    sample_dir = animated_deck / "dist/cover_motion_frames"
    assert result.samples == tuple(sample_dir / f"frame_{i:03d}.png" for i in (0, 2, 4))
    assert sorted(p.name for p in sample_dir.iterdir()) == [
        "frame_000.png",
        "frame_002.png",
        "frame_004.png",
        "restart.png",
    ]


def test_animate_replaces_sample_frames_from_an_earlier_run(animated_deck: Path) -> None:
    module = _write_figure(animated_deck)
    stale = animated_deck / "dist/cover_motion_frames/frame_099.png"
    stale.parent.mkdir(parents=True)
    stale.write_bytes(_solid_png(4, 2))

    _animate(animated_deck, module)

    assert not stale.exists()


def test_animate_restores_import_state_and_keeps_outside_modules(animated_deck: Path) -> None:
    numpy = pytest.importorskip("numpy")
    module = _write_figure(animated_deck, header="import numpy")
    path_before = list(sys.path)

    _animate(animated_deck, module)

    assert sys.path == path_before
    assert _modules_loaded_from(animated_deck) == []
    assert not [key for key in sys.modules if key.startswith("_deck_animate_")]
    assert sys.modules["numpy"] is numpy


def test_animate_builds_frames_inside_the_import_scope(animated_deck: Path) -> None:
    (animated_deck / "src/figures/helpers.py").write_text("OFFSET = 0\n", encoding="utf-8")
    module = _write_figure(animated_deck, prefix="    import helpers\n\n")

    result = _animate(animated_deck, module)

    assert result.gif.exists()


def test_animate_drops_namespace_packages_from_the_figure_folder(animated_deck: Path) -> None:
    package = animated_deck / "src/figures/shapes"
    package.mkdir()
    (package / "squares.py").write_text("SIZE = 10\n", encoding="utf-8")
    module = _write_figure(animated_deck, header="from shapes import squares")

    _animate(animated_deck, module)

    assert [k for k in sys.modules if k == "shapes" or k.startswith("shapes.")] == []


@pytest.mark.parametrize(
    ("header", "prefix", "message"),
    [
        ("raise RuntimeError('figure failed to import')", "", "figure failed to import"),
        ("", "    if t > 0.5:\n        raise RuntimeError('frame failed')\n\n", "frame failed"),
    ],
    ids=["import-error", "frame-error"],
)
def test_animate_restores_import_state_after_a_failure(
    animated_deck: Path, header: str, prefix: str, message: str
) -> None:
    module = _write_figure(animated_deck, header=header, prefix=prefix)
    path_before = list(sys.path)

    with pytest.raises(RuntimeError, match=message):
        _animate(animated_deck, module)

    assert sys.path == path_before
    assert _modules_loaded_from(animated_deck) == []
    assert not [key for key in sys.modules if key.startswith("_deck_animate_")]


def test_animate_prefers_the_deck_sibling_over_a_loaded_module_of_the_same_name(
    animated_deck: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from PIL import Image

    impostor = types.ModuleType("palette")
    impostor.BG, impostor.FG = "#fe0000", "#00fe00"  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "palette", impostor)
    module = _write_figure(animated_deck)

    result = _animate(animated_deck, module)

    with Image.open(result.gif) as gif:
        corner = gif.convert("RGB").getpixel((0, 0))
    assert isinstance(corner, tuple)
    assert all(abs(a - b) <= 4 for a, b in zip(corner, (0x28, 0x2A, 0x36), strict=True))


def test_animate_restores_a_loaded_module_that_a_deck_sibling_shadowed(
    animated_deck: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    impostor = types.ModuleType("palette")
    monkeypatch.setitem(sys.modules, "palette", impostor)
    module = _write_figure(animated_deck)

    _animate(animated_deck, module)

    assert sys.modules["palette"] is impostor


def _write_shapes_package(root: Path) -> None:
    """Write a namespace package ``shapes`` with one module into src/figures/."""
    package = root / "src/figures/shapes"
    package.mkdir()
    (package / "squares.py").write_text("SIZE = 10\n", encoding="utf-8")


def test_animate_imports_a_deck_package_over_a_loaded_module_of_the_same_name(
    animated_deck: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(sys.modules, "shapes", types.ModuleType("shapes"))
    _write_shapes_package(animated_deck)
    module = _write_figure(animated_deck, header="from shapes import squares")

    result = _animate(animated_deck, module)

    assert result.gif.exists()


def test_animate_restores_a_loaded_module_that_a_deck_package_shadowed(
    animated_deck: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    impostor = types.ModuleType("shapes")
    monkeypatch.setitem(sys.modules, "shapes", impostor)
    _write_shapes_package(animated_deck)
    module = _write_figure(animated_deck, header="from shapes import squares")

    _animate(animated_deck, module)

    assert sys.modules["shapes"] is impostor


def _highlighted_pixels(restart: Path, column: int) -> int:
    """Count pure highlight pixels in one bottom-row panel of a 480x222 restart image."""
    from PIL import Image

    left, top = column * (480 + deck.RESTART_GAP), 222 + deck.RESTART_GAP
    with Image.open(restart) as sheet:
        data = sheet.convert("RGB").crop((left, top, left + 480, top + 222)).tobytes()
    return sum(1 for i in range(0, len(data), 3) if data[i : i + 3] == b"\xff\x00\xff")


def test_animate_writes_a_restart_image_as_a_two_by_two_grid(animated_deck: Path) -> None:
    from PIL import Image

    module = _write_figure(animated_deck)

    result = _animate(animated_deck, module)

    with Image.open(result.restart) as sheet:
        size = sheet.size
    assert result.restart == animated_deck / "dist/cover_motion_frames/restart.png"
    assert size == (2 * 480 + 16, 2 * 222 + 16)


def test_restart_image_highlights_an_object_that_jumps(animated_deck: Path) -> None:
    module = _write_figure(animated_deck, LINEAR)

    result = _animate(animated_deck, module)

    assert _highlighted_pixels(result.restart, column=0) >= 150


def test_restart_image_highlights_an_ordinary_step_beside_the_restart(
    animated_deck: Path,
) -> None:
    module = _write_figure(animated_deck, ("40 + 100 * t", "106"))

    result = _animate(animated_deck, module, frames=24)

    restart, step = (_highlighted_pixels(result.restart, column=c) for c in (0, 1))
    assert 0 < step < restart


def test_restart_image_shows_similar_panels_for_a_smooth_loop(animated_deck: Path) -> None:
    module = _write_figure(animated_deck, CIRCLE)

    result = _animate(animated_deck, module, frames=24)

    restart, step = (_highlighted_pixels(result.restart, column=c) for c in (0, 1))
    assert step > 0
    assert abs(restart - step) <= step / 4


def test_restart_image_puts_the_last_frame_left_of_the_first(animated_deck: Path) -> None:
    from PIL import Image

    module = _write_figure(animated_deck, LINEAR)

    result = _animate(animated_deck, module)

    # The square is at x = 306.7 in the last of 3 frames and at x = 40 in the first
    with Image.open(result.restart) as sheet:
        rgb = sheet.convert("RGB")
        last_panel = (rgb.getpixel((311, 111)), rgb.getpixel((45, 111)))
        first_panel = (rgb.getpixel((496 + 45, 111)), rgb.getpixel((496 + 311, 111)))
    bright = (0xF8, 0xF8, 0xF2)
    assert (last_panel[0], first_panel[0]) == (bright, bright)
    assert bright not in (last_panel[1], first_panel[1])


def test_restart_image_highlights_nothing_for_a_still_figure(animated_deck: Path) -> None:
    module = _write_figure(animated_deck, STILL)

    result = _animate(animated_deck, module)

    assert _highlighted_pixels(result.restart, column=0) == 0


def test_restart_image_highlights_a_faint_color_change(animated_deck: Path) -> None:
    module = _write_figure(animated_deck, STILL, extra=FAINT_DRIFT)

    result = _animate(animated_deck, module)

    assert _highlighted_pixels(result.restart, column=0) >= 3000


def test_animate_marks_master_after_an_xml_declaration(animated_deck: Path) -> None:
    module = _write_figure(animated_deck, prolog='<?xml version="1.0" encoding="UTF-8"?>\\n')

    _animate(animated_deck, module)
    outputs = deck.render_svgs(animated_deck, scale=2)

    master = (animated_deck / "assets/svg/cover_motion.svg").read_text(encoding="utf-8")
    assert master.startswith("<?xml")
    assert deck.GENERATED_MARKER in master[:200]
    assert _png_size(outputs[0]) == (960, 444)


def test_animate_fills_transparent_areas_with_the_deck_background(animated_deck: Path) -> None:
    from PIL import Image

    module = _write_figure(animated_deck, background=False)

    result = _animate(animated_deck, module)

    with Image.open(result.gif) as gif:
        corner = gif.convert("RGB").getpixel((0, 0))
    assert isinstance(corner, tuple)
    assert all(abs(a - b) <= 4 for a, b in zip(corner, (0x2E, 0x34, 0x40), strict=True))


def test_animate_with_cairosvg_fills_the_deck_background(
    animated_deck: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from PIL import Image

    _require_cairosvg()
    monkeypatch.setattr(deck.shutil, "which", lambda _name: None)
    module = _write_figure(animated_deck, background=False)

    result = _animate(animated_deck, module)

    with Image.open(result.gif) as gif:
        corner = gif.convert("RGB").getpixel((0, 0))
    assert isinstance(corner, tuple)
    assert all(abs(a - b) <= 4 for a, b in zip(corner, (0x2E, 0x34, 0x40), strict=True))


@pytest.mark.skipif(shutil.which("rsvg-convert") is None, reason="needs rsvg-convert")
def test_animate_leaves_earlier_outputs_intact_when_a_run_fails(animated_deck: Path) -> None:
    module = _write_figure(animated_deck)
    first = _animate(animated_deck, module)
    gif_bytes, master_bytes = first.gif.read_bytes(), first.master.read_bytes()
    _write_figure(animated_deck, STILL, prefix="    if t > 0:\n        return '<svg'\n\n")

    with pytest.raises(subprocess.CalledProcessError):
        _animate(animated_deck, module)

    assert first.gif.read_bytes() == gif_bytes
    assert first.master.read_bytes() == master_bytes


@pytest.mark.parametrize("name", ["../x", "a/b", "x.gif", "x\n", ""])
def test_animate_rejects_unsafe_output_names(animated_deck: Path, name: str) -> None:
    module = _write_figure(animated_deck)

    with pytest.raises(ValueError, match="name"):
        deck.animate_slide(animated_deck, module, name=name, frames=3)


@pytest.mark.parametrize(
    "options",
    [{"frames": 2}, {"fps": 0}, {"fps": 0.001}, {"fps": 60}, {"scale": 0}],
    ids=["frames", "fps-zero", "fps-too-low", "fps-too-high", "scale"],
)
def test_animate_rejects_out_of_range_options(
    animated_deck: Path, options: dict[str, float]
) -> None:
    module = _write_figure(animated_deck)

    with pytest.raises(ValueError, match=next(iter(options))):
        _animate(animated_deck, module, **options)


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
        _animate(animated_deck, module)


def test_animate_refuses_to_replace_a_hand_written_master(animated_deck: Path) -> None:
    module = _write_figure(animated_deck)
    master = animated_deck / "assets/svg/cover_motion.svg"
    master.write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 4 4"/>', encoding="utf-8"
    )

    with pytest.raises(FileExistsError, match="--force"):
        _animate(animated_deck, module)


def test_animate_force_replaces_a_hand_written_master(animated_deck: Path) -> None:
    module = _write_figure(animated_deck)
    master = animated_deck / "assets/svg/cover_motion.svg"
    master.write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 4 4"/>', encoding="utf-8"
    )

    _animate(animated_deck, module, force=True)

    assert master.read_text(encoding="utf-8").startswith(deck.GENERATED_MARKER)


def test_animate_replaces_its_own_master_on_rerun(animated_deck: Path) -> None:
    module = _write_figure(animated_deck)
    _animate(animated_deck, module)

    result = _animate(animated_deck, module)

    assert result.master.read_text(encoding="utf-8").startswith(deck.GENERATED_MARKER)


def test_animate_replaces_an_unmarked_master_identical_to_frame_zero(animated_deck: Path) -> None:
    module = _write_figure(animated_deck)
    master = _animate(animated_deck, module).master
    unmarked = master.read_text(encoding="utf-8").replace(deck.GENERATED_MARKER, "", 1)
    master.write_text(unmarked, encoding="utf-8")

    _animate(animated_deck, module)

    assert master.read_text(encoding="utf-8").startswith(deck.GENERATED_MARKER)


def test_animate_rejects_a_master_without_viewbox(animated_deck: Path) -> None:
    module = _write_figure(animated_deck, viewbox=' width="480" height="222"')

    with pytest.raises(ValueError, match="viewBox"):
        _animate(animated_deck, module)


def test_animate_rejects_frames_that_are_not_text(animated_deck: Path) -> None:
    figures = animated_deck / "src/figures"
    (figures / "motion.py").write_text(
        "def build_frame(t):\n    return b'<svg/>'\n", encoding="utf-8"
    )

    with pytest.raises(TypeError, match="str"):
        _animate(animated_deck, "src/figures/motion.py")


def test_animate_cli_reports_the_gif(
    animated_deck: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    module = _write_figure(animated_deck)

    code = deck.main(
        ["animate", str(animated_deck), module, "--name", "cover_motion", "--frames", "3"]
    )

    output = capsys.readouterr().out
    assert code == 0
    assert "cover_motion.gif" in output
    assert "restart.png" in output


def test_animate_cli_warns_when_every_frame_is_identical(
    animated_deck: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    module = _write_figure(animated_deck, STILL)

    deck.main(["animate", str(animated_deck), module, "--name", "cover_motion", "--frames", "3"])

    assert "does not animate" in capsys.readouterr().out
