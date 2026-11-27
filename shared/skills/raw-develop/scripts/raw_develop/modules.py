"""Pack and patch darktable module parameters.

Offsets follow darktable 5.6 parameter structs. Built-in presets are vendored
in ``data/modules.json`` so a render does not depend on the darktable
database of the machine running it.
"""

import json
import math
import struct
from collections.abc import Sequence
from dataclasses import replace
from functools import cache
from pathlib import Path

from .dust import Heal
from .xmp import MaskForm, Step, decode_params

DATA = Path(__file__).parent / "data/modules.json"

# exposure v7: mode, black, exposure, deflicker percentile, deflicker target,
# compensate exposure bias, compensate highlight preservation
_EXPOSURE = struct.Struct("<iffffii")
EXPOSURE_VERSION = 7

# toneequal v2 float offsets: whites and speculars bands (-1 and 0 EV), smoothing
# diameter, mask exposure compensation
_TE_TOP_BANDS = 7 * 4
_TE_DIAMETER = 9 * 4
_TE_EXPOSURE_BOOST = 14 * 4

# Mask luminance the tone equalizer pivots on, and the decile targets of its auto-adjust
_TE_FULCRUM = 2.0**-4
_TE_LOW = _TE_FULCRUM - 2.0**-7
_TE_HIGH = 2.0**-1 - _TE_FULCRUM

# colorbalancergb v5 float offsets
_CB_SHADOWS_CHROMA = 1 * 4
_CB_SHADOWS_HUE = 2 * 4
_CB_CHROMA_GLOBAL = 17 * 4
_CB_SATURATION_SHADOWS = 22 * 4
_CB_VIBRANCE = 29 * 4
_WARM_HUE_DEGREES = 45.0

# channelmixerrgb v3: four enums after 24 floats and 6 booleans, then x, y, temperature
_CM_TEMPERATURE = 136 + 8

# retouch v3: 300 form slots (formid, scale, algorithm, blur type, blur radius, fill mode,
# fill color, fill brightness, distort mode), then the module settings
_RETOUCH_SLOT = struct.Struct("<iiiifi3ffi")
_RETOUCH_SETTINGS = struct.Struct("<4i3fifi3ffi")
_RETOUCH_SLOTS = 300
_HEAL = 2
_DISTORT_FROM_RAW = 2

# Mask type and state flags, and the blend parameter offset of the mask group id
_MASK_CIRCLE = 1
_MASK_GROUP = 4
_MASK_CLONE = 8
_STATE_SHOW_USE = 3
_STATE_UNION = 8
_BLEND_MASK_ID = 24
_GROUP_ID = 1_900_000_000
_FEATHER = 0.6

# bilat v3: mode, highlights, shadows, detail (0.25 is 125%), midtone range
_BILAT = struct.Struct("<i4f")
_LOCAL_LAPLACIAN = 1

# hazeremoval v3: strength, distance, compatibility mode, adaptive window
_HAZE = struct.Struct("<ffii")
_HAZE_DISTANCE = 0.2


@cache
def library() -> dict[str, Step]:
    """Return the vendored module presets keyed by name.

    Returns
    -------
    dict of str to Step
        Enabled history steps built from ``data/modules.json``.
    """
    doc = json.loads(DATA.read_text(encoding="utf-8"))
    return {
        name: Step(
            operation=m["operation"],
            enabled=True,
            modversion=m["modversion"],
            params=bytes.fromhex(m["params"]),
            blendop_version=m["blendop_version"],
            blendop_params=m["blendop_params"],
        )
        for name, m in doc["modules"].items()
    }


def exposure_params(ev: float, black: float = 0.0) -> bytes:
    """Pack exposure parameters in manual mode without darktable's own compensations.

    Parameters
    ----------
    ev : float
        Exposure change in stops.
    black : float, optional
        Black level correction. Defaults to 0.

    Returns
    -------
    bytes
        An exposure v7 parameter struct.

    Examples
    --------
    >>> exposure_ev(exposure_params(1.5))
    1.5
    """
    return _EXPOSURE.pack(0, black, ev, 50.0, -4.0, 0, 0)


