"""Map sensor dust across a shoot and plan a heal for each visible spot.

Dust sits at a fixed sensor position, so it is found in sensor coordinates:
half-size decodes without rotation, flattened by dividing out a wide blur, and
matched against round, soft dark templates. A spot counts when it appears in
frames from at least two scene groups; strongly round, dark spots on a smooth
background also count within a single frame. Heals are planned per image only
where that image's background is smooth enough for the spot to show, with the
heal source taken from the smoothest nearby patch.
"""

import math
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from pathlib import Path

import numpy as np
import rawpy
from scipy import ndimage, signal

SIGMAS = (3.5, 5.0, 7.5)
FLATTEN_SIGMA = 30
MARGIN = 40
CANDIDATE_SCORE = 0.72
CANDIDATE_DEPTH = 0.025
CONFIRM_SCORE = 0.6
CONFIRM_DEPTH = 0.015
CONFIRM_TEXTURE = 0.025
CONSENSUS_SCORE = 0.5
CONSENSUS_DEPTH = 0.02
CONSENSUS_TEXTURE = 0.025
CONSENSUS_SLACK = 9
LOCAL_SCORE = 0.8
LOCAL_DEPTH = 0.03
SMOOTH_TEXTURE = 0.02
VISIBLE_TEXTURE = 0.025
VISIBLE_DEPTH = 0.012
HEAL_SCALE = 1.4
SOURCE_DISTANCES = (2.2, 3.0, 4.0)
SOURCE_DIRECTIONS = 16
RING_OUTER = 1.6
RING_VARIATION = 0.05
SOURCE_COST = 0.06
MAX_HEALS = 300
RESIDUAL_DEPTH = 0.04


@dataclass(frozen=True)
class Spot:
    """One dust spot in half-size sensor pixels.

    Attributes
    ----------
    x, y : float
        Center.
    r : float
        Radius of the visible darkening.
    """

    x: float
    y: float
    r: float


@dataclass(frozen=True)
class Heal:
    """One planned heal, normalized the way darktable stores mask shapes.

    Attributes
    ----------
    x, y : float
        Spot center as fractions of sensor width and height.
    radius : float
        Heal radius as a fraction of the shorter sensor side.
    source_x, source_y : float
        Center of the patch copied over the spot, as fractions of width and height.
    """

    x: float
    y: float
    radius: float
    source_x: float
    source_y: float


@dataclass
class FrameMaps:
    """Per-pixel measures of one frame used for detection.

    Attributes
    ----------
    score : ndarray
        Best normalized cross-correlation with a round dark template.
    size : ndarray
        Index into ``SIGMAS`` of the best-matching template.
    depth : ndarray
        Local darkening relative to the surroundings, as a fraction.
    texture : ndarray
        Fine texture level; sky measures about 0.01, rock and foliage 0.06 or more.
    tone : ndarray
        Lightly smoothed luminance relative to the frame median, for matching
        heal sources to their surroundings.
    """

    score: np.ndarray
    size: np.ndarray
    depth: np.ndarray
    texture: np.ndarray
    tone: np.ndarray


def decode_sensor(raw: Path) -> np.ndarray:
    """Return linear luminance at half resolution in sensor orientation.

    Parameters
    ----------
    raw : path-like
        RAW file.

    Returns
    -------
    ndarray
        Float32 luminance, unrotated so every frame shares one coordinate system.
    """
    with rawpy.imread(str(raw)) as r:
        rgb = r.postprocess(
            half_size=True,
            user_flip=0,
            use_camera_wb=True,
            gamma=(1, 1),
            no_auto_bright=True,
            output_bps=16,
        )
    return rgb.astype(np.float32).mean(axis=2) + 1.0


