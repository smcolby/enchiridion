"""Build the darktable history for each look.

Every look shares one scene-referred base: darktable's sigmoid defaults with
per-image white balance, solved exposure, lens correction, chroma denoise, a
soft tone equalizer, and capture sharpening. Looks differ only in color and
local contrast.
"""

from dataclasses import dataclass, replace

from . import modules
from .xmp import Step

CALIBRATION = "channelmixerrgb"


@dataclass(frozen=True)
class Look:
    """Color and texture settings layered on the shared base.

    Attributes
    ----------
    colorfulness : str
        Vendored color balance rgb preset name.
    chroma : float
        Global chroma added on top of the preset, as a fraction.
    vibrance : float
        Global vibrance added on top of the preset, as a fraction.
    local_contrast : float or None
        Local contrast detail over 100%, or None to leave the module off.
    """

    colorfulness: str
    chroma: float = 0.0
    vibrance: float = 0.0
    local_contrast: float | None = None


LOOKS = {
    "landscape": Look("colorfulness_standard", chroma=0.19, vibrance=0.02, local_contrast=0.15),
    "people": Look("colorfulness_skin"),
}

BASE_MODULES = ("lens", "denoise_chroma", "tone_equalizer_soft", "sharpen_aa_filter")


def build_history(
    probe: list[Step],
    look: Look,
    ev: float,
    calibration: Step | None = None,
    warm_shadows: float = 0.0,
) -> list[Step]:
    """Return the full history for one image.

    Parameters
    ----------
    probe : list of Step
        darktable's default sigmoid-workflow history for this image.
    look : Look
        Color and texture settings.
    ev : float
        Exposure in stops.
    calibration : Step, optional
        A ``channelmixerrgb`` step from a reference image, to hold one white balance
        across a group. Defaults to this image's own. The ``temperature`` step always
        stays the image's own: darktable renders a color cast when that module carries
        another file's as-shot coefficients.
    warm_shadows : float, optional
        Shadow warming for heavily pushed frames, as a fraction. Defaults to 0 (off).

    Returns
    -------
    list of Step
        History in application order.
    """
    steps = []
    for step in probe:
        if step.operation == CALIBRATION and calibration is not None:
            step = calibration
        elif step.operation == "exposure":
            step = replace(step, params=modules.exposure_params(ev))
        steps.append(step)

    library = modules.library()
    steps += [library[name] for name in BASE_MODULES]
    color = modules.with_chroma(library[look.colorfulness], look.chroma, look.vibrance)
    if warm_shadows:
        color = modules.with_warm_shadows(color, warm_shadows)
    steps.append(color)
    if look.local_contrast is not None:
        steps.append(modules.local_contrast(look.local_contrast))
    return steps
