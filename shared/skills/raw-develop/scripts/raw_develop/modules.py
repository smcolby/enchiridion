"""Pack and patch darktable module parameters.

Offsets follow darktable 5.0 parameter structs. Built-in presets are vendored
in ``data/modules.json`` so a render does not depend on the darktable
database of the machine running it.
"""

import json
import struct
from dataclasses import replace
from functools import cache
from pathlib import Path

from .xmp import Step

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