def frame_maps(luminance: np.ndarray) -> FrameMaps:
    """Compute detection measures for one frame.

    Parameters
    ----------
    luminance : ndarray
        Output of :func:`decode_sensor`.

    Returns
    -------
    FrameMaps
        Match score, best template size, darkening, and texture per pixel.
    """
    ratio = _flatten(luminance)
    scores = np.stack([_ncc(ratio, _template(s)) for s in SIGMAS])
    smooth = ndimage.gaussian_filter(ratio, 2)
    depth = ndimage.gaussian_filter(ratio, 15) - ndimage.minimum_filter(smooth, 9)
    texture = ndimage.gaussian_filter(np.abs(ratio - ndimage.gaussian_filter(ratio, 1.5)), 15)
    tone = ndimage.gaussian_filter(luminance, 1.5)
    tone /= float(np.median(tone))
    return FrameMaps(
        score=scores.max(axis=0).astype(np.float16),
        size=np.argmax(scores, axis=0).astype(np.int8),
        depth=depth.astype(np.float16),
        texture=texture.astype(np.float16),
        tone=tone.astype(np.float16),
    )


def fixed_spots(frames: Sequence[FrameMaps], groups: Sequence[int]) -> list[Spot]:
    """Return spots that recur at one sensor position across scene groups.

    Only frames that are smooth at a candidate can confirm it. Busy texture
    matches the round template somewhere in most windows, so on a shoot of
    rock and foliage, textured frames would confirm noise as dust.

    Parameters
    ----------
    frames : sequence of FrameMaps
        Measures of each frame, all the same shape.
    groups : sequence of int
        Scene group of each frame; near-duplicate frames share a group and do
        not confirm each other.

    Returns
    -------
    list of Spot
        Confirmed spots.
    """
    spots: list[Spot] = []
    for f in frames:
        for x, y in _peaks(f, CANDIDATE_SCORE, CANDIDATE_DEPTH):
            if any(abs(x - s.x) <= 8 and abs(y - s.y) <= 8 for s in spots):
                continue
            window = (slice(max(y - 4, 0), y + 5), slice(max(x - 4, 0), x + 5))
            hits = [
                (g, i)
                for i, g in enumerate(frames)
                if g.texture[y, x] < CONFIRM_TEXTURE
                and g.score[window].max() > CONFIRM_SCORE
                and g.depth[window].max() > CONFIRM_DEPTH
            ]
            if len({groups[i] for _, i in hits}) < 2:
                continue
            sigma = float(np.median([SIGMAS[int(g.size[y, x])] for g, _ in hits]))
            spots.append(Spot(float(x), float(y), 2.5 * sigma))
    return spots


def consensus_spots(
    frames: Sequence[FrameMaps], groups: Sequence[int], known: Sequence[Spot]
) -> list[Spot]:
    """Return fainter spots whose round-spot score is high on average where smooth.

    Each frame contributes its match score only where its background is smooth.
    Dust scores well in every such frame and texture does not, so the average
    picks out spots too faint to pass the single-frame threshold.

    Parameters
    ----------
    frames : sequence of FrameMaps
        Measures of each frame, all the same shape.
    groups : sequence of int
        Scene group of each frame.
    known : sequence of Spot
        Spots already mapped, which are skipped.

    Returns
    -------
    list of Spot
        Additional spots smooth in frames from at least two groups.
    """
    total = np.zeros(frames[0].score.shape, dtype=np.float32)
    count = np.zeros(frames[0].score.shape, dtype=np.int16)
    for f in frames:
        # Take the best score within a few pixels, since spot centers wobble between frames
        best = ndimage.maximum_filter(f.score.astype(np.float32), CONSENSUS_SLACK)
        smooth = f.texture < CONSENSUS_TEXTURE
        total += np.where(smooth, best, 0)
        count += smooth
    mean = total / np.maximum(count, 1)
    mean[count < 2] = 0
    peaks = (mean == ndimage.maximum_filter(mean, 15)) & (mean > CONSENSUS_SCORE)
    peaks[:MARGIN] = False
    peaks[-MARGIN:] = False
    peaks[:, :MARGIN] = False
    peaks[:, -MARGIN:] = False
    found: list[Spot] = []
    for y, x in zip(*np.nonzero(peaks), strict=True):
        if any(abs(x - s.x) <= 10 and abs(y - s.y) <= 10 for s in [*known, *found]):
            continue
        smooth_frames = [i for i, f in enumerate(frames) if f.texture[y, x] < CONSENSUS_TEXTURE]
        if len({groups[i] for i in smooth_frames}) < 2:
            continue
        window = (slice(max(y - 6, 0), y + 7), slice(max(x - 6, 0), x + 7))
        depth = float(np.median([float(frames[i].depth[window].max()) for i in smooth_frames]))
        if depth < CONSENSUS_DEPTH:
            continue
        sigma = float(np.median([SIGMAS[int(frames[i].size[y, x])] for i in smooth_frames]))
        found.append(Spot(float(x), float(y), 2.5 * sigma))
    return found


