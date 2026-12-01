# /// script
# requires-python = ">=3.11"
# dependencies = [
#   "pillow>=10",
#   "python-pptx>=1.0",
#   "pyyaml>=6.0",
# ]
# ///
"""Build, preview, render, and verify visual-first 16:9 slide decks.

Assemble Keynote-compatible PowerPoint presentations and self-contained HTML
contact sheets from a ``deck.yaml`` manifest, canonical ``notes/speaker_notes.md``,
and rendered PNG figures. Run via ``python <skill-dir>/scripts/deck.py <command>``
or ``uv run <skill-dir>/scripts/deck.py <command>``.
"""

from __future__ import annotations

import argparse
import base64
import importlib.util
import re
import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
import zipfile
from dataclasses import dataclass
from html import escape
from pathlib import Path
from typing import Any

import yaml

SLIDE_WIDTH_EMU = 12_192_000
SLIDE_HEIGHT_EMU = 6_858_000
DEFAULT_CONTENT_VIEWBOX = (1440, 666)
DEFAULT_COVER_VIEWBOX = (1600, 900)
DEFAULT_MAX_TITLE_CHARS = 75

P_NS = "http://schemas.openxmlformats.org/presentationml/2006/main"
A_NS = "http://schemas.openxmlformats.org/drawingml/2006/main"
R_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
REL_NS = "http://schemas.openxmlformats.org/package/2006/relationships"
NOTES_MASTER_REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/notesMaster"
IMAGE_REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/image"
NOTES_SLIDE_REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/notesSlide"

HEX_RE = re.compile(r"^#[0-9a-fA-F]{6}$")
VIEWBOX_RE = re.compile(r'viewBox\s*=\s*["\']\s*[\d.+-]+\s+[\d.+-]+\s+([\d.]+)\s+([\d.]+)\s*["\']')
SLIDE_HEADER_RE = re.compile(r"^## Slide (\d+):.*$", re.MULTILINE)
TITLE_LINE_RE = re.compile(r"^\*\*Title:\*\*\s*(.+)$", re.MULTILINE)
SUBTITLE_LINE_RE = re.compile(r"^\*\*Subtitle:\*\*\s*(.+)$", re.MULTILINE)
NOTE_FIELD_RE = re.compile(r"^\*\*(?:Title|Subtitle):\*\*")
INLINE_HTML_RE = re.compile(r"</?(?:sub|sup|b|i|em|strong)>")
UNSAFE_XML_RE = re.compile(rb"<!(?:DOCTYPE|ENTITY)\b", re.IGNORECASE)

DEFAULT_PALETTE_DATA: dict[str, str] = {
    "bg": "#282a36",
    "bg_deep": "#21222c",
    "bg_card": "#313345",
    "border": "#44475a",
    "fg": "#f8f8f2",
    "muted": "#9aa5ce",
    "comment": "#6272a4",
    "accent": "#bd93f9",
    "accent_alt": "#8be9fd",
}

STARTER_MANIFEST = """\
title: Deck Title
subtitle: Short deck subtitle
output: dist/deck.pptx
fonts:
  sans: Avenir Next
  mono: Menlo
palette:
  bg: "#282a36"
  bg_deep: "#21222c"
  bg_card: "#313345"
  border: "#44475a"
  fg: "#f8f8f2"
  muted: "#9aa5ce"
  comment: "#6272a4"
  accent: "#bd93f9"
  accent_alt: "#8be9fd"
cover:
  slide: 0
  badge: "TEAM  ·  BRIEFING"
  image: slide00_title.png
slides:
  - slide: 1
    tag: SETUP
    image: slide01_setup.png
    accent: accent
    caption: Short visual summary for the HTML contact sheet.
"""

STARTER_NOTES = """\
# Speaker Notes

## Slide 0: Cover
**Title:** Deck Title
**Subtitle:** Short deck subtitle

- Opening context for the audience.

## Slide 1: Setup
**Title:** State the concrete takeaway of slide one in active voice

- Talking points that explain the graphic without repeating it on the slide.
"""


@dataclass(frozen=True)
class Palette:
    """Validated hex color tokens shared across PPTX slides and HTML preview."""

    bg: str
    bg_deep: str
    bg_card: str
    border: str
    fg: str
    muted: str
    comment: str
    accent: str
    accent_alt: str

    def lookup(self, token: str) -> str | None:
        """Return a palette hex color when token matches a palette field."""
        return getattr(self, token, None) if token in DEFAULT_PALETTE_DATA else None


@dataclass(frozen=True)
class FontConfig:
    """Font families for headings, body text, and monospace eyebrows."""

    sans: str = "Avenir Next"
    mono: str = "Menlo"


@dataclass(frozen=True)
class CoverSpec:
    """Configuration for an optional full-bleed cover slide."""

    slide: int
    image: str
    badge: str = ""
    accent: str = ""


@dataclass(frozen=True)
class SlideSpec:
    """Configuration for one content slide."""

    slide: int
    tag: str
    image: str
    accent: str
    footer: str
    caption: str = ""


@dataclass(frozen=True)
class DeckSpec:
    """Validated deck manifest loaded from ``deck.yaml``."""

    title: str
    subtitle: str
    output: str
    fonts: FontConfig
    palette: Palette
    cover: CoverSpec | None
    slides: tuple[SlideSpec, ...]


@dataclass(frozen=True)
class NoteEntry:
    """Canonical title, subtitle, and speaker notes parsed for one slide."""

    slide: int
    title: str
    subtitle: str
    paragraphs: tuple[str, ...]
    text: str


@dataclass(frozen=True)
class Finding:
    """One error or warning reported by ``check_deck``."""

    level: str
    message: str

    def format(self) -> str:
        """Format the finding as ``level: message``."""
        return f"{self.level}: {self.message}"


def normalize_hex(value: str, label: str) -> str:
    """Validate and normalize one ``#RRGGBB`` hex color string.

    Parameters
    ----------
    value : str
        Color string to validate.
    label : str
        Field identifier included in error messages.

    Returns
    -------
    str
        Lowercase ``#rrggbb`` color string.

    Raises
    ------
    ValueError
        If ``value`` is not a valid 6-digit hex color.
    """
    if not isinstance(value, str) or not HEX_RE.match(value.strip()):
        raise ValueError(f"{label} must be a #RRGGBB hex color, received {value!r}")
    return value.strip().lower()


