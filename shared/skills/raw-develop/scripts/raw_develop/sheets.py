"""Draw contact sheets for culling, render review, focus, and motion checks.

Sheets are paged so each page stays legible when viewed whole: one row per
group (wrapping long groups), with the provisional pick outlined in green and
delete candidates in red.
"""

import io
from collections.abc import Callable, Sequence
from pathlib import Path

import numpy as np
import rawpy
from PIL import Image, ImageDraw, ImageOps
from scipy import ndimage

from .analysis import Measurement, decode_half, focus_tiles
from .dust import Heal, decode_sensor
from .plan import ImagePlan, Plan, motion_checks
from .shoot import Shoot

TILE = 330
LABEL = 64
HEADER = 34
COLUMNS = 6
PAGE_HEIGHT = 2200
BORDER = 7
PICK = (46, 125, 50)
DELETE = (198, 40, 40)
PLAIN = (200, 200, 200)
CROP = (520, 400)

Loader = Callable[[str], Image.Image]


def embedded_preview(shoot: Shoot, measurements: dict[str, Measurement]) -> Loader:
    """Return a loader for the camera's embedded JPEG preview.

    Parameters
    ----------
    shoot : Shoot
        Shoot paths.
    measurements : dict of str to Measurement
        Measurements by file stem, for file names.

    Returns
    -------
    callable
        Maps a stem to its upright preview image.
    """

    def load(stem: str) -> Image.Image:
        with rawpy.imread(str(shoot.raw_dir / measurements[stem].name)) as r:
            thumb = r.extract_thumb()
        # JPEG previews arrive as encoded bytes, bitmap previews as arrays
        if isinstance(thumb.data, bytes):
            return ImageOps.exif_transpose(Image.open(io.BytesIO(thumb.data)))
        return Image.fromarray(thumb.data)

    return load


def rendered_preview(shoot: Shoot) -> Loader:
    """Return a loader for review-size renders.

    Parameters
    ----------
    shoot : Shoot
        Shoot paths.

    Returns
    -------
    callable
        Maps a stem to its rendered preview.
    """
    return lambda stem: Image.open(shoot.preview_dir / f"{stem}.jpg")


def group_sheets(
    plan: Plan,
    measurements: dict[str, Measurement],
    load: Loader,
    out_dir: Path,
    prefix: str,
    evs: dict[str, float] | None = None,
) -> list[Path]:
    """Draw paged contact sheets with one row block per group.

    Parameters
    ----------
    plan : Plan
        Groups, picks, and flags.
    measurements : dict of str to Measurement
        Measurements by file stem.
    load : callable
        Maps a stem to an image.
    out_dir : path-like
        Folder for the pages.
    prefix : str
        File name prefix, such as ``cull``.
    evs : dict of str to float, optional
        Exposure per stem to print under each tile.

    Returns
    -------
    list of path
        Page files in order.
    """
    blocks = [_group_block(gid, plan, measurements, load, evs) for gid in plan.groups]
    pages: list[list[Image.Image]] = [[]]
    for block in blocks:
        if pages[-1] and sum(b.height for b in pages[-1]) + block.height > PAGE_HEIGHT:
            pages.append([])
        pages[-1].append(block)

    out_dir.mkdir(parents=True, exist_ok=True)
    for stale in out_dir.glob(f"{prefix}-*.jpg"):
        stale.unlink()
    paths = []
    for i, page in enumerate(pages, start=1):
        sheet = Image.new("RGB", (COLUMNS * TILE, sum(b.height for b in page)), "white")
        y = 0
        for block in page:
            sheet.paste(block, (0, y))
            y += block.height
        path = out_dir / f"{prefix}-{i}.jpg"
        sheet.save(path, quality=88)
        paths.append(path)
    return paths


