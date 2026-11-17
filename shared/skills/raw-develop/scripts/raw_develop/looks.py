"""Build the darktable history for each look.

Every look shares one scene-referred base: darktable's sigmoid defaults with
per-image white balance, metered exposure, lens correction, chroma denoise, a
tone equalizer centered on each image that lifts shadows and holds back
highlights, and capture sharpening. Looks differ only in color and local
contrast.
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
        Global chroma added on top of the preset, as a fraction; negative mutes.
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
    "landscape": Look("colorfulness_standard", vibrance=0.02, local_contrast=0.15),
    "people": Look("colorfulness_skin", chroma=-0.25),
}

BASE_MODULES = ("lens", "denoise_chroma")


def build_history(
    probe: list[Step],
    look: Look,
    ev: float,
    mask: tuple[float, float],
    calibration: Step | None = None,
    warm_shadows: float = 0.0,
    haze: float = 0.0,
    sky: float = 0.0,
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
    mask : tuple of (float, float)
        10th and 90th percentiles of the tone equalizer's mask luminance at 0 EV,
        in stops.
    calibration : Step, optional
        A ``channelmixerrgb`` step from a reference image, to hold one white balance
        across a group. Defaults to this image's own. The ``temperature`` step always
        stays the image's own: darktable renders a color cast when that module carries
        another file's as-shot coefficients.
    warm_shadows : float, optional
        Shadow warming for heavily pushed frames, as a fraction. Defaults to 0 (off).
    haze : float, optional
        Haze removal strength. Defaults to 0 (off).
    sky : float, optional
        Tone equalizer gain in stops for the brightest tones, to recover bright
        sky behind backlit subjects. Defaults to 0 (the preset's bands).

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
            step = replace(
                step, modversion=modules.EXPOSURE_VERSION, params=modules.exposure_params(ev)
            )
        steps.append(step)

    library = modules.library()
    steps += [library[name] for name in BASE_MODULES]
    steps.append(modules.tone_equalizer(mask[0] + ev, mask[1] + ev, sky))
    steps.append(library["sharpen_aa_filter"])
    if haze:
        steps.append(modules.haze_removal(haze))
    color = modules.with_chroma(library[look.colorfulness], look.chroma, look.vibrance)
    if warm_shadows:
        color = modules.with_warm_shadows(color, warm_shadows)
    steps.append(color)
    if look.local_contrast is not None:
        steps.append(modules.local_contrast(look.local_contrast))
    return steps