def local_spots(frame: FrameMaps, known: Sequence[Spot]) -> list[Spot]:
    """Return strongly round, dark spots on a smooth background in one frame.

    Parameters
    ----------
    frame : FrameMaps
        Measures of the frame.
    known : sequence of Spot
        Spots already mapped, which are skipped.

    Returns
    -------
    list of Spot
        Spots found only in this frame.
    """
    found = []
    for x, y in _peaks(frame, LOCAL_SCORE, LOCAL_DEPTH):
        if frame.texture[y, x] > SMOOTH_TEXTURE:
            continue
        if any(abs(x - s.x) <= 10 and abs(y - s.y) <= 10 for s in known):
            continue
        found.append(Spot(float(x), float(y), 2.5 * SIGMAS[int(frame.size[y, x])]))
    return found


def plan_heals(frame: FrameMaps, spots: Sequence[Spot]) -> list[Heal]:
    """Plan heals for the spots that show in one frame.

    A spot is healed when its background is smooth and the frame shows some
    darkening there. Candidate sources sit in 16 directions at three distances,
    inside the frame and clear of other spots. The chosen source best matches
    the ring of pixels around the spot and is flat inside, so cloud edges and
    the horizon are not copied over the spot. Spots whose surrounding ring is
    not uniform, or with no well-matched source, are left alone: a faint spot
    reads better than a transplanted edge.

    Parameters
    ----------
    frame : FrameMaps
        Measures of the frame.
    spots : sequence of Spot
        Mapped spots, in half-size sensor pixels.

    Returns
    -------
    list of Heal
        Heals in darktable's normalized coordinates, at most ``MAX_HEALS``.
    """
    h, w = frame.texture.shape
    short = min(w, h)
    heals = []
    for s in spots:
        x, y = round(s.x), round(s.y)
        if not (0 <= x < w and 0 <= y < h):
            continue
        if frame.texture[y, x] > VISIBLE_TEXTURE or frame.depth[y, x] < VISIBLE_DEPTH:
            continue
        radius = s.r * HEAL_SCALE
        source = _best_source(frame, s, radius, spots)
        if source is None:
            continue
        heals.append(Heal(s.x / w, s.y / h, radius / short, source[0] / w, source[1] / h))
    return heals[:MAX_HEALS]


def residual(frame: FrameMaps, spots: Sequence[Spot], heals: Sequence[Heal]) -> int:
    """Count clearly visible spots in a frame that were left unhealed.

    Parameters
    ----------
    frame : FrameMaps
        Measures of the frame.
    spots : sequence of Spot
        Mapped spots, in half-size sensor pixels.
    heals : sequence of Heal
        Heals planned for the frame.

    Returns
    -------
    int
        Spots darker than ``RESIDUAL_DEPTH`` on a background smooth enough to
        show them, with no heal at their position.
    """
    h, w = frame.texture.shape
    healed = [(heal.x * w, heal.y * h) for heal in heals]
    count = 0
    for s in spots:
        x, y = round(s.x), round(s.y)
        if not (0 <= x < w and 0 <= y < h):
            continue
        if frame.texture[y, x] > VISIBLE_TEXTURE or frame.depth[y, x] < RESIDUAL_DEPTH:
            continue
        if any(math.hypot(s.x - hx, s.y - hy) < 3 for hx, hy in healed):
            continue
        count += 1
    return count


def to_json(heals: dict[str, list[Heal]], spots: Sequence[Spot], residuals: dict[str, int]) -> dict:
    """Return a JSON-ready record of the dust map, planned heals, and residual counts."""
    return {
        "spots": [asdict(s) for s in spots],
        "heals": {stem: [asdict(h) for h in hs] for stem, hs in heals.items()},
        "residual": residuals,
    }