def exposure_ev(params: bytes) -> float:
    """Return the exposure change in stops from an exposure v7 struct.

    Parameters
    ----------
    params : bytes
        An exposure v7 parameter struct.

    Returns
    -------
    float
        Exposure change in stops.
    """
    return _EXPOSURE.unpack(params)[2]


def with_chroma(step: Step, chroma: float, vibrance: float) -> Step:
    """Set global chroma and vibrance on a color balance rgb step.

    Parameters
    ----------
    step : Step
        A colorbalancergb v5 step.
    chroma : float
        Global chroma change as a fraction (0.19 is +19%).
    vibrance : float
        Global vibrance as a fraction.

    Returns
    -------
    Step
        A copy with both values replaced.
    """
    raw = bytearray(step.params)
    struct.pack_into("<f", raw, _CB_CHROMA_GLOBAL, chroma)
    struct.pack_into("<f", raw, _CB_VIBRANCE, vibrance)
    return replace(step, params=bytes(raw))


def with_warm_shadows(step: Step, amount: float) -> Step:
    """Shift the shadows of a color balance rgb step toward orange.

    Counters the blue-teal cast that shade lit by open sky picks up when an
    underexposed frame is pushed several stops. The shadow saturation boost of
    the colorfulness presets is removed at the same time, since it amplifies
    that cast.

    Parameters
    ----------
    step : Step
        A colorbalancergb v5 step.
    amount : float
        Shadow lift chroma as a fraction; 0.06 neutralized a +3 EV push in testing.

    Returns
    -------
    Step
        A copy with the shadow lift and shadow saturation replaced.
    """
    raw = bytearray(step.params)
    struct.pack_into("<f", raw, _CB_SHADOWS_CHROMA, amount)
    struct.pack_into("<f", raw, _CB_SHADOWS_HUE, _WARM_HUE_DEGREES)
    struct.pack_into("<f", raw, _CB_SATURATION_SHADOWS, 0.0)
    return replace(step, params=bytes(raw))


def haze_removal(strength: float) -> Step:
    """Return a haze removal step at darktable's default distance.

    Parameters
    ----------
    strength : float
        Haze removal strength (darktable's default is 0.2).

    Returns
    -------
    Step
        A hazeremoval v3 step whose windows scale with the output size.
    """
    params = _HAZE.pack(strength, _HAZE_DISTANCE, 0, 1)
    return replace(library()["haze_removal"], params=params)


def tone_equalizer_diameter() -> float:
    """Return the tone equalizer mask's smoothing diameter.

    Returns
    -------
    float
        Diameter as a percentage of the longest image edge.
    """
    return struct.unpack_from("<f", library()["tone_equalizer"].params, _TE_DIAMETER)[0]


def tone_equalizer(dark: float, bright: float, sky: float = 0.0) -> Step:
    """Return the tone equalizer step with its mask centered on one image.

    The preset's bands sit between -8 and 0 EV of mask luminance. darktable's
    mask exposure compensation shifts the image's mask onto them; its GUI
    computes it from the mask histogram, which ``darktable-cli`` never does.
    This applies the same formula to deciles measured beforehand.

    Parameters
    ----------
    dark : float
        10th percentile of the image's mask luminance at its rendered exposure, in stops.
    bright : float
        90th percentile of the same, in stops.
    sky : float, optional
        Gain in stops for the whites and speculars bands (-1 and 0 EV), in place
        of the preset's -0.42 and -0.25. Defaults to 0, which leaves the preset's
        bands.

    Returns
    -------
    Step
        A toneequal v2 step.

    Examples
    --------
    >>> round(struct.unpack_from("<f", tone_equalizer(-3.0, 0.0).params, 56)[0], 2)
    -1.83
    """
    mix = 2.0**dark * _TE_HIGH + 2.0**bright * _TE_LOW
    boost = math.log2(_TE_FULCRUM * (_TE_LOW + _TE_HIGH) / mix)
    step = library()["tone_equalizer"]
    raw = bytearray(step.params)
    struct.pack_into("<f", raw, _TE_EXPOSURE_BOOST, boost)

    # Darken only the brightest tones, such as sky behind a backlit subject
    if sky:
        struct.pack_into("<2f", raw, _TE_TOP_BANDS, sky, sky)
    return replace(step, params=bytes(raw))


