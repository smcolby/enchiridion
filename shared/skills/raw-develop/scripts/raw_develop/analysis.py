"""Measure each RAW file: capture settings, tonal range, focus, and clipping.

Two quick darktable renders per image supply the default history (with the
as-shot white balance resolved for that image) and the scene-linear values the
tone equalizer's mask is computed from. rawpy supplies sensor clipping, a focus
measure, and a thumbnail for grouping.
"""

import math
from dataclasses import asdict, dataclass, fields, replace
from datetime import datetime
from pathlib import Path
from typing import SupportsFloat

import numpy as np
import rawpy
from PIL import ExifTags, Image
from scipy import ndimage

from .darktable import SIGMOID_WORKFLOW, Darktable
from .modules import EXPOSURE_VERSION, exposure_params, library, tone_equalizer_diameter
from .xmp import Step, iop_order_version, read_history, render_sidecar

EV_LIMITS = (-1.0, 3.5)
METER_EV = 1.0
MASK_FLOOR = 2.0**-16
THUMB_SIZE = 16
METHOD = 1
SATURATION_FRACTION = 0.97
FOCUS_TILES = (8, 6)
FOCUS_TOP_TILES = 3


@dataclass(frozen=True)
class Measurement:
    """Everything the culling and rendering steps need to know about one RAW.

    Attributes
    ----------
    name : str
        RAW file name.
    size : int
        File size in bytes, part of the cache key.
    mtime : float
        Modification time, part of the cache key.
    captured : str
        Capture time in ISO 8601, or empty when the file has none.
    exposure_time : float or None
        Shutter time in seconds, None when EXIF lacks it.
    f_number : float or None
        Aperture, None when EXIF lacks it.
    iso : float or None
        ISO sensitivity, None when EXIF lacks it.
    focal_length : float
        Focal length in millimeters.
    focal_length_35mm : float or None
        Full-frame equivalent focal length, None when EXIF lacks it.
    lens : str
        Lens model from EXIF.
    exposure_bias : float
        Exposure compensation dialed in on the camera, in stops.
    mask_dark : float
        10th percentile of the tone equalizer's mask luminance at 0 EV, in stops.
    mask_bright : float
        90th percentile of the same, in stops.
    sharpness : float
        Mean Laplacian variance of the sharpest tiles, scaled by 1e4.
    clipped : float
        Fraction of photosites at sensor saturation.
    thumb : list of float
        Brightness-normalized RGB thumbnail for similarity grouping.
    order_version : int
        darktable pipeline order version from the probe.
    method : int
        Measuring method version; a measurement taken by another method is stale.
    """

    name: str
    size: int
    mtime: float
    captured: str
    exposure_time: float | None
    f_number: float | None
    iso: float | None
    focal_length: float
    focal_length_35mm: float | None
    lens: str
    exposure_bias: float
    mask_dark: float
    mask_bright: float
    sharpness: float
    clipped: float
    thumb: list[float]
    order_version: int
    method: int

    @property
    def stem(self) -> str:
        """Return the file name without its extension."""
        return Path(self.name).stem

    @property
    def camera_gain(self) -> float | None:
        """Return the capture's light gathering in stops, or None without exposure EXIF."""
        if not (self.exposure_time and self.iso and self.f_number):
            return None
        return math.log2(self.exposure_time * self.iso / 100 / self.f_number**2)

    @property
    def needed_ev(self) -> float:
        """Return the exposure the camera's meter implies.

        That is :data:`METER_EV` with any exposure compensation undone, as
        darktable's own default does, since compensation is usually dialed in to
        protect highlights that the tone mapping already rolls off.
        """
        return METER_EV - self.exposure_bias

    @property
    def auto_ev(self) -> float:
        """Return :attr:`needed_ev` clamped to the range a render applies."""
        return clamp_ev(self.needed_ev)

    @property
    def captured_at(self) -> datetime | None:
        """Return the capture time, or None when unknown."""
        return datetime.fromisoformat(self.captured) if self.captured else None


def probe_path(cache: Path, raw: Path) -> Path:
    """Return where the default-history probe render of ``raw`` is cached.

    Parameters
    ----------
    cache : path-like
        Shoot cache folder.
    raw : path-like
        RAW file.

    Returns
    -------
    path
        Probe JPEG path.
    """
    return cache / "probe" / f"{raw.stem}.jpg"


