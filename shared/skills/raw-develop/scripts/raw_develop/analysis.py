"""Measure each RAW file: capture settings, scene brightness, focus, and clipping.

Two quick darktable renders per image supply the default history (with the
as-shot white balance resolved for that image) and scene-linear luminance.
rawpy supplies sensor clipping, a focus measure, and a thumbnail for
grouping.
"""

import math
from dataclasses import asdict, dataclass, replace
from datetime import datetime
from pathlib import Path
from typing import SupportsFloat

import numpy as np
import rawpy
from PIL import ExifTags, Image

from .darktable import SIGMOID_WORKFLOW, Darktable
from .modules import exposure_params
from .xmp import Step, iop_order_version, read_history, render_sidecar

MIDDLE_GREY = 0.1845
REC2020_LUMINANCE = np.array([0.2627, 0.6780, 0.0593], dtype=np.float32)
EV_LIMITS = (-1.0, 3.5)
THUMB_SIZE = 16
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
    key : float
        Log-average scene luminance at 0 EV, trimmed to the 1st-99th percentiles.
    p99 : float
        99th percentile scene luminance at 0 EV.
    sharpness : float
        Mean Laplacian variance of the sharpest tiles, scaled by 1e4.
    clipped : float
        Fraction of photosites at sensor saturation.
    thumb : list of float
        Brightness-normalized RGB thumbnail for similarity grouping.
    order_version : int
        darktable pipeline order version from the probe.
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
    key: float
    p99: float
    sharpness: float
    clipped: float
    thumb: list[float]
    order_version: int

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
        """Return the exposure that puts the log-average luminance on middle grey."""
        return math.log2(MIDDLE_GREY / max(self.key, 1e-6))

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
    probe = probe_path(cache, raw)
    dt.render(raw, probe, size=256, workflow=SIGMOID_WORKFLOW)
    history = read_history(probe)
    key, p99 = _scene_luminance(raw, history, dt, cache)
    sharpness, clipped, thumb = sensor_measures(raw)
    exif = _exif(probe)
    stat = raw.stat()
    return Measurement(
        name=raw.name,
        size=stat.st_size,
        mtime=stat.st_mtime,
        key=key,
        p99=p99,
        sharpness=sharpness,
        clipped=clipped,
        thumb=thumb,
        order_version=iop_order_version(probe),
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


def from_json(d: dict) -> Measurement:
    """Rebuild a measurement from :func:`to_json` output."""
    return Measurement(**d)


def _scene_luminance(
    raw: Path, history: list[Step], dt: Darktable, cache: Path
) -> tuple[float, float]:
    # Drop the tone mapper and zero the exposure to read scene-linear values
    neutral = [
        replace(s, params=exposure_params(0.0)) if s.operation == "exposure" else s
        for s in history
        if s.operation not in {"sigmoid", "filmicrgb"}
    ]
    sidecar = cache / "probe" / f"{raw.stem}.neutral.xmp"
    sidecar.write_text(render_sidecar(raw.name, neutral, 0, []), encoding="utf-8")
    pfm = cache / "probe" / f"{raw.stem}.neutral.pfm"
    dt.render(raw, pfm, sidecar=sidecar, size=600, icc="LIN_REC2020")
    lum = np.clip(_read_pfm(pfm) @ REC2020_LUMINANCE, 1e-6, None)
    pfm.unlink()

    # Trim the extremes so specular highlights and black borders do not steer exposure
    lo, hi = np.percentile(lum, [1, 99])
    trimmed = lum[(lum >= lo) & (lum <= hi)]
    return float(np.exp(np.log(trimmed).mean())), float(hi)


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
    }


def _number(value: SupportsFloat | None) -> float | None:
    # Zero means the camera did not record the value
    number = float(value) if value is not None else 0.0
    return number if number > 0 else None