def motion_sheets(
    plan: Plan, measurements: dict[str, Measurement], load: Loader, out_dir: Path
) -> list[Path]:
    """Draw people frames shot too slowly to freeze motion, two whole frames per page.

    Frames are drawn at the embedded preview's size (about 1600 pixels on the
    long edge), where a smeared hand shows beside a sharp face.

    Parameters
    ----------
    plan : Plan
        Reviewed groups and looks.
    measurements : dict of str to Measurement
        Measurements by file stem.
    load : callable
        Maps a stem to an image.
    out_dir : path-like
        Folder for the pages.

    Returns
    -------
    list of path
        Page files in order; empty when no frame needs the check.
    """
    out_dir.mkdir(parents=True, exist_ok=True)
    for stale in out_dir.glob("motion-*.jpg"):
        stale.unlink()
    stems = motion_checks(plan, measurements)
    paths = []
    for i in range(0, len(stems), 2):
        frames = []
        for stem in stems[i : i + 2]:
            im = load(stem).convert("RGB")
            exposure = measurements[stem].exposure_time or 1
            draw = ImageDraw.Draw(im)
            draw.rectangle((0, 0, 330, 36), fill="black")
            draw.text((8, 6), f"{stem}  1/{1 / exposure:.0f} s", fill="yellow", font_size=24)
            frames.append(im)

        # Stack landscape frames and place portrait frames side by side
        is_stacked = all(f.width > f.height for f in frames)
        if is_stacked:
            size = (max(f.width for f in frames), sum(f.height for f in frames))
        else:
            size = (sum(f.width for f in frames), max(f.height for f in frames))
        page = Image.new("RGB", size, "black")
        offset = 0
        for f in frames:
            page.paste(f, (0, offset) if is_stacked else (offset, 0))
            offset += f.height if is_stacked else f.width
        path = out_dir / f"motion-{i // 2 + 1}.jpg"
        page.save(path, quality=90)
        paths.append(path)
    return paths