def hex_to_rgb(color: str) -> tuple[int, int, int]:
    """Convert a normalized ``#rrggbb`` color into an RGB integer tuple."""
    clean = normalize_hex(color, "color").lstrip("#")
    return (int(clean[0:2], 16), int(clean[2:4], 16), int(clean[4:6], 16))


def resolve_within(root: Path, relative: str | Path, label: str) -> Path:
    """Resolve a manifest-supplied path and verify it stays inside ``root``.

    Parameters
    ----------
    root : Path
        Allowed root directory.
    relative : str or Path
        Relative path from the manifest.
    label : str
        Field identifier for error reporting.

    Returns
    -------
    Path
        Resolved absolute path inside ``root``.

    Raises
    ------
    ValueError
        If the path is absolute or resolves outside ``root``.
    """
    raw = Path(relative)
    if raw.is_absolute():
        raise ValueError(f"{label} must be relative to the deck folder: {relative!r}")
    base = root.resolve()
    resolved = (base / raw).resolve()
    if not resolved.is_relative_to(base):
        raise ValueError(f"{label} escapes the deck folder: {relative!r}")
    return resolved


def _safe_xml_fromstring(raw: bytes) -> ET.Element:
    """Parse XML bytes after rejecting DOCTYPE and ENTITY declarations."""
    if UNSAFE_XML_RE.search(raw):
        raise ValueError("Refusing to parse XML with DOCTYPE or ENTITY declarations")

    # Parse local OOXML after explicit DOCTYPE and ENTITY rejection above
    return ET.fromstring(raw)  # noqa: S314


def _strip_markup(raw: str) -> str:
    """Convert inline HTML tags and Markdown backticks to plain notes text."""
    cleaned = INLINE_HTML_RE.sub("", raw)
    return cleaned.replace("`", "").strip()


def _note_paragraphs(block: str) -> tuple[str, ...]:
    """Split one slide's notes into paragraphs, joining each wrapped line onto its paragraph."""
    paragraphs: list[list[str]] = []
    is_open = False
    for line in block.splitlines():
        stripped = line.strip()

        # Close the open paragraph at a blank line or a title or subtitle field
        if not stripped or NOTE_FIELD_RE.match(stripped):
            is_open = False
            continue

        # Start a paragraph at each bullet, nested or not, and after a break
        if stripped.startswith("- ") or not is_open:
            paragraphs.append([stripped.removeprefix("- ")])
            is_open = True
            continue

        # Join a wrapped line onto the open paragraph
        paragraphs[-1].append(stripped)

    return tuple(_strip_markup(" ".join(lines)) for lines in paragraphs)


def parse_speaker_notes(notes_path: Path) -> dict[int, NoteEntry]:
    """Parse canonical slide titles, subtitles, and notes from Markdown.

    Each ``- `` bullet and each plain paragraph under a slide heading becomes one
    notes paragraph, including the lines it wraps onto.

    Parameters
    ----------
    notes_path : Path
        Path to ``notes/speaker_notes.md``.

    Returns
    -------
    dict of int to NoteEntry
        Parsed entries keyed by slide number.

    Raises
    ------
    ValueError
        If a slide number appears more than once in the notes file.
    """
    body = notes_path.read_text(encoding="utf-8")
    sections = SLIDE_HEADER_RE.split(body)
    parsed: dict[int, NoteEntry] = {}

    for idx in range(1, len(sections), 2):
        slide_num = int(sections[idx])
        if slide_num in parsed:
            raise ValueError(f"Duplicate section for Slide {slide_num} in {notes_path}")
        block = sections[idx + 1]

        title_match = TITLE_LINE_RE.search(block)
        sub_match = SUBTITLE_LINE_RE.search(block)
        title = title_match.group(1).strip() if title_match else ""
        subtitle = sub_match.group(1).strip() if sub_match else ""

        paragraphs = _note_paragraphs(block)
        parsed[slide_num] = NoteEntry(
            slide=slide_num,
            title=title,
            subtitle=subtitle,
            paragraphs=paragraphs,
            text="\n\n".join(paragraphs),
        )

    return parsed


def _resolve_accent(raw: Any, palette: Palette, label: str) -> str:
    """Resolve an optional slide accent token or hex color."""
    if raw is None or raw == "":
        return palette.accent
    if not isinstance(raw, str):
        raise ValueError(f"{label} must be a palette key or #RRGGBB string")
    found = palette.lookup(raw.strip())
    return found if found is not None else normalize_hex(raw, label)


