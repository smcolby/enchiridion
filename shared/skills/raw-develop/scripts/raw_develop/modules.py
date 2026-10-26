"""Pack and patch darktable module parameters.

Offsets follow darktable 5.0 parameter structs. Built-in presets are vendored
in ``data/modules.json`` so a render does not depend on the darktable
database of the machine running it.
"""

import json
import struct
from collections.abc import Sequence
from dataclasses import replace
from functools import cache
from pathlib import Path

from .dust import Heal
from .xmp import MaskForm, Step, decode_params

DATA = Path(__file__).parent / "data/modules.json"

# exposure v6: mode, black, exposure, deflicker percentile, deflicker target, compensate bias
_EXPOSURE = struct.Struct("<iffffi")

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
    """Pack exposure parameters in manual mode without exposure-bias compensation.

    Parameters
    ----------
    ev : float
        Exposure change in stops.
    black : float, optional
        Black level correction. Defaults to 0.

    Returns
    -------
    bytes
        An exposure v6 parameter struct.

    Examples
    --------
    >>> exposure_ev(exposure_params(1.5))
    1.5
    """
    return _EXPOSURE.pack(0, black, ev, 50.0, -4.0, 0)


def exposure_ev(params: bytes) -> float:
    """Return the exposure change in stops from an exposure v6 struct.

    Parameters
    ----------
    params : bytes
        An exposure v6 parameter struct.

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
        Shadow lift chroma as a fraction; 0.06 neutralized a +3.5 EV push in testing.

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