def focus_sheet(
    shoot: Shoot,
    measurements: dict[str, Measurement],
    stems: Sequence[str],
    out: Path,
    center: tuple[float, float] | None = None,
) -> Path:
    """Draw brightened half-resolution crops for judging focus and expressions.

    Parameters
    ----------
    shoot : Shoot
        Shoot paths.
    measurements : dict of str to Measurement
        Measurements by file stem.
    stems : sequence of str
        Images to crop.
    out : path-like
        Sheet file.
    center : tuple of float, optional
        Crop center as fractions of width and height, such as ``(0.5, 0.35)`` for
        the eyes in a centered headshot. Defaults to each image's sharpest tile.

    Returns
    -------
    path
        ``out``.
    """
    cols = 4
    w, h = CROP
    sheet = Image.new("RGB", (cols * w, -(-len(stems) // cols) * h), "black")
    for i, stem in enumerate(stems):
        rgb = decode_half(shoot.raw_dir / measurements[stem].name)
        if center is None:
            tiles = focus_tiles(rgb)
            row, col = np.unravel_index(int(np.argmax(tiles)), tiles.shape)
            cy = int((row + 0.5) * rgb.shape[0] / tiles.shape[0])
            cx = int((col + 0.5) * rgb.shape[1] / tiles.shape[1])
        else:
            cx, cy = int(center[0] * rgb.shape[1]), int(center[1] * rgb.shape[0])
        top = min(max(cy - h // 2, 0), rgb.shape[0] - h)
        left = min(max(cx - w // 2, 0), rgb.shape[1] - w)
        # Stretch so the crop's 99th percentile sits near white
        patch = rgb[top : top + h, left : left + w].astype(np.float32)
        gain = 235 / max(float(np.percentile(patch, 99)), 1.0)
        crop = Image.fromarray(np.clip(patch * gain, 0, 255).astype(np.uint8))
        draw = ImageDraw.Draw(crop)
        draw.text(
            (8, 6), f"{stem}  sharp {measurements[stem].sharpness:.0f}", fill="yellow", font_size=22
        )
        sheet.paste(crop, ((i % cols) * w, (i // cols) * h))
    out.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(out, quality=90)
    return out


def dust_sheets(
    shoot: Shoot,
    measurements: dict[str, Measurement],
    heals: dict[str, list[Heal]],
    out_dir: Path,
    per_page: int = 2,
) -> list[Path]:
    """Draw planned heals over a contrast-stretched view of each frame.

    Frames are shown in sensor orientation with local contrast exaggerated
    twelvefold, so dust reads as dark dots; each planned heal is circled in red.

    Parameters
    ----------
    shoot : Shoot
        Shoot paths.
    measurements : dict of str to Measurement
        Measurements by file stem.
    heals : dict of str to list of Heal
        Planned heals by file stem.
    out_dir : path-like
        Folder for the pages.
    per_page : int, optional
        Frames per page. Defaults to 2.

    Returns
    -------
    list of path
        Page files in order.
    """
    out_dir.mkdir(parents=True, exist_ok=True)
    for stale in out_dir.glob("dust-*.jpg"):
        stale.unlink()
    width = 1500
    stems = sorted(heals)
    paths = []
    for page, start in enumerate(range(0, len(stems), per_page), start=1):
        rows = []
        for stem in stems[start : start + per_page]:
            lum = decode_sensor(shoot.raw_dir / measurements[stem].name)
            ratio = lum / ndimage.gaussian_filter(lum, 30)
            view = np.clip((ratio - 1.0) * 12 + 0.5, 0, 1)
            im = Image.fromarray((view * 255).astype(np.uint8)).convert("RGB")
            draw = ImageDraw.Draw(im)
            short = min(im.size)
            for h in heals[stem]:
                x, y, r = h.x * im.width, h.y * im.height, h.radius * short
                draw.ellipse((x - r, y - r, x + r, y + r), outline=DELETE, width=3)
            im = im.resize((width, round(width * im.height / im.width)))
            label = f"{stem}  {len(heals[stem])} heals"
            ImageDraw.Draw(im).text((8, 6), label, fill=(255, 255, 0), font_size=24)
            rows.append(im)
        sheet = Image.new("RGB", (width, sum(r.height + 6 for r in rows)))
        y = 0
        for row in rows:
            sheet.paste(row, (0, y))
            y += row.height + 6
        path = out_dir / f"dust-{page}.jpg"
        sheet.save(path, quality=90)
        paths.append(path)
    return paths


def _group_block(
    gid: str,
    plan: Plan,
    measurements: dict[str, Measurement],
    load: Loader,
    evs: dict[str, float] | None,
) -> Image.Image:
    group = plan.groups[gid]
    rows = -(-len(group.images) // COLUMNS)
    block = Image.new("RGB", (COLUMNS * TILE, HEADER + rows * (TILE + LABEL)), "white")
    draw = ImageDraw.Draw(block)
    title = f"{gid}  {len(group.images)} photo(s)  look: {group.look}  sync: {group.sync}"
    if group.note:
        title += f"  ({group.note})"
    draw.text((8, 6), title, fill="black", font_size=22)

    for i, stem in enumerate(group.images):
        image = plan.images.get(stem, ImagePlan())
        x, y = (i % COLUMNS) * TILE, HEADER + (i // COLUMNS) * (TILE + LABEL)
        color = DELETE if image.delete else PICK if stem == group.pick else PLAIN
        draw.rectangle((x + 2, y + 2, x + TILE - 3, y + TILE - 3), outline=color, width=BORDER)
        thumb = load(stem).convert("RGB")
        thumb.thumbnail((TILE - 2 * BORDER - 6, TILE - 2 * BORDER - 6))
        tx = x + (TILE - thumb.width) // 2
        ty = y + (TILE - thumb.height) // 2
        block.paste(thumb, (tx, ty))

        # Label with the name, key measures, and the first flag or warning
        m = measurements[stem]
        line = f"{stem}  sharp {m.sharpness:.0f}"
        if evs is not None:
            line += f"  ev {evs[stem]:+.2f}"
        draw.text((x + 6, y + TILE + 2), line, fill="black", font_size=18)
        note = (image.reasons or image.warnings or [""])[0]
        if note:
            fill = DELETE if image.delete else (90, 90, 90)
            draw.text((x + 6, y + TILE + 24), note[:38], fill=fill, font_size=16)
    return block