def load_manifest(deck_dir: Path) -> DeckSpec:
    """Load and validate ``deck.yaml`` into a typed ``DeckSpec``.

    Parameters
    ----------
    deck_dir : Path
        Root directory of the slide deck workspace.

    Returns
    -------
    DeckSpec
        Validated deck configuration.

    Raises
    ------
    FileNotFoundError
        If ``deck.yaml`` does not exist.
    ValueError
        If required fields are missing, invalid, or duplicate.
    """
    manifest_path = deck_dir / "deck.yaml"
    raw_data = yaml.safe_load(manifest_path.read_text(encoding="utf-8"))
    if not isinstance(raw_data, dict):
        raise ValueError("deck.yaml must be a YAML mapping")

    title = str(raw_data.get("title", "")).strip()
    if not title:
        raise ValueError("deck.yaml requires a non-empty title")
    subtitle = str(raw_data.get("subtitle", "")).strip()
    output = str(raw_data.get("output", "dist/deck.pptx")).strip() or "dist/deck.pptx"
    resolve_within(deck_dir, output, "output")

    # Parse font overrides
    raw_fonts = raw_data.get("fonts") or {}
    if not isinstance(raw_fonts, dict):
        raise ValueError("fonts in deck.yaml must be a mapping")
    fonts = FontConfig(
        sans=str(raw_fonts.get("sans", "Avenir Next")).strip() or "Avenir Next",
        mono=str(raw_fonts.get("mono", "Menlo")).strip() or "Menlo",
    )

    # Parse and validate palette hex colors
    raw_palette = raw_data.get("palette") or {}
    if not isinstance(raw_palette, dict):
        raise ValueError("palette in deck.yaml must be a mapping")
    merged_palette = {
        key: normalize_hex(raw_palette.get(key, default), f"palette.{key}")
        for key, default in DEFAULT_PALETTE_DATA.items()
    }
    palette = Palette(**merged_palette)

    # Parse optional cover slide
    seen_slides: set[int] = set()
    cover: CoverSpec | None = None
    raw_cover = raw_data.get("cover")
    if raw_cover is not None:
        if not isinstance(raw_cover, dict):
            raise ValueError("cover in deck.yaml must be a mapping or null")
        cover_slide = int(raw_cover.get("slide", 0))
        cover_image = str(raw_cover.get("image", "")).strip()
        if not cover_image:
            raise ValueError("cover.image is required when cover is present")
        resolve_within(deck_dir, Path("assets/png") / cover_image, "cover.image")
        cover = CoverSpec(
            slide=cover_slide,
            image=cover_image,
            badge=str(raw_cover.get("badge", "")).strip(),
            accent=_resolve_accent(raw_cover.get("accent"), palette, "cover.accent"),
        )
        seen_slides.add(cover_slide)

    # Parse ordered content slides
    raw_slides = raw_data.get("slides")
    if not isinstance(raw_slides, list) or not raw_slides:
        raise ValueError("deck.yaml requires a non-empty slides list")

    total = len(raw_slides)
    slides: list[SlideSpec] = []
    for index, entry in enumerate(raw_slides, start=1):
        if not isinstance(entry, dict):
            raise ValueError(f"slides[{index - 1}] must be a mapping")
        if "slide" not in entry:
            raise ValueError(f"slides[{index - 1}] is missing slide number")
        slide_num = int(entry["slide"])
        if slide_num in seen_slides:
            raise ValueError(f"Duplicate slide number {slide_num} in deck.yaml")
        seen_slides.add(slide_num)

        tag = str(entry.get("tag", "")).strip()
        image = str(entry.get("image", "")).strip()
        if not image:
            raise ValueError(f"Slide {slide_num} is missing image")
        resolve_within(deck_dir, Path("assets/png") / image, f"slides[{index - 1}].image")

        footer = str(entry.get("footer", "")).strip() or f"{index:02d} / {total:02d}"
        slides.append(
            SlideSpec(
                slide=slide_num,
                tag=tag,
                image=image,
                accent=_resolve_accent(entry.get("accent"), palette, f"slides[{index - 1}].accent"),
                footer=footer,
                caption=str(entry.get("caption", "")).strip(),
            )
        )

    return DeckSpec(
        title=title,
        subtitle=subtitle,
        output=output,
        fonts=fonts,
        palette=palette,
        cover=cover,
        slides=tuple(slides),
    )


def init_deck(deck_dir: Path, force: bool = False) -> Path:
    """Scaffold a slide deck workspace with starter manifest and notes.

    Parameters
    ----------
    deck_dir : Path
        Target directory to initialize.
    force : bool, default False
        Overwrite existing ``deck.yaml`` and ``notes/speaker_notes.md`` when True.

    Returns
    -------
    Path
        Initialized deck directory.
    """
    for rel in ("src/figures", "assets/svg", "assets/png", "assets/raw", "notes", "dist"):
        (deck_dir / rel).mkdir(parents=True, exist_ok=True)

    manifest_path = deck_dir / "deck.yaml"
    if force or not manifest_path.exists():
        manifest_path.write_text(STARTER_MANIFEST, encoding="utf-8")

    notes_path = deck_dir / "notes/speaker_notes.md"
    if force or not notes_path.exists():
        notes_path.write_text(STARTER_NOTES, encoding="utf-8")

    return deck_dir


def _svg_dimensions(svg_path: Path, is_cover: bool) -> tuple[int, int]:
    """Read logical width and height from an SVG viewBox, falling back to defaults."""
    head = svg_path.read_text(encoding="utf-8")[:2048]
    match = VIEWBOX_RE.search(head)
    if match:
        return (round(float(match.group(1))), round(float(match.group(2))))
    return DEFAULT_COVER_VIEWBOX if is_cover else DEFAULT_CONTENT_VIEWBOX


def render_svgs(deck_dir: Path, scale: int = 2) -> list[Path]:
    """Rasterize every SVG in ``assets/svg/`` to PNG in ``assets/png/``.

    Uses ``rsvg-convert`` when installed on PATH and falls back to ``cairosvg``.

    Parameters
    ----------
    deck_dir : Path
        Root directory of the slide deck workspace.
    scale : int, default 2
        Pixel multiplier applied to each SVG's logical viewBox dimensions.

    Returns
    -------
    list of Path
        Rendered PNG paths in sorted order.

    Raises
    ------
    RuntimeError
        If no supported SVG rasterizer is installed.
    """
    svg_dir = deck_dir / "assets/svg"
    png_dir = deck_dir / "assets/png"
    png_dir.mkdir(parents=True, exist_ok=True)

    cover_stem: str | None = None
    if (deck_dir / "deck.yaml").exists():
        spec = load_manifest(deck_dir)
        if spec.cover is not None:
            cover_stem = Path(spec.cover.image).stem

    svgs = sorted(svg_dir.glob("*.svg"))
    if not svgs:
        return []

    rsvg = shutil.which("rsvg-convert")
    cairosvg_mod: Any = None
    if rsvg is None:
        if importlib.util.find_spec("cairosvg") is None:
            raise RuntimeError(
                "No SVG rasterizer found; install rsvg-convert (librsvg) or cairosvg"
            )
        import cairosvg as cairosvg_mod  # type: ignore[import-not-found]

    rendered: list[Path] = []
    for svg_path in svgs:
        width, height = _svg_dimensions(svg_path, svg_path.stem == cover_stem)
        out_path = png_dir / f"{svg_path.stem}.png"
        if rsvg is not None:
            subprocess.run(
                [
                    rsvg,
                    "-w",
                    str(width * scale),
                    "-h",
                    str(height * scale),
                    str(svg_path),
                    "-o",
                    str(out_path),
                ],
                check=True,
            )
        else:
            cairosvg_mod.svg2png(
                url=str(svg_path),
                write_to=str(out_path),
                output_width=width * scale,
                output_height=height * scale,
            )
        rendered.append(out_path)

    return rendered


