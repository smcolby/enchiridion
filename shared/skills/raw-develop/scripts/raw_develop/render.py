"""Turn decisions into darktable sidecars and rendered JPEGs."""

import hashlib
import json
import statistics
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

from .analysis import Measurement, probe_path
from .cull import synced_exposures
from .darktable import Darktable
from .dust import Heal, heals_from_json
from .looks import CALIBRATION, LOOKS, build_history
from .modules import illuminant_temperature, retouch
from .plan import ImagePlan, Plan
from .shoot import Shoot
from .xmp import (
    REJECTED,
    SidecarConflictError,
    Step,
    is_managed,
    read_history,
    render_sidecar,
    write_sidecar,
)

PICK_RATING = 3
DEFAULT_RATING = 1
PREVIEW_SIZE = 1600


class MissingProbeError(Exception):
    """A measurement or probe render is missing from the cache; ``analyze`` must run first."""


class OutputConflictError(Exception):
    """A JPEG exists that this tool did not render."""


class MissingDustMapError(Exception):
    """Dust healing is on but the dust map is missing; ``dust`` must run first."""


@dataclass(frozen=True)
class Outcome:
    """What happened to one image during a render.

    Attributes
    ----------
    stem : str
        Image name without extension.
    sidecar_changed : bool
        Whether the sidecar next to the RAW was rewritten.
    rendered : bool
        Whether a JPEG was rendered, as opposed to skipped as up to date.
    renamed : bool
        Whether an existing JPEG moved to a new name.
    """

    stem: str
    sidecar_changed: bool
    rendered: bool
    renamed: bool = False


def sidecars(
    shoot: Shoot, plan: Plan, measurements: dict[str, Measurement]
) -> tuple[dict[str, str], dict[str, float]]:
    """Return the sidecar text and exposure for every image in the plan.

    Parameters
    ----------
    shoot : Shoot
        Shoot paths.
    plan : Plan
        Reviewed decisions.
    measurements : dict of str to Measurement
        Measurements by file stem.

    Returns
    -------
    tuple of (dict of str to str, dict of str to float)
        Sidecar text and applied exposure in stops, both by file stem.

    Raises
    ------
    MissingProbeError
        If an image has no current measurement or no cached probe render.
    MissingDustMapError
        If ``dust_min_f`` is set but no dust map exists.
    """
    unmeasured = [s for g in plan.groups.values() for s in g.images if s not in measurements]
    if unmeasured:
        raise MissingProbeError(
            f"no current measurement for {', '.join(unmeasured[:5])}; run analyze first"
        )
    texts: dict[str, str] = {}
    applied: dict[str, float] = {}
    heals = _load_heals(shoot) if plan.dust_min_f is not None else {}
    for gid, group in plan.groups.items():
        members = [measurements[s] for s in group.images]
        histories = {m.stem: _probe_history(shoot, m) for m in members}
        if group.sync:
            evs = synced_exposures(members)
            calibration = _reference_calibration(histories)
        else:
            evs = {m.name: m.auto_ev for m in members}
            calibration = None
        for m in members:
            image = plan.images.get(m.stem, ImagePlan())
            ev = evs[m.name] + group.ev + image.ev
            applied[m.stem] = ev
            steps = build_history(
                histories[m.stem],
                LOOKS[group.look],
                ev,
                (m.mask_dark, m.mask_bright),
                calibration,
                group.warm_shadows,
                group.haze,
                group.sky,
            )
            is_pick = m.stem == group.pick
            if image.delete:
                rating = REJECTED
            else:
                rating = PICK_RATING if is_pick else DEFAULT_RATING
            tags = [f"raw-develop|group|{gid}", f"raw-develop|look|{group.look}"]
            if image.delete:
                tags.append("raw-develop|delete candidate")
            if is_pick:
                tags.append("raw-develop|pick")
            masks = []
            spots = heals.get(m.stem, [])
            if spots and plan.dust_min_f is not None and (m.f_number or 0) >= plan.dust_min_f:
                heal_step, masks = retouch(spots, steps[-1])
                steps.append(heal_step)
                tags.append(f"raw-develop|dust healed|{len(spots)}")
            texts[m.stem] = render_sidecar(
                m.name, steps, rating, tags, m.order_version, masks=masks
            )
    return texts, applied