def heals_from_json(doc: dict) -> dict[str, list[Heal]]:
    """Rebuild planned heals from :func:`to_json` output."""
    return {stem: [Heal(**h) for h in hs] for stem, hs in doc.get("heals", {}).items()}


def residual_from_json(doc: dict) -> dict[str, int]:
    """Return unhealed visible spot counts from :func:`to_json` output."""
    return {stem: int(n) for stem, n in doc.get("residual", {}).items()}


def _flatten(luminance: np.ndarray) -> np.ndarray:
    return luminance / ndimage.gaussian_filter(luminance, FLATTEN_SIGMA)


def _template(sigma: float) -> np.ndarray:
    half = int(3 * sigma)
    yy, xx = np.mgrid[-half : half + 1, -half : half + 1]
    t = -np.exp(-(xx**2 + yy**2) / (2 * sigma**2))
    return (t - t.mean()) / t.std()


def _ncc(image: np.ndarray, template: np.ndarray) -> np.ndarray:
    size = template.shape[0]
    corr = signal.fftconvolve(image, template[::-1, ::-1], mode="same")
    mean = ndimage.uniform_filter(image, size)
    var = ndimage.uniform_filter(image * image, size) - mean * mean
    return corr / (template.size * np.sqrt(np.maximum(var, 1e-12)))


def _peaks(frame: FrameMaps, score: float, depth: float) -> list[tuple[int, int]]:
    s = frame.score.astype(np.float32)
    mask = (s == ndimage.maximum_filter(s, 15)) & (s > score) & (frame.depth > depth)
    mask[:MARGIN] = False
    mask[-MARGIN:] = False
    mask[:, :MARGIN] = False
    mask[:, -MARGIN:] = False
    ys, xs = np.nonzero(mask)
    return list(zip(xs.tolist(), ys.tolist(), strict=True))


def _best_source(
    frame: FrameMaps, spot: Spot, radius: float, spots: Sequence[Spot]
) -> tuple[float, float] | None:
    h, w = frame.tone.shape
    reach = int(math.ceil(radius * RING_OUTER))
    yy, xx = np.mgrid[-reach : reach + 1, -reach : reach + 1]
    dist = np.hypot(xx, yy)
    ring = (dist >= radius) & (dist <= radius * RING_OUTER)
    inside = dist < radius
    target = _patch(frame.tone, spot.x, spot.y, reach)
    if target is None:
        return None
    target_ring = target[ring]
    scale = max(float(target_ring.mean()), 1e-3)

    # Skip spots on an edge or gradient, where a heal would transplant structure
    if float(target_ring.std()) / scale > RING_VARIATION:
        return None

    best: tuple[float, tuple[float, float]] | None = None
    for distance in SOURCE_DISTANCES:
        for k in range(SOURCE_DIRECTIONS):
            angle = 2 * math.pi * k / SOURCE_DIRECTIONS
            sx = spot.x + distance * radius * math.cos(angle)
            sy = spot.y + distance * radius * math.sin(angle)
            if not (reach <= sx < w - reach - 1 and reach <= sy < h - reach - 1):
                continue

            # A source overlapping another spot would copy that dust in
            others = (o for o in spots if o is not spot)
            if any(math.hypot(sx - o.x, sy - o.y) < radius + o.r * HEAL_SCALE for o in others):
                continue
            source = _patch(frame.tone, sx, sy, reach)
            if source is None:
                continue

            # Match the surroundings pixel for pixel, and keep the copied interior flat
            mismatch = float(np.abs(source[ring] - target_ring).mean()) / scale
            structure = float(source[inside].std()) / scale
            cost = mismatch + structure
            if best is None or cost < best[0]:
                best = (cost, (sx, sy))
    if best is None or best[0] > SOURCE_COST:
        return None
    return best[1]


def _patch(image: np.ndarray, x: float, y: float, reach: int) -> np.ndarray | None:
    cx, cy = round(x), round(y)
    if cy - reach < 0 or cx - reach < 0:
        return None
    patch = image[cy - reach : cy + reach + 1, cx - reach : cx + reach + 1].astype(np.float32)
    return patch if patch.shape == (2 * reach + 1, 2 * reach + 1) else None
