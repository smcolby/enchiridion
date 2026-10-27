"""Name exported JPEGs so a file browser shows the triage.

A name reads ``{group}_{letter}_{flags}_{frame}.jpg``. Groups are numbered in
capture order, so sorting by name walks the shoot in time with each series
together. Members of a multi-frame series get letters in capture order, and the
provisional pick adds ``best``. Flags mark problems (``blurry``, ``blink``,
``dust``). The original frame number comes last so every JPEG leads back to its
RAW and sidecar.

Examples: ``08_A_best_DSC4188.jpg``, ``12_DSC4194.jpg``, ``21_C_blink_DSC4216.jpg``.
"""

import string

from .analysis import Measurement
from .plan import ImagePlan, Plan

BEST = "best"
DUST = "dust"


def letters(index: int) -> str:
    """Return the series letter for a zero-based position.

    Parameters
    ----------
    index : int
        Position in the series.

    Returns
    -------
    str
        ``A`` through ``Z``, then ``AA``, ``AB``, and so on.

    Examples
    --------
    >>> [letters(i) for i in (0, 25, 26)]
    ['A', 'Z', 'AA']
    """
    name = ""
    index += 1
    while index:
        index, rest = divmod(index - 1, 26)
        name = string.ascii_uppercase[rest] + name
    return name


def output_names(
    plan: Plan,
    measurements: dict[str, Measurement],
    residual_dust: dict[str, int] | None = None,
) -> dict[str, str]:
    """Return the JPEG file name for every image in the plan.

    Parameters
    ----------
    plan : Plan
        Groups, picks, and flags.
    measurements : dict of str to Measurement
        Measurements by file stem, for capture times and apertures.
    residual_dust : dict of str to int, optional
        Visible dust spots left unhealed per stem; a positive count adds ``dust``
        to frames covered by ``plan.dust_min_f``.

    Returns
    -------
    dict of str to str
        File name by stem.
    """
    residual_dust = residual_dust or {}
    ordered = sorted(
        plan.groups.values(),
        key=lambda g: min(_capture_key(measurements[s]) for s in g.images),
    )
    width = max(2, len(str(len(ordered))))
    names = {}
    for number, group in enumerate(ordered, start=1):
        members = sorted(group.images, key=lambda s: _capture_key(measurements[s]))
        series = len(members) > 1
        for index, stem in enumerate(members):
            parts = [f"{number:0{width}d}"]
            if series:
                parts.append(letters(index))
                if stem == group.pick:
                    parts.append(BEST)
            parts += _flags(plan, measurements[stem], residual_dust.get(stem, 0))
            parts.append(stem.lstrip("_") or stem)
            names[stem] = "_".join(parts) + ".jpg"
    return names


def _flags(plan: Plan, m: Measurement, residual: int) -> list[str]:
    flags = list(plan.images.get(m.stem, ImagePlan()).flags)
    dusty = plan.dust_min_f is not None and (m.f_number or 0) >= plan.dust_min_f
    if residual > 0 and dusty and DUST not in flags:
        flags.append(DUST)
    return flags


def _capture_key(m: Measurement) -> tuple[str, str]:
    # Frames without a capture time sort after timed ones, by name
    return (m.captured or "~", m.name)