def measure(raw: Path, dt: Darktable, cache: Path) -> Measurement:
    """Measure one RAW file, rendering probes into the cache.

    Parameters
    ----------
    raw : path-like
        RAW file.
    dt : Darktable
        Render pool.
    cache : path-like
        Shoot cache folder.

    Returns
    -------
    Measurement
        Capture settings and image measures.
    """
    # Pass a blank sidecar so darktable ignores any edit already next to the RAW
    probe = probe_path(cache, raw)
    blank = probe.with_suffix(".blank.xmp")
    blank.parent.mkdir(parents=True, exist_ok=True)
    blank.write_text(render_sidecar(raw.name, [], 0, [], apply_defaults=True), encoding="utf-8")
    dt.render(raw, probe, sidecar=blank, size=256, workflow=SIGMOID_WORKFLOW)
    history = read_history(probe)
    dark, bright = mask_deciles(_scene_linear(raw, history, dt, cache), tone_equalizer_diameter())
    sharpness, clipped, thumb = sensor_measures(raw)
    exif = _exif(probe)
    stat = raw.stat()
    return Measurement(
        name=raw.name,
        size=stat.st_size,
        mtime=stat.st_mtime,
        mask_dark=dark,
        mask_bright=bright,
        sharpness=sharpness,
        clipped=clipped,
        thumb=thumb,
        order_version=iop_order_version(probe),
        method=METHOD,
        **exif,
    )


def is_current(m: Measurement, raw: Path) -> bool:
    """Return whether a cached measurement still matches the file on disk.

    Parameters
    ----------
    m : Measurement
        Cached measurement.
    raw : path-like
        RAW file.

    Returns
    -------
    bool
        True when size and modification time are unchanged.
    """
    stat = raw.stat()
    return m.size == stat.st_size and m.mtime == stat.st_mtime


def to_json(m: Measurement) -> dict:
    """Return a JSON-ready dict for a measurement."""
    return asdict(m)


def from_json(d: dict) -> Measurement | None:
    """Rebuild a measurement from :func:`to_json` output.

    Parameters
    ----------
    d : dict
        One cached measurement.

    Returns
    -------
    Measurement or None
        The measurement, or None when another measuring method wrote it.
    """
    if d.keys() != {f.name for f in fields(Measurement)} or d["method"] != METHOD:
        return None
    return Measurement(**d)


def scene_history(history: list[Step]) -> list[Step]:
    """Return the history that renders the scene-linear values measured.

    The tone mapper is dropped and exposure zeroed so the render reads
    scene-linear values. Lens correction is added because its vignetting
    correction brightens the frame edges by up to 2 EV at wide apertures.

    Parameters
    ----------
    history : list of Step
        darktable's default history for the image.

    Returns
    -------
    list of Step
        Steps for the scene-linear measuring render.
    """
    neutral = [
        replace(s, modversion=EXPOSURE_VERSION, params=exposure_params(0.0))
        if s.operation == "exposure"
        else s
        for s in history
        if s.operation not in {"sigmoid", "filmicrgb", "lens"}
    ]
    return [*neutral, library()["lens"]]


def mask_deciles(rgb: np.ndarray, diameter: float) -> tuple[float, float]:
    """Return the deciles of the tone equalizer's mask luminance.

    darktable's mask is the RGB euclidean norm smoothed by an edge-aware filter;
    a Gaussian blur of its logarithm at the same diameter stands in for it.

    Parameters
    ----------
    rgb : ndarray
        Scene-linear RGB, shaped (height, width, 3).
    diameter : float
        Smoothing diameter as a percentage of the longest edge.

    Returns
    -------
    tuple of (float, float)
        10th and 90th percentiles of the smoothed mask, in stops.
    """
    norm = np.sqrt(np.square(np.clip(rgb, 0.0, None)).sum(axis=-1))
    log = np.log2(np.clip(norm, MASK_FLOOR, None))
    smooth = ndimage.gaussian_filter(log, diameter / 100 * max(log.shape) / 2)
    dark, bright = np.percentile(smooth, [10, 90])
    return float(dark), float(bright)


def _scene_linear(raw: Path, history: list[Step], dt: Darktable, cache: Path) -> np.ndarray:
    sidecar = cache / "probe" / f"{raw.stem}.neutral.xmp"
    sidecar.write_text(render_sidecar(raw.name, scene_history(history), 0, []), encoding="utf-8")
    pfm = cache / "probe" / f"{raw.stem}.neutral.pfm"
    dt.render(raw, pfm, sidecar=sidecar, size=600, icc="LIN_REC2020")
    rgb = _read_pfm(pfm)
    pfm.unlink()
    return rgb


def _read_pfm(path: Path) -> np.ndarray:
    with path.open("rb") as f:
        if f.readline().strip() != b"PF":
            raise ValueError(f"{path} is not an RGB PFM")
        width, height = map(int, f.readline().split())
        dtype = "<f4" if float(f.readline()) < 0 else ">f4"
        pixels = np.frombuffer(f.read(), dtype=dtype, count=width * height * 3)
    return np.flipud(pixels.reshape(height, width, 3)).astype(np.float32)