def local_contrast(detail: float) -> Step:
    """Return a local contrast step in local laplacian mode.

    Parameters
    ----------
    detail : float
        Detail boost as a fraction over 100% (0.15 is 115%, darktable's default is 0.25).

    Returns
    -------
    Step
        A bilat v3 step with darktable's default highlights, shadows and midtone range.
    """
    params = _BILAT.pack(_LOCAL_LAPLACIAN, 0.5, 0.5, detail, 0.5)
    return replace(library()["local_contrast"], params=params)


def retouch(heals: Sequence[Heal], blend_template: Step) -> tuple[Step, list[MaskForm]]:
    """Return a retouch step that heals each spot, and its mask shapes.

    Parameters
    ----------
    heals : sequence of Heal
        Planned heals, at most 300.
    blend_template : Step
        Any step whose default blend parameters can be reused; the mask group id
        is written into a copy.

    Returns
    -------
    tuple of (Step, list of MaskForm)
        The retouch step and the circle shapes plus the group that holds them.
        The step must be the last history item, where the shapes attach.

    Raises
    ------
    ValueError
        If there are more heals than retouch has slots.
    """
    if len(heals) > _RETOUCH_SLOTS:
        raise ValueError(f"retouch holds at most {_RETOUCH_SLOTS} shapes, got {len(heals)}")
    ids = [_GROUP_ID + 1 + i for i in range(len(heals))]
    slots = b"".join(
        _RETOUCH_SLOT.pack(i, 0, _HEAL, 0, 10.0, 0, 0.0, 0.0, 0.0, 0.0, _DISTORT_FROM_RAW)
        for i in ids
    )
    slots += bytes(_RETOUCH_SLOT.size * (_RETOUCH_SLOTS - len(heals)))
    settings = _RETOUCH_SETTINGS.pack(
        _HEAL, 0, 0, 0, -3.0, 0.0, 3.0, 0, 10.0, 0, 0.0, 0.0, 0.0, 0.0, 2000
    )
    blend = bytearray(decode_params(blend_template.blendop_params))
    struct.pack_into("<i", blend, _BLEND_MASK_ID, _GROUP_ID)
    step = Step("retouch", True, 3, slots + settings, blend_template.blendop_version, blend.hex())

    shapes = [
        MaskForm(
            formid=i,
            kind=_MASK_CIRCLE | _MASK_CLONE,
            name=f"dust #{n}",
            points=struct.pack("<4f", h.x, h.y, h.radius, h.radius * _FEATHER),
            count=1,
            source=struct.pack("<2f", h.source_x, h.source_y),
        )
        for n, (i, h) in enumerate(zip(ids, heals, strict=True), start=1)
    ]
    members = b"".join(
        struct.pack("<iiif", i, _GROUP_ID, _STATE_SHOW_USE | (_STATE_UNION if n else 0), 1.0)
        for n, i in enumerate(ids)
    )
    group = MaskForm(
        formid=_GROUP_ID,
        kind=_MASK_GROUP | _MASK_CLONE,
        name="grp retouch",
        points=members,
        count=len(ids),
        source=struct.pack("<2f", 0.0, 0.0),
    )
    return step, [*shapes, group]


def illuminant_temperature(step: Step) -> float:
    """Return the correlated color temperature stored in a color calibration step.

    Parameters
    ----------
    step : Step
        A channelmixerrgb v3 step.

    Returns
    -------
    float
        Illuminant temperature in kelvin.
    """
    return struct.unpack_from("<f", step.params, _CM_TEMPERATURE)[0]