def patch_ooxml_for_keynote(pptx_path: Path) -> None:
    """Patch ``python-pptx`` OOXML omissions so Apple Keynote imports cleanly.

    Inserts ``<p:notesMasterIdLst>`` immediately after ``<p:sldMasterIdLst>``
    when a notes master relationship exists, strips any stale ``type="screen4x3"``
    attribute on ``<p:sldSz>``, and writes exact 16:9 EMU dimensions.

    Parameters
    ----------
    pptx_path : Path
        Path to the saved ``.pptx`` archive to patch in place.
    """
    ET.register_namespace("a", A_NS)
    ET.register_namespace("p", P_NS)
    ET.register_namespace("r", R_NS)

    tmp_file = tempfile.NamedTemporaryFile(dir=pptx_path.parent, suffix=".pptx.tmp", delete=False)
    tmp_path = Path(tmp_file.name)
    tmp_file.close()

    try:
        with zipfile.ZipFile(pptx_path, "r") as zin:
            rels_root = _safe_xml_fromstring(zin.read("ppt/_rels/presentation.xml.rels"))
            notes_rid: str | None = None
            for rel in rels_root.findall(f"{{{REL_NS}}}Relationship"):
                if rel.attrib.get("Type") == NOTES_MASTER_REL:
                    notes_rid = rel.attrib.get("Id")
                    break

            pres_root = _safe_xml_fromstring(zin.read("ppt/presentation.xml"))
            if notes_rid and pres_root.find(f"{{{P_NS}}}notesMasterIdLst") is None:
                nm_lst = ET.Element(f"{{{P_NS}}}notesMasterIdLst")
                ET.SubElement(nm_lst, f"{{{P_NS}}}notesMasterId", {f"{{{R_NS}}}id": notes_rid})
                insert_idx = 0
                for idx, child in enumerate(list(pres_root)):
                    if child.tag == f"{{{P_NS}}}sldMasterIdLst":
                        insert_idx = idx + 1
                        break
                pres_root.insert(insert_idx, nm_lst)

            sld_sz = pres_root.find(f"{{{P_NS}}}sldSz")
            if sld_sz is not None:
                sld_sz.attrib.pop("type", None)
                sld_sz.attrib["cx"] = str(SLIDE_WIDTH_EMU)
                sld_sz.attrib["cy"] = str(SLIDE_HEIGHT_EMU)

            patched_pres = ET.tostring(pres_root, encoding="utf-8", xml_declaration=True)

            with zipfile.ZipFile(tmp_path, "w", compression=zipfile.ZIP_DEFLATED) as zout:
                for item in zin.infolist():
                    payload = (
                        patched_pres
                        if item.filename == "ppt/presentation.xml"
                        else zin.read(item.filename)
                    )
                    zout.writestr(item, payload)

        tmp_path.replace(pptx_path)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise


def build_preview(deck_dir: Path) -> Path:
    """Write a self-contained HTML contact sheet to ``dist/preview.html``.

    Parameters
    ----------
    deck_dir : Path
        Root directory of the slide deck workspace.

    Returns
    -------
    Path
        Path to the generated ``dist/preview.html`` file.
    """
    spec = load_manifest(deck_dir)
    notes = parse_speaker_notes(deck_dir / "notes/speaker_notes.md")
    dist_dir = deck_dir / "dist"
    dist_dir.mkdir(parents=True, exist_ok=True)
    out_path = dist_dir / "preview.html"

    entries: list[tuple[str, str, str, str, str, str]] = []
    if spec.cover is not None:
        note = notes.get(spec.cover.slide)
        cover_title = note.title if note and note.title else spec.title
        cover_sub = note.subtitle if note and note.subtitle else spec.subtitle
        cover_cap = note.paragraphs[0] if note and note.paragraphs else "Cover slide."
        entries.append(
            (
                f"{spec.cover.slide:02d} · COVER",
                cover_title,
                cover_sub,
                spec.cover.image,
                cover_cap,
                spec.cover.accent,
            )
        )

    for slide in spec.slides:
        note = notes.get(slide.slide)
        slide_title = note.title if note and note.title else f"Slide {slide.slide}"
        slide_cap = slide.caption or (note.paragraphs[0] if note and note.paragraphs else "")
        tag_label = f"{slide.slide:02d} · {slide.tag}" if slide.tag else f"{slide.slide:02d}"
        entries.append((tag_label, slide_title, "", slide.image, slide_cap, slide.accent))

    cards: list[str] = []
    for tag_label, title, subtitle, png_file, caption, accent in entries:
        img_path = resolve_within(deck_dir, Path("assets/png") / png_file, f"image {png_file}")
        b64 = base64.b64encode(img_path.read_bytes()).decode("ascii")
        sub_html = f'<p class="sub">{escape(subtitle)}</p>' if subtitle else ""
        cap_html = f'<p class="cap">{escape(caption)}</p>' if caption else ""
        cards.append(
            f"""
            <article class="slide-card">
              <header class="slide-head">
                <span class="tag" style="color: {escape(accent)};">{escape(tag_label)}</span>
                <h2>{escape(title)}</h2>
                {sub_html}
              </header>
              <div class="frame">
                <img src="data:image/png;base64,{b64}" alt="{escape(title)}"/>
              </div>
              {cap_html}
            </article>
            """
        )

    pal = spec.palette
    total_slides = len(entries)
    summary_parts = ["16:9 widescreen", f"{total_slides} slides"]
    if spec.subtitle:
        summary_parts.insert(0, spec.subtitle)
    intro_line = " · ".join(summary_parts)

    html = f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8"/>
  <title>{escape(spec.title)} · Visual Preview</title>
  <style>
    :root {{
      --bg: {pal.bg};
      --bg-deep: {pal.bg_deep};
      --bg-card: {pal.bg_card};
      --border: {pal.border};
      --fg: {pal.fg};
      --muted: {pal.muted};
      --accent: {pal.accent};
      --accent-alt: {pal.accent_alt};
    }}
    * {{ box-sizing: border-box; }}
    body {{
      margin: 0;
      padding: 36px 28px 64px;
      background: var(--bg-deep);
      color: var(--fg);
      font-family: "{escape(spec.fonts.sans)}", "Helvetica Neue", Arial, sans-serif;
    }}
    main {{
      max-width: 1180px;
      margin: 0 auto;
      display: flex;
      flex-direction: column;
      gap: 36px;
    }}
    h1 {{
      margin: 0 0 6px;
      color: var(--accent);
      font-size: 28px;
    }}
    .intro {{
      margin: 0;
      color: var(--muted);
      font-size: 15px;
    }}
    .slide-card {{
      background: var(--bg);
      border: 1px solid var(--border);
      border-radius: 16px;
      padding: 24px 28px 20px;
      box-shadow: 0 18px 42px rgba(0, 0, 0, 0.28);
    }}
    .slide-head {{
      border-bottom: 1px solid var(--border);
      padding-bottom: 12px;
      margin-bottom: 16px;
    }}
    .tag {{
      display: inline-block;
      font-family: "{escape(spec.fonts.mono)}", Consolas, monospace;
      font-size: 12px;
      font-weight: 700;
      letter-spacing: 0.08em;
      margin-bottom: 6px;
    }}
    .slide-head h2 {{
      margin: 0;
      font-size: 24px;
      line-height: 1.25;
      color: var(--fg);
    }}
    .sub {{
      margin: 6px 0 0;
      font-size: 16px;
      color: var(--muted);
    }}
    .frame img {{
      width: 100%;
      height: auto;
      display: block;
      border-radius: 10px;
    }}
    .cap {{
      margin: 14px 0 0;
      font-size: 14px;
      color: var(--muted);
    }}
  </style>