def render_all(
    shoot: Shoot,
    texts: dict[str, str],
    dt: Darktable,
    jobs: int,
    preview: bool,
    only: Sequence[str] = (),
    force_sidecars: bool = False,
    names: dict[str, str] | None = None,
) -> list[Outcome]:
    """Write sidecars next to the RAWs and render the JPEGs that changed.

    Parameters
    ----------
    shoot : Shoot
        Shoot paths.
    texts : dict of str to str
        Sidecar text by file stem, from :func:`sidecars`.
    dt : Darktable
        Render pool.
    jobs : int
        Concurrent renders.
    preview : bool
        Render review-size JPEGs into the cache instead of full-size ones into ``jpeg/``.
    only : sequence of str, optional
        Restrict to these stems. Defaults to every image.
    force_sidecars : bool, optional
        Replace sidecars edited outside this tool, and JPEGs it did not render.
        Defaults to False.
    names : dict of str to str, optional
        Output file name by stem, from :func:`naming.output_names`. Defaults to
        ``<stem>.jpg``. A file rendered under an earlier name is renamed rather
        than rendered again when its edit is unchanged.

    Returns
    -------
    list of Outcome
        One entry per image handled.

    Raises
    ------
    SidecarConflictError
        If any target sidecar was edited outside this tool and ``force_sidecars`` is False.
    OutputConflictError
        If any target JPEG exists without having been rendered by this tool and
        ``force_sidecars`` is False.
    """
    raws = {p.stem: p for p in shoot.raws()}
    stems = [s for s in texts if not only or s in only]

    # Refuse before rendering anything if a person has edited any of these sidecars
    owned = [
        shoot.sidecar(raws[s]).name
        for s in stems
        if shoot.sidecar(raws[s]).exists() and not is_managed(shoot.sidecar(raws[s]))
    ]
    if owned and not force_sidecars:
        raise SidecarConflictError(
            f"edited outside raw-develop: {', '.join(owned)}; pass --force to replace them"
        )
    state_path = shoot.cache / ("preview-state.json" if preview else "render-state.json")
    state = _load_state(state_path)
    out_dir = shoot.preview_dir if preview else shoot.jpeg_dir
    target = {s: (names or {}).get(s, f"{s}.jpg") for s in stems}
    ours = {entry["file"] for entry in state.values()}

    # Never overwrite a JPEG this tool did not render, such as an earlier manual export
    foreign = [target[s] for s in stems if (out_dir / target[s]).exists() and target[s] not in ours]
    if foreign and not force_sidecars:
        raise OutputConflictError(
            f"{len(foreign)} JPEGs in {out_dir} were not rendered by raw-develop "
            f"({', '.join(foreign[:5])}); pass --force to replace them"
        )

    # Move files whose name changed, through temporary names so swaps cannot collide
    moving = {}
    for stem in stems:
        previous = state.get(stem)
        if previous and previous["file"] != target[stem] and (out_dir / previous["file"]).exists():
            temporary = out_dir / f".{stem}.moving.jpg"
            (out_dir / previous["file"]).rename(temporary)
            moving[stem] = temporary
    for stem, temporary in moving.items():
        temporary.replace(out_dir / target[stem])
        state[stem] = {**state[stem], "file": target[stem]}

    def one(stem: str) -> tuple[Outcome, dict[str, str]]:
        raw = raws[stem]
        sidecar = shoot.sidecar(raw)
        changed = write_sidecar(sidecar, texts[stem], force=force_sidecars)
        out = out_dir / target[stem]
        size = PREVIEW_SIZE if preview else 0
        entry = {
            "digest": hashlib.sha256(f"{texts[stem]}|{size}".encode()).hexdigest(),
            "file": target[stem],
        }

        # Skip renders whose sidecar and size match the last render of this output
        if out.exists() and state.get(stem) == entry:
            return Outcome(stem, changed, rendered=False, renamed=stem in moving), entry
        dt.render(raw, out, sidecar=sidecar, size=size)
        return Outcome(stem, changed, rendered=True, renamed=stem in moving), entry

    with ThreadPoolExecutor(jobs) as pool:
        results = list(pool.map(one, stems))
    state.update({o.stem: entry for o, entry in results})
    state_path.parent.mkdir(parents=True, exist_ok=True)
    state_path.write_text(json.dumps(state, indent=1))
    return [o for o, _ in results]


def _load_state(path: Path) -> dict[str, dict[str, str]]:
    if not path.exists():
        return {}
    raw = json.loads(path.read_text())

    # Older state files kept only a digest per stem, for files named after the stem
    return {
        stem: value if isinstance(value, dict) else {"digest": value, "file": f"{stem}.jpg"}
        for stem, value in raw.items()
    }


def _load_heals(shoot: Shoot) -> dict[str, list[Heal]]:
    path = shoot.cache / "dust.json"
    if not path.exists():
        raise MissingDustMapError("dust_min_f is set but there is no dust map; run dust first")
    return heals_from_json(json.loads(path.read_text()))


def _probe_history(shoot: Shoot, m: Measurement) -> list[Step]:
    probe = probe_path(shoot.cache, shoot.raw_dir / m.name)
    if not probe.exists():
        raise MissingProbeError(f"no probe for {m.name}; run analyze first")
    return read_history(probe)


def _reference_calibration(histories: dict[str, list[Step]]) -> Step:
    # Use the frame with the median illuminant so one outlier does not tint the group
    steps = {
        stem: next(s for s in h if s.operation == CALIBRATION) for stem, h in histories.items()
    }
    temps = {stem: illuminant_temperature(step) for stem, step in steps.items()}
    median = statistics.median_low(temps.values())
    return next(steps[stem] for stem, t in temps.items() if t == median)
