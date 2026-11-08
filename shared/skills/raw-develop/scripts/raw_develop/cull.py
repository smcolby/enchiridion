"""Group repeat shots, flag likely deletions, and pick a provisional best.

Every decision here is provisional. The skill's review step looks at the
photos and overrides these in ``develop.yaml``; sharpness in particular only
compares fairly between near-identical frames.
"""

import statistics
from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np

from .analysis import Measurement, clamp_ev

GROUP_MAX_GAP_S = 180.0
GROUP_MAX_DISTANCE = 0.3
GROUP_MAX_COLOR_DISTANCE = 0.25
SOFT_RATIO = 0.5
FOCUS_CHECK_PERCENTILE = 5
FOCUS_CHECK_MIN_FRAMES = 20
SHAKE_PERCENTILE = 10
MOTION_SHUTTER_S = 1 / 125
CLIPPED_LIMIT = 0.05
PUSHED_EV = 3.0
STABILIZATION_STOPS = 2.0
CROP_FACTOR = 1.5


@dataclass(frozen=True)
class Verdict:
    """Automatic culling outcome for one image.

    Attributes
    ----------
    delete : bool
        Whether the image is a delete candidate.
    reasons : list of str
        Why it is a delete candidate.
    flags : list of str
        Short file-name tags for the same problems, such as ``blurry``.
    warnings : list of str
        Problems worth a visual check that do not by themselves justify deletion.
    """

    delete: bool
    reasons: list[str]
    flags: list[str]
    warnings: list[str]


def thumb_distance(a: Measurement, b: Measurement) -> float:
    """Return the mean absolute difference between two grouping thumbnails.

    Parameters
    ----------
    a, b : Measurement
        Images to compare.

    Returns
    -------
    float
        0 for identical thumbnails; repeat shots measure under about 0.3.
    """
    return float(np.abs(np.asarray(a.thumb) - np.asarray(b.thumb)).mean())


def color_distance(a: Measurement, b: Measurement) -> float:
    """Return how differently two thumbnails distribute color, ignoring brightness.

    Parameters
    ----------
    a, b : Measurement
        Images to compare.

    Returns
    -------
    float
        Ten times the mean absolute difference of per-pixel RGB proportions;
        repeat shots measure under about 0.25.
    """
    ta = np.asarray(a.thumb).reshape(-1, 3)
    tb = np.asarray(b.thumb).reshape(-1, 3)
    pa = ta / np.maximum(ta.sum(axis=1, keepdims=True), 1e-6)
    pb = tb / np.maximum(tb.sum(axis=1, keepdims=True), 1e-6)
    return float(np.abs(pa - pb).mean() * 10)


def group_images(measurements: Sequence[Measurement]) -> list[list[Measurement]]:
    """Chain consecutive shots of the same scene into groups.

    Images are ordered by capture time. Each image joins the previous image's
    group when it was taken within ``GROUP_MAX_GAP_S`` seconds and its thumbnail
    is within both ``GROUP_MAX_DISTANCE`` and ``GROUP_MAX_COLOR_DISTANCE``.
    Images without a capture time stay single.

    Parameters
    ----------
    measurements : sequence of Measurement
        Images to group.

    Returns
    -------
    list of list of Measurement
        Groups in capture order, each in capture order.
    """
    timed = sorted((m for m in measurements if m.captured_at), key=lambda m: m.captured)
    groups: list[list[Measurement]] = []
    for m in timed:
        prev = groups[-1][-1] if groups else None
        if prev is not None and _same_scene(prev, m):
            groups[-1].append(m)
        else:
            groups.append([m])
    untimed = sorted((m for m in measurements if not m.captured_at), key=lambda m: m.name)
    return groups + [[m] for m in untimed]


def focus_floor(measurements: Sequence[Measurement]) -> float | None:
    """Return the sharpness below which a frame without siblings needs a focus check.

    Sharpness follows subject texture as much as focus, so it cannot flag a
    lone frame by itself. The least sharp few percent of a shoot are worth a
    look at full size.

    Parameters
    ----------
    measurements : sequence of Measurement
        Every image in the shoot.

    Returns
    -------
    float or None
        The shoot's 5th percentile sharpness, or None for shoots under 20 frames.
    """
    return _sharpness_percentile(measurements, FOCUS_CHECK_PERCENTILE)


def shake_floor(measurements: Sequence[Measurement]) -> float | None:
    """Return the sharpness at or below which a slow handheld frame counts as shaken.

    A slow shutter alone does not blur a stabilized frame, and low sharpness alone
    can be smooth subject matter. A frame with both is soft from camera shake.

    Parameters
    ----------
    measurements : sequence of Measurement
        Every image in the shoot.

    Returns
    -------
    float or None
        The shoot's 10th percentile sharpness, or None for shoots under 20 frames.
    """
    return _sharpness_percentile(measurements, SHAKE_PERCENTILE)


