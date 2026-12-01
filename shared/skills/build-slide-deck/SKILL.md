---
name: build-slide-deck
description: >
  Build visual-first, image-heavy presentation decks (standalone SVG/PNG
  graphics, Keynote-compatible 16:9 PPTX, browser contact sheet, and
  synchronized speaker notes) with active-voice takeaway titles and zero
  bullet-point slides. Use when asked to create, structure, or refine a slide
  deck for a talk or team briefing.
---

# Build slide deck

Create clean, visual-first presentations where each slide communicates one clear
takeaway through custom graphics while detailed narration lives in speaker notes.

## Setup

Run the bundled CLI with the Python environment that has this repository's
package installed (with the `build-slide-deck` extra,
`python -m pip install -e ".[build-slide-deck]"`), or directly with `uv run`:

```bash
python <skill-dir>/scripts/deck.py doctor
# or without installing the extra:
uv run <skill-dir>/scripts/deck.py doctor
```

`<skill-dir>` is the folder containing this file, reached through your harness's
skills directory.

| Command | Purpose |
|---|---|
| `doctor` | Check Python, PyYAML, `python-pptx`, Pillow, and SVG rasterizers |
| `init <folder>` | Scaffold a deck folder (`deck.yaml`, `notes/speaker_notes.md`, asset dirs) |
| `render <folder>` | Rasterize `assets/svg/*.svg` to 2x PNGs in `assets/png/` |
| `build <folder>` | Assemble Keynote-compatible 16:9 `.pptx` and `dist/preview.html` |
| `preview <folder>` | Rebuild `dist/preview.html` contact sheet only |
| `animate <folder> <module> --name <stem>` | Render a looping GIF and static SVG master from a figure's `build_frame(t)` |
| `check <folder>` | Validate manifest, notes sync, title lengths, images (type, aspect, total size), and Keynote OOXML |

## 1. Scope and plan first

Read all referenced repositories, papers, and data files before drafting slides.
Ask the user for variable preferences before generating assets:

- **Audience and goal**: Background knowledge of the room and what listeners
  should remember.
- **Color palette**: Offer examples (Dracula dark, Alucard light, clean
  monochrome), and invite the user to specify any known palette for you to look
  up and follow (such as Nord, Catppuccin Mocha, Solarized Light, or Tokyo
  Night) or supply custom hex codes or brand guidelines.
- **Deck shape**: Cover slide inclusion, target slide count, and whether
  specific slides warrant generated artwork versus pure vector diagrams.
- **Deliverables**: Standalone SVG/PNG figures, an editable `.pptx` deck, a
  browser preview contact sheet, or all three.

Present a slide-by-slide plan listing each slide's active-voice title, visual
concept, and primary data source. Suggest splitting any slide that combines two
distinct ideas. Wait for user approval before drawing figures.

## 2. Slide and visual craft

- **No bullet lists on slides**: Aside from the section eyebrow, title, subtle
  divider, and slide counter, each content slide consists strictly of graphics
  with minimal labels, legends, or callouts. Put explanations and talking points
  in `notes/speaker_notes.md`.
- **Single-line active-voice titles**: Write each title in active voice stating
  the concrete takeaway (target 55-75 characters). Size titles so every title
  fits comfortably on one line above the header divider across Keynote,
  PowerPoint, and Google Slides.
- **Vector-first graphics**: Generate figures programmatically as clean SVG
  (`1440x666` content canvas; `1600x900` full-bleed cover) and rasterize at 2x
  resolution via `deck.py render` (`rsvg-convert`, with `cairosvg` fallback).
  Enforce legible typography (minimum 13-14 px logical font size), generous
  margins, and consistent semantic color roles from the chosen palette.
- **Animated slides**: Animate only when the user asks, and on one or two slides
  at most. Write a `build_frame(t)` function in `src/figures/` that returns the
  slide's SVG for `t` in `[0, 1)`, with every moving value periodic in `t`
  (period 1, such as `sin(2 * pi * t)`), then run `deck.py animate` and point
  that slide's `image` in `deck.yaml` at the `.gif`. `animate` renders at the
  viewBox size (1x by default, since GIF size grows with area), plays at
  `--fps` from 0.002 to 50, writes `build_frame(0)` as the static master in
  `assets/svg/`, and warns when every frame is identical or when
  `build_frame(1)` differs from `build_frame(0)`, which makes the loop jump
  when it restarts. It also notes a sudden change at `t = 0`, which is
  expected for artwork that changes in steps and otherwise points to a
  sawtooth such as `t % 1`. The two checks compare 32 px tiles and can miss an
  element smaller than about 3 px or a change too faint to cross their
  threshold, so watch the loop as well. On one gradient-heavy cover,
  `--dither none` cut the GIF from 4.6 to 2.0 MiB but banded the gradients.
  `animate` runs the module's code, so use it only on decks you wrote or
  reviewed.
- **Hybrid illustrations**: When anatomical, physical, or conceptual artwork
  clarifies a slide better than flat shapes, use an image-generation tool if the
  harness provides one to create text-free artwork matched to the slide
  background hex, then overlay crisp programmatic SVG callouts and leader lines
  in outer margins. If the harness has no image generator, build the figure in
  pure vector SVG.
- **Strict data fidelity**: Read plotted metrics, counts, grid patterns, and
  coordinates directly from primary files. Omit fabricated numbers; label
  schematic or qualitative axes explicitly without invented numeric ticks, and
  match denominators and rules across every comparison.

## 3. Workspace and manifest

Initialize each deck workspace with `deck.py init <folder>`:

- `deck.yaml`: deck title, subtitle, output `.pptx` path, font pair, hex
  palette, optional `cover` entry, and ordered `slides` list (`slide`, `tag`,
  `image`, optional `accent`, `footer`, and `caption`). Images live in
  `assets/png/` and may be `.png`, `.gif`, `.jpg`, or `.jpeg`.
- `notes/speaker_notes.md`: single canonical source of slide titles, subtitles,
  and speaker notes, formatted with `## Slide <N>: <Label>`, `**Title:** ...`,
  optional `**Subtitle:** ...`, and the notes as `- ` bullets or plain
  paragraphs. A bullet or paragraph may wrap across lines; each becomes one
  paragraph in the PPTX notes.
- `src/figures/`: figure generation scripts and shared palette constants.
- `assets/svg/`, `assets/png/`, `assets/raw/`: vector masters, 2x raster
  exports, and generated base artwork.
- `dist/`: compiled `.pptx` presentation and self-contained `preview.html`
  contact sheet.

## 4. Build and verify

1. Generate SVG figures into `assets/svg/` and rasterize with
   `deck.py render <folder>`.
2. Open and inspect every rendered PNG visually after each generation or layout
   edit to catch colliding text, clipped badges, misdirected leader lines, or
   cramped margins. For an animated slide, also inspect the sample frames in
   `dist/<name>_frames/`. Fix layout issues in SVG source and re-render before
   assembling the deck.
3. Run `deck.py build <folder>` to compile the 16:9 `.pptx` from `deck.yaml`,
   `notes/speaker_notes.md`, and `assets/png/`. The builder patches
   `ppt/presentation.xml` for Apple Keynote compatibility (inserting
   `<p:notesMasterIdLst>` immediately after `<p:sldMasterIdLst>` and writing
   explicit 16:9 EMU dimensions without `type="screen4x3"`) and writes
   `dist/preview.html`.
4. Run `deck.py check <folder>` (add `--strict` to fail on warnings such as
   long titles, images stretched into a slot of another shape, or images
   totaling more than `--max-media-mib`) and resolve every reported issue
   before delivering the deck.