</head>
<body>
  <main>
    <div>
      <h1>{escape(spec.title)} · Visual Contact Sheet</h1>
      <p class="intro">{escape(intro_line)}</p>
    </div>
    {"".join(cards)}
  </main>
</body>
</html>
"""
    out_path.write_text(html, encoding="utf-8")
    return out_path


def build_pptx(deck_dir: Path) -> Path:
    """Assemble the 16:9 PowerPoint presentation and patch it for Keynote.

    Parameters
    ----------
    deck_dir : Path
        Root directory of the slide deck workspace.

    Returns
    -------
    Path
        Path to the compiled ``.pptx`` file.

    Raises
    ------
    RuntimeError
        If ``python-pptx`` is not installed.
    """
    try:
        from pptx import Presentation
        from pptx.dml.color import RGBColor
        from pptx.enum.shapes import MSO_SHAPE
        from pptx.enum.text import PP_ALIGN
        from pptx.util import Emu, Inches, Pt
    except ImportError as exc:
        raise RuntimeError(
            "python-pptx is required to build .pptx decks; install the build-slide-deck extra "
            "or run with uv run"
        ) from exc

    spec = load_manifest(deck_dir)
    notes = parse_speaker_notes(deck_dir / "notes/speaker_notes.md")
    out_path = resolve_within(deck_dir, spec.output, "output")
    out_path.parent.mkdir(parents=True, exist_ok=True)

    pal = spec.palette
    bg_rgb = RGBColor(*hex_to_rgb(pal.bg))
    card_rgb = RGBColor(*hex_to_rgb(pal.bg_card))
    border_rgb = RGBColor(*hex_to_rgb(pal.border))
    fg_rgb = RGBColor(*hex_to_rgb(pal.fg))
    muted_rgb = RGBColor(*hex_to_rgb(pal.muted))
    comment_rgb = RGBColor(*hex_to_rgb(pal.comment))

    prs = Presentation()
    prs.slide_width = Emu(SLIDE_WIDTH_EMU)
    prs.slide_height = Emu(SLIDE_HEIGHT_EMU)
    blank_layout = prs.slide_layouts[6]

    # Build optional cover slide
    if spec.cover is not None:
        note = notes.get(spec.cover.slide)
        if note is None:
            raise ValueError(f"Missing Slide {spec.cover.slide} in notes/speaker_notes.md")
        cover_img = resolve_within(deck_dir, Path("assets/png") / spec.cover.image, "cover.image")
        accent_rgb = RGBColor(*hex_to_rgb(spec.cover.accent))

        slide = prs.slides.add_slide(blank_layout)
        fill = slide.background.fill
        fill.solid()
        fill.fore_color.rgb = bg_rgb

        slide.shapes.add_picture(
            str(cover_img),
            Emu(0),
            Emu(0),
            width=Emu(SLIDE_WIDTH_EMU),
            height=Emu(SLIDE_HEIGHT_EMU),
        )

        if spec.cover.badge:
            badge = slide.shapes.add_shape(
                MSO_SHAPE.ROUNDED_RECTANGLE, Inches(0.74), Inches(1.42), Inches(4.55), Inches(0.42)
            )
            badge.fill.solid()
            badge.fill.fore_color.rgb = card_rgb
            badge.line.color.rgb = accent_rgb
            badge.line.width = Pt(1.2)
            tf_badge = badge.text_frame
            tf_badge.word_wrap = False
            p_badge = tf_badge.paragraphs[0]
            p_badge.alignment = PP_ALIGN.CENTER
            r_badge = p_badge.add_run()
            r_badge.text = spec.cover.badge
            r_badge.font.name = spec.fonts.mono
            r_badge.font.size = Pt(11.5)
            r_badge.font.bold = True
            r_badge.font.color.rgb = accent_rgb

        tb_title = slide.shapes.add_textbox(Inches(0.72), Inches(2.05), Inches(6.55), Inches(2.45))
        tf_title = tb_title.text_frame
        tf_title.word_wrap = True
        p_title = tf_title.paragraphs[0]
        p_title.line_spacing = 1.12
        r_title = p_title.add_run()
        r_title.text = note.title or spec.title
        r_title.font.name = spec.fonts.sans
        r_title.font.size = Pt(38)
        r_title.font.bold = True
        r_title.font.color.rgb = fg_rgb

        subtitle_text = note.subtitle or spec.subtitle
        if subtitle_text:
            tb_sub = slide.shapes.add_textbox(Inches(0.74), Inches(4.52), Inches(6.2), Inches(0.95))
            tf_sub = tb_sub.text_frame
            tf_sub.word_wrap = True
            p_sub = tf_sub.paragraphs[0]
            p_sub.line_spacing = 1.25
            r_sub = p_sub.add_run()
            r_sub.text = subtitle_text
            r_sub.font.name = spec.fonts.sans
            r_sub.font.size = Pt(19)
            r_sub.font.color.rgb = muted_rgb

        notes_frame = slide.notes_slide.notes_text_frame
        if notes_frame is not None:
            notes_frame.text = note.text

    # Build ordered content slides
    for item in spec.slides:
        note = notes.get(item.slide)
        if note is None:
            raise ValueError(f"Missing Slide {item.slide} in notes/speaker_notes.md")
        img_path = resolve_within(
            deck_dir, Path("assets/png") / item.image, f"slide {item.slide} image"
        )
        accent_rgb = RGBColor(*hex_to_rgb(item.accent))

        slide = prs.slides.add_slide(blank_layout)
        fill = slide.background.fill
        fill.solid()
        fill.fore_color.rgb = bg_rgb

        if item.tag:
            tb_tag = slide.shapes.add_textbox(Inches(0.45), Inches(0.20), Inches(4.8), Inches(0.26))
            tf_tag = tb_tag.text_frame
            zero = Emu(0)
            tf_tag.margin_left = zero
            tf_tag.margin_top = zero
            tf_tag.margin_right = zero
            tf_tag.margin_bottom = zero
            r_tag = tf_tag.paragraphs[0].add_run()
            r_tag.text = item.tag
            r_tag.font.name = spec.fonts.mono
            r_tag.font.size = Pt(10.5)
            r_tag.font.bold = True
            r_tag.font.color.rgb = accent_rgb

        tb_title = slide.shapes.add_textbox(Inches(0.45), Inches(0.46), Inches(12.43), Inches(0.48))
        tf_title = tb_title.text_frame
        tf_title.word_wrap = True
        zero = Emu(0)
        tf_title.margin_left = zero
        tf_title.margin_top = zero
        tf_title.margin_right = zero
        tf_title.margin_bottom = zero
        r_title = tf_title.paragraphs[0].add_run()
        r_title.text = note.title
        r_title.font.name = spec.fonts.sans
        r_title.font.size = Pt(20.5)
        r_title.font.bold = True
        r_title.font.color.rgb = fg_rgb

        rule = slide.shapes.add_shape(
            MSO_SHAPE.RECTANGLE, Inches(0.45), Inches(1.02), Inches(12.43), Inches(0.02)
        )
        rule.fill.solid()
        rule.fill.fore_color.rgb = border_rgb
        rule.line.fill.background()

        slide.shapes.add_picture(
            str(img_path), Inches(0.37), Inches(1.16), width=Inches(12.60), height=Inches(5.83)
        )

        tb_num = slide.shapes.add_textbox(Inches(11.6), Inches(7.14), Inches(1.28), Inches(0.26))
        tf_num = tb_num.text_frame
        tf_num.margin_left = zero
        tf_num.margin_top = zero
        tf_num.margin_right = zero
        tf_num.margin_bottom = zero
        p_num = tf_num.paragraphs[0]
        p_num.alignment = PP_ALIGN.RIGHT
        r_num = p_num.add_run()
        r_num.text = item.footer
        r_num.font.name = spec.fonts.mono
        r_num.font.size = Pt(10)
        r_num.font.color.rgb = comment_rgb

        notes_frame = slide.notes_slide.notes_text_frame
        if notes_frame is not None:
            notes_frame.text = note.text

    prs.save(str(out_path))
    patch_ooxml_for_keynote(out_path)
    return out_path


def _extract_notes_text(notes_xml: bytes) -> str:
    """Extract concatenated paragraph text from one OOXML notes slide XML part."""
    root = _safe_xml_fromstring(notes_xml)
    paragraphs: list[str] = []
    for sp in root.findall(f".//{{{P_NS}}}sp"):
        ph = sp.find(f".//{{{P_NS}}}ph")
        if ph is not None and ph.attrib.get("type") == "body":
            for para in sp.findall(f".//{{{A_NS}}}p"):
                text = "".join(t.text or "" for t in para.findall(f".//{{{A_NS}}}t"))
                paragraphs.append(text)
            break
    return "\n".join(paragraphs).strip()


def check_pptx_archive(
    pptx_path: Path,
    expected_notes: list[tuple[int, str]],
) -> list[Finding]:
    """Verify OOXML validity, Keynote compatibility, media links, and notes sync.

    Parameters
    ----------
    pptx_path : Path
        Compiled ``.pptx`` archive to inspect.
    expected_notes : list of (int, str)
        Ordered ``(slide_number, canonical_notes_text)`` pairs matching the deck.

    Returns
    -------
    list of Finding
        Errors found in the archive.
    """
    findings: list[Finding] = []
    try:
        zin = zipfile.ZipFile(pptx_path, "r")
    except (zipfile.BadZipFile, OSError) as exc:
        return [Finding("error", f"Unable to open PPTX archive {pptx_path}: {exc}")]

    with zin:
        entries = set(zin.namelist())
        required_parts = ("ppt/presentation.xml", "ppt/_rels/presentation.xml.rels")
        for part in required_parts:
            if part not in entries:
                findings.append(Finding("error", f"PPTX missing required part {part}"))
        if findings:
            return findings

        try:
            pres_root = _safe_xml_fromstring(zin.read("ppt/presentation.xml"))
            rels_root = _safe_xml_fromstring(zin.read("ppt/_rels/presentation.xml.rels"))
        except (ET.ParseError, ValueError) as exc:
            return [Finding("error", f"Invalid presentation XML: {exc}")]

        rels_by_id = {
            rel.attrib["Id"]: rel.attrib
            for rel in rels_root.findall(f"{{{REL_NS}}}Relationship")
            if "Id" in rel.attrib
        }

        # Verify 16:9 widescreen dimensions without stale screen4x3 attribute
        sld_sz = pres_root.find(f"{{{P_NS}}}sldSz")
        if sld_sz is None:
            findings.append(Finding("error", "ppt/presentation.xml missing <p:sldSz>"))
        else:
            if sld_sz.attrib.get("type") == "screen4x3":
                findings.append(
                    Finding("error", "ppt/presentation.xml has stale type='screen4x3' on <p:sldSz>")
                )
            if sld_sz.attrib.get("cx") != str(SLIDE_WIDTH_EMU) or sld_sz.attrib.get("cy") != str(
                SLIDE_HEIGHT_EMU
            ):
                findings.append(
                    Finding(
                        "error",
                        f"<p:sldSz> size ({sld_sz.attrib.get('cx')}x{sld_sz.attrib.get('cy')}) "
                        f"does not match 16:9 ({SLIDE_WIDTH_EMU}x{SLIDE_HEIGHT_EMU})",
                    )
                )

        # Verify Keynote notesMasterIdLst placement when notesMaster relationship exists
        notes_master_rid = next(
            (rid for rid, attrs in rels_by_id.items() if attrs.get("Type") == NOTES_MASTER_REL),
            None,
        )
        if notes_master_rid is not None:
            children = list(pres_root)
            tags = [child.tag for child in children]
            nm_tag = f"{{{P_NS}}}notesMasterIdLst"
            sm_tag = f"{{{P_NS}}}sldMasterIdLst"
            if nm_tag not in tags:
                findings.append(
                    Finding(
                        "error",
                        "ppt/presentation.xml missing <p:notesMasterIdLst> (breaks Keynote import)",
                    )
                )
            else:
                nm_idx = tags.index(nm_tag)
                if sm_tag in tags and nm_idx != tags.index(sm_tag) + 1:
                    findings.append(
                        Finding(
                            "error",
                            "<p:notesMasterIdLst> must appear immediately after <p:sldMasterIdLst>",
                        )
                    )
                nm_id = children[nm_idx].find(f"{{{P_NS}}}notesMasterId")
                actual_rid = nm_id.attrib.get(f"{{{R_NS}}}id") if nm_id is not None else None
                if actual_rid != notes_master_rid:
                    findings.append(
                        Finding(
                            "error",
                            f"<p:notesMasterId> has {actual_rid!r}, expected {notes_master_rid!r}",
                        )
                    )

        # Verify slide count, per-slide image relationship, and notes synchronization
        sld_id_lst = pres_root.find(f"{{{P_NS}}}sldIdLst")
        slide_ids = sld_id_lst.findall(f"{{{P_NS}}}sldId") if sld_id_lst is not None else []
        if len(slide_ids) != len(expected_notes):
            findings.append(
                Finding(
                    "error",
                    f"PPTX contains {len(slide_ids)} slides, expected {len(expected_notes)}",
                )
            )
            return findings

        for idx, (sld_el, (slide_num, expected_text)) in enumerate(
            zip(slide_ids, expected_notes, strict=True), start=1
        ):
            rid = sld_el.attrib.get(f"{{{R_NS}}}id", "")
            target = rels_by_id.get(rid, {}).get("Target", "")
            slide_part = f"ppt/{target.lstrip('/')}"
            if slide_part not in entries:
                findings.append(Finding("error", f"Slide {slide_num} XML missing: {slide_part}"))
                continue

            try:
                _safe_xml_fromstring(zin.read(slide_part))
            except (ET.ParseError, ValueError) as exc:
                findings.append(Finding("error", f"Invalid XML in {slide_part}: {exc}"))
                continue

            slide_rels_part = f"ppt/slides/_rels/{Path(slide_part).name}.rels"
            if slide_rels_part not in entries:
                findings.append(
                    Finding(
                        "error", f"Slide {slide_num} missing relationships part {slide_rels_part}"
                    )
                )
                continue

            slide_rels = _safe_xml_fromstring(zin.read(slide_rels_part))
            rel_els = slide_rels.findall(f"{{{REL_NS}}}Relationship")
            has_image = any(r.attrib.get("Type") == IMAGE_REL for r in rel_els)
            if not has_image:
                findings.append(Finding("error", f"Slide {slide_num} (index {idx}) has no image"))

            notes_rel = next((r for r in rel_els if r.attrib.get("Type") == NOTES_SLIDE_REL), None)
            if notes_rel is None:
                if expected_text:
                    findings.append(Finding("error", f"Slide {slide_num} missing notes slide"))
                continue

            notes_target = Path("ppt/slides", notes_rel.attrib.get("Target", "")).as_posix()

            # Normalize relative parent segments inside archive
            normalized_parts: list[str] = []
            for segment in notes_target.split("/"):
                if segment == "..":
                    if normalized_parts:
                        normalized_parts.pop()
                elif segment and segment != ".":
                    normalized_parts.append(segment)
            notes_part = "/".join(normalized_parts)

            if notes_part not in entries:
                findings.append(
                    Finding("error", f"Slide {slide_num} notes XML missing: {notes_part}")
                )
                continue

            try:
                actual_notes = _extract_notes_text(zin.read(notes_part))
            except (ET.ParseError, ValueError) as exc:
                findings.append(Finding("error", f"Invalid notes XML in {notes_part}: {exc}"))
                continue

            if actual_notes != expected_text.strip():
                findings.append(
                    Finding(
                        "error",
                        f"Slide {slide_num} PPTX speaker notes differ from speaker_notes.md",
                    )
                )

    return findings


def check_deck(
    deck_dir: Path,
    pptx_path: Path | None = None,
    max_title_chars: int = DEFAULT_MAX_TITLE_CHARS,
) -> list[Finding]:
    """Validate manifest, notes, rendered PNGs, and compiled PPTX archive.

    Parameters
    ----------
    deck_dir : Path
        Root directory of the slide deck workspace.
    pptx_path : Path or None, default None
        Explicit ``.pptx`` archive path; defaults to the manifest ``output`` path
        when present on disk.
    max_title_chars : int, default 75
        Warning threshold for single-line content slide titles.

    Returns
    -------
    list of Finding
        Errors and warnings discovered during validation.
    """
    findings: list[Finding] = []
    try:
        spec = load_manifest(deck_dir)
    except (FileNotFoundError, ValueError, yaml.YAMLError) as exc:
        return [Finding("error", f"Manifest error: {exc}")]

    notes_path = deck_dir / "notes/speaker_notes.md"
    if not notes_path.exists():
        return [Finding("error", f"Missing canonical speaker notes: {notes_path}")]

    try:
        notes = parse_speaker_notes(notes_path)
    except ValueError as exc:
        return [Finding("error", f"Speaker notes error: {exc}")]

    manifest_slides: set[int] = set()
    expected_notes: list[tuple[int, str]] = []

    if spec.cover is not None:
        manifest_slides.add(spec.cover.slide)
        cover_png = resolve_within(deck_dir, Path("assets/png") / spec.cover.image, "cover.image")
        if not cover_png.exists():
            findings.append(Finding("error", f"Missing cover image: {cover_png}"))
        cover_note = notes.get(spec.cover.slide)
        if cover_note is None:
            findings.append(
                Finding(
                    "error", f"Cover Slide {spec.cover.slide} missing from notes/speaker_notes.md"
                )
            )
        else:
            if not (cover_note.title or spec.title):
                findings.append(Finding("error", f"Cover Slide {spec.cover.slide} has empty title"))
            expected_notes.append((spec.cover.slide, cover_note.text))

    for item in spec.slides:
        manifest_slides.add(item.slide)
        png_path = resolve_within(
            deck_dir, Path("assets/png") / item.image, f"slide {item.slide} image"
        )
        if not png_path.exists():
            findings.append(Finding("error", f"Slide {item.slide} missing image: {png_path}"))

        note = notes.get(item.slide)
        if note is None:
            findings.append(
                Finding("error", f"Slide {item.slide} missing from notes/speaker_notes.md")
            )
            continue
        if not note.title:
            findings.append(Finding("error", f"Slide {item.slide} has empty title"))
        elif len(note.title) > max_title_chars:
            findings.append(
                Finding(
                    "warning",
                    f"Slide {item.slide} title is {len(note.title)} chars "
                    f"(above {max_title_chars}-char single-line target): {note.title!r}",
                )
            )
        expected_notes.append((item.slide, note.text))

    for extra_slide in sorted(set(notes) - manifest_slides):
        findings.append(
            Finding(
                "warning",
                f"Slide {extra_slide} appears in notes/speaker_notes.md but not in deck.yaml",
            )
        )

    target_pptx = (
        pptx_path if pptx_path is not None else resolve_within(deck_dir, spec.output, "output")
    )
    if target_pptx.exists():
        if not any(f.level == "error" for f in findings):
            findings.extend(check_pptx_archive(target_pptx, expected_notes))
    elif pptx_path is not None:
        findings.append(Finding("error", f"PPTX file not found: {target_pptx}"))

    return findings


def run_doctor() -> int:
    """Check runtime dependencies and print an environment summary."""
    py_ok = sys.version_info >= (3, 11)
    checks: list[tuple[str, bool, bool, str]] = [
        ("python>=3.11", py_ok, True, sys.version.split()[0]),
        ("pyyaml", importlib.util.find_spec("yaml") is not None, True, "manifest parsing"),
        (
            "python-pptx",
            importlib.util.find_spec("pptx") is not None,
            True,
            "PPTX assembly (install build-slide-deck extra or run via uv run)",
        ),
        ("pillow", importlib.util.find_spec("PIL") is not None, True, "image sizing"),
        (
            "rsvg-convert",
            shutil.which("rsvg-convert") is not None,
            False,
            "preferred SVG-to-PNG rasterizer",
        ),
        (
            "cairosvg",
            importlib.util.find_spec("cairosvg") is not None,
            False,
            "fallback SVG-to-PNG rasterizer",
        ),
    ]

    failed = False
    for label, ok, required, note in checks:
        status = "OK" if ok else ("MISSING" if required else "optional")
        print(f"{status:8s}  {label:14s}  {note}")
        if required and not ok:
            failed = True

    has_rasterizer = shutil.which("rsvg-convert") is not None or (
        importlib.util.find_spec("cairosvg") is not None
    )
    if not has_rasterizer:
        print("WARN      svg-rasterizer  Install rsvg-convert (librsvg) or cairosvg for render")

    return 1 if failed else 0


def main(argv: list[str] | None = None) -> int:
    """Run the ``build-slide-deck`` command-line interface."""
    parser = argparse.ArgumentParser(
        description="Build, render, preview, and verify visual-first 16:9 slide decks."
    )
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("doctor", help="Check Python packages and SVG rasterizers")

    p_init = sub.add_parser("init", help="Scaffold a deck workspace")
    p_init.add_argument("folder", type=Path, help="Target deck workspace folder")
    p_init.add_argument("--force", action="store_true", help="Overwrite starter files")

    p_render = sub.add_parser("render", help="Rasterize assets/svg/*.svg to 2x PNGs")
    p_render.add_argument("folder", type=Path, help="Deck workspace folder")
    p_render.add_argument("--scale", type=int, default=2, help="Raster scale factor (default 2)")

    p_build = sub.add_parser("build", help="Build Keynote-compatible PPTX and HTML preview")
    p_build.add_argument("folder", type=Path, help="Deck workspace folder")
    p_build.add_argument(
        "--no-preview", action="store_true", help="Skip generating dist/preview.html"
    )

    p_preview = sub.add_parser("preview", help="Build dist/preview.html contact sheet only")
    p_preview.add_argument("folder", type=Path, help="Deck workspace folder")

    p_check = sub.add_parser("check", help="Validate manifest, notes sync, PNGs, and PPTX archive")
    p_check.add_argument("folder", type=Path, help="Deck workspace folder")
    p_check.add_argument("--pptx", type=Path, default=None, help="Explicit .pptx path to inspect")
    p_check.add_argument(
        "--max-title-chars",
        type=int,
        default=DEFAULT_MAX_TITLE_CHARS,
        help="Single-line title character warning limit (default 75)",
    )
    p_check.add_argument("--strict", action="store_true", help="Exit nonzero on warnings too")

    args = parser.parse_args(argv)

    if args.command == "doctor":
        return run_doctor()
    if args.command == "init":
        init_deck(args.folder, force=args.force)
        print(f"Initialized deck workspace in {args.folder}")
        return 0
    if args.command == "render":
        paths = render_svgs(args.folder, scale=args.scale)
        print(f"Rendered {len(paths)} PNG file(s) into {args.folder / 'assets/png'}")
        return 0
    if args.command == "build":
        pptx_out = build_pptx(args.folder)
        print(f"Wrote {pptx_out}")
        if not args.no_preview:
            html_out = build_preview(args.folder)
            print(f"Wrote {html_out}")
        return 0
    if args.command == "preview":
        html_out = build_preview(args.folder)
        print(f"Wrote {html_out}")
        return 0
    if args.command == "check":
        findings = check_deck(
            args.folder, pptx_path=args.pptx, max_title_chars=args.max_title_chars
        )
        for finding in findings:
            print(finding.format())
        errors = sum(f.level == "error" for f in findings)
        warnings = len(findings) - errors
        print(f"{errors} error(s), {warnings} warning(s)")
        return 1 if errors or (args.strict and warnings) else 0

    return 1


if __name__ == "__main__":
    raise SystemExit(main())