def may_show_motion(m: Measurement) -> bool:
    """Return whether a shutter is too slow to freeze a moving person.

    Parameters
    ----------
    m : Measurement
        Image to check.

    Returns
    -------
    bool
        True when the exposure is longer than 1/125 s, the usual floor for
        portraits of slow-moving people.
    """
    return bool(m.exposure_time and m.exposure_time > MOTION_SHUTTER_S)


def judge(
    m: Measurement,
    group: Sequence[Measurement],
    floor: float | None = None,
    shake: float | None = None,
) -> Verdict:
    """Flag one image against fixed limits and against the rest of its group.

    Parameters
    ----------
    m : Measurement
        Image to judge.
    group : sequence of Measurement
        Its group, including ``m``.
    floor : float, optional
        Shoot sharpness from :func:`focus_floor`; a lone frame at or below it
        gets a focus warning.
    shake : float, optional
        Shoot sharpness from :func:`shake_floor`; a slow handheld frame at or
        below it is a delete candidate.

    Returns
    -------
    Verdict
        Delete reasons and softer warnings.
    """
    reasons = []
    flags = []
    others = [o.sharpness for o in group if o.name != m.name]
    if others and m.sharpness < SOFT_RATIO * statistics.median(others):
        reasons.append("soft compared with similar shots")
        flags.append("blurry")

    # Treat a slow handheld frame among the shoot's least sharp as shaken
    is_slow = _slow_shutter(m)
    shutter = f"1/{1 / (m.exposure_time or 1):.0f} s"
    is_shaken = is_slow and shake is not None and m.sharpness <= shake
    if is_shaken:
        reasons.append(f"soft at a slow handheld shutter ({shutter})")
        if "blurry" not in flags:
            flags.append("blurry")
    if m.clipped > CLIPPED_LIMIT:
        reasons.append(f"blown highlights ({m.clipped:.0%} of the sensor clipped)")
        flags.append("blown")

    warnings = []
    if not others and floor is not None and m.sharpness <= floor:
        warnings.append("among the least sharp in the shoot with no similar shot, check focus")
    if m.needed_ev >= PUSHED_EV:
        warnings.append(f"pushed +{m.needed_ev:.1f} EV, check shade for blue")
    if is_slow and not is_shaken:
        warnings.append(f"slow handheld shutter ({shutter})")
    if m.f_number and m.f_number >= 16:
        warnings.append(f"f/{m.f_number:g}: diffraction, check sky for dust")
    return Verdict(delete=bool(reasons), reasons=reasons, flags=flags, warnings=warnings)


def pick_best(group: Sequence[Measurement], deleted: set[str]) -> str:
    """Return the provisional best image of a group.

    Parameters
    ----------
    group : sequence of Measurement
        Images in one group.
    deleted : set of str
        Names already marked as delete candidates, used only if nothing else remains.

    Returns
    -------
    str
        Name of the sharpest image that is not a delete candidate.
    """
    keep = [m for m in group if m.name not in deleted] or list(group)
    return max(keep, key=lambda m: m.sharpness).name


def synced_exposures(group: Sequence[Measurement]) -> dict[str, float]:
    """Return one consistent exposure per image across a group.

    Each image's automatic exposure is converted to scene terms by adding its
    capture gain (shutter, aperture, ISO). The group's median scene exposure is
    then converted back per image, so frames of one scene render equally bright
    even when the camera's settings or the framing changed between them.

    Parameters
    ----------
    group : sequence of Measurement
        Images in one group.

    Returns
    -------
    dict of str to float
        Exposure in stops per image name. Falls back to each image's own
        exposure when any image lacks exposure EXIF.
    """
    gains: dict[str, float] = {}
    for m in group:
        gain = m.camera_gain
        if gain is None:
            return {o.name: o.auto_ev for o in group}
        gains[m.name] = gain
    scene = statistics.median(m.needed_ev + gains[m.name] for m in group)
    return {m.name: clamp_ev(scene - gains[m.name]) for m in group}


def _same_scene(a: Measurement, b: Measurement) -> bool:
    start, end = a.captured_at, b.captured_at
    if start is None or end is None:
        return False
    gap = (end - start).total_seconds()
    return (
        gap <= GROUP_MAX_GAP_S
        and thumb_distance(a, b) <= GROUP_MAX_DISTANCE
        and color_distance(a, b) <= GROUP_MAX_COLOR_DISTANCE
    )


def _sharpness_percentile(measurements: Sequence[Measurement], percentile: float) -> float | None:
    # Percentiles of small shoots are too coarse to compare frames against
    if len(measurements) < FOCUS_CHECK_MIN_FRAMES:
        return None
    return float(np.percentile([m.sharpness for m in measurements], percentile))


def _slow_shutter(m: Measurement) -> bool:
    # Reciprocal rule on the full-frame equivalent focal length, plus stabilization
    if not m.exposure_time or not m.focal_length:
        return False
    equivalent = m.focal_length_35mm or m.focal_length * CROP_FACTOR
    return m.exposure_time > 2**STABILIZATION_STOPS / equivalent