def clamp_ev(ev: float) -> float:
    """Clamp an exposure to the range a render applies.

    Parameters
    ----------
    ev : float
        Exposure in stops.

    Returns
    -------
    float
        ``ev`` limited to ``EV_LIMITS``.

    Examples
    --------
    >>> clamp_ev(5.0)
    3.5
    """
    return min(max(ev, EV_LIMITS[0]), EV_LIMITS[1])


def decode_half(raw: Path) -> np.ndarray:
    """Decode a RAW at half resolution with camera white balance.

    Parameters
    ----------
    raw : path-like
        RAW file.

    Returns
    -------
    ndarray
        8-bit RGB image, rotated to its display orientation.
    """
    with rawpy.imread(str(raw)) as r:
        return r.postprocess(half_size=True, use_camera_wb=True, no_auto_bright=True, output_bps=8)


def focus_tiles(rgb: np.ndarray) -> np.ndarray:
    """Return Laplacian variance per tile on a coarse grid.

    Parameters
    ----------
    rgb : ndarray
        8-bit RGB image from :func:`decode_half`.

    Returns
    -------
    ndarray
        Variance per tile, shaped (rows, cols), with more columns on landscape frames.
    """
    # Measure on a 2x box downsample so sensor noise does not read as detail
    grey = rgb.astype(np.float32).mean(axis=2) / 255
    h, w = (grey.shape[0] // 2) * 2, (grey.shape[1] // 2) * 2
    grey = grey[:h, :w].reshape(h // 2, 2, w // 2, 2).mean(axis=(1, 3))
    lap = 4 * grey[1:-1, 1:-1] - grey[:-2, 1:-1] - grey[2:, 1:-1] - grey[1:-1, :-2] - grey[1:-1, 2:]
    cols, rows = FOCUS_TILES if lap.shape[1] >= lap.shape[0] else FOCUS_TILES[::-1]
    return np.array(
        [
            [tile.var() for tile in np.array_split(band, cols, axis=1)]
            for band in np.array_split(lap, rows, axis=0)
        ]
    )


def sensor_measures(raw: Path) -> tuple[float, float, list[float]]:
    """Measure sharpness, sensor clipping, and a grouping thumbnail.

    Parameters
    ----------
    raw : path-like
        RAW file.

    Returns
    -------
    tuple of (float, float, list of float)
        Sharpness (mean variance of the sharpest tiles, scaled by 1e4), fraction of
        photosites at saturation, and the brightness-normalized thumbnail.
    """
    with rawpy.imread(str(raw)) as r:
        saturation = SATURATION_FRACTION * r.white_level
        clipped = float(np.mean(r.raw_image_visible >= saturation))
    rgb = decode_half(raw)
    tiles = focus_tiles(rgb).ravel()
    sharpness = float(np.sort(tiles)[-FOCUS_TOP_TILES:].mean() * 1e4)

    # Normalize the thumbnail by its mean so exposure differences do not split groups
    thumb = np.asarray(
        Image.fromarray(rgb).resize((THUMB_SIZE, THUMB_SIZE), Image.Resampling.BOX),
        dtype=np.float32,
    )
    thumb /= max(float(thumb.mean()), 1.0)
    return sharpness, clipped, [round(float(v), 4) for v in thumb.ravel()]


def _exif(probe: Path) -> dict:
    exif = Image.open(probe).getexif()
    tags = {ExifTags.TAGS.get(k, k): v for k, v in exif.items()}
    tags |= {ExifTags.TAGS.get(k, k): v for k, v in exif.get_ifd(ExifTags.IFD.Exif).items()}
    stamp = tags.get("DateTimeOriginal")
    captured = datetime.strptime(str(stamp), "%Y:%m:%d %H:%M:%S").isoformat() if stamp else ""
    return {
        "captured": captured,
        "exposure_time": _number(tags.get("ExposureTime")),
        "f_number": _number(tags.get("FNumber")),
        "iso": _number(tags.get("ISOSpeedRatings")),
        "focal_length": float(tags.get("FocalLength") or 0.0),
        "focal_length_35mm": _number(tags.get("FocalLengthIn35mmFilm")),
        "lens": str(tags.get("LensModel") or ""),
        "exposure_bias": float(tags.get("ExposureBiasValue") or 0.0),
    }


def _number(value: SupportsFloat | None) -> float | None:
    # Zero means the camera did not record the value
    number = float(value) if value is not None else 0.0
    return number if number > 0 else None
