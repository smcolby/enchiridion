"""Read, seed, and validate ``develop.yaml``, the shoot's edit decisions.

``analyze`` seeds the file from automatic culling. After that it is the
reviewed record: re-running ``analyze`` only adds photos it has not seen and
drops photos that no longer exist, leaving every existing entry as edited.
"""

import re
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass, field
from pathlib import Path

import yaml

from .analysis import Measurement
from .cull import focus_floor, group_images, judge, may_show_motion, pick_best, shake_floor
from .looks import LOOKS

HEADER = """\
# raw-develop decisions for this shoot. Edit freely: analyze keeps existing
# entries and only adds new photos. Fields:
#   groups.<id>.images  repeat shots of one scene, in capture order
#   groups.<id>.pick    provisional best (3 stars in darktable)
#   groups.<id>.look    landscape or people
#   groups.<id>.sync    one exposure and white balance for the whole group
#   groups.<id>.ev      stops added to every image in the group
#   groups.<id>.warm_shadows  shadow warming (0.06 typical) for blue shade in pushed frames
#   groups.<id>.haze    haze removal strength (0.2 typical) for veiled distance or flat overcast
#   groups.<id>.sky     stops (-2.0 typical) on the brightest tones, for bright sky behind people
#   groups.<id>.note    free text from the review
#   images.<name>.delete    delete candidate (rejected in darktable, still exported)
#   images.<name>.reasons   why it is a delete candidate
#   images.<name>.flags     short tags in the JPEG name: blurry, blown, blink, motion, ...
#   images.<name>.warnings  worth a visual check
#   images.<name>.ev        stops added to this image
#   dust_min_f  heal mapped sensor dust on frames at this f-number or smaller apertures
"""


FLAG = re.compile(r"^[a-z][a-z0-9-]*$")


class PlanError(Exception):
    """``develop.yaml`` is inconsistent."""


@dataclass
class GroupPlan:
    """Decisions shared by one group of repeat shots."""

    images: list[str]
    pick: str
    look: str
    sync: bool = True
    ev: float = 0.0
    warm_shadows: float = 0.0
    haze: float = 0.0
    sky: float = 0.0
    note: str = ""


@dataclass
class ImagePlan:
    """Decisions for one image."""

    delete: bool = False
    reasons: list[str] = field(default_factory=list)
    flags: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    ev: float = 0.0


@dataclass
class Plan:
    """All decisions for a shoot.

    Attributes
    ----------
    look : str
        Look given to newly seeded groups.
    dust_min_f : float or None
        Heal mapped dust on frames shot at this f-number or higher; None turns it off.
    groups : dict of str to GroupPlan
        Groups by id.
    images : dict of str to ImagePlan
        Per-image decisions by file stem.
    """

    look: str = "landscape"
    dust_min_f: float | None = None
    groups: dict[str, GroupPlan] = field(default_factory=dict)
    images: dict[str, ImagePlan] = field(default_factory=dict)

    def group_of(self, stem: str) -> tuple[str, GroupPlan]:
        """Return the id and plan of the group holding ``stem``.

        Raises
        ------
        PlanError
            If no group lists the image.
        """
        for gid, group in self.groups.items():
            if stem in group.images:
                return gid, group
        raise PlanError(f"{stem} is not in any group")


def update(plan: Plan, measurements: Sequence[Measurement]) -> tuple[Plan, list[str]]:
    """Add unseen images to a plan and drop images that no longer exist.

    New images are grouped and judged among themselves; existing groups and
    image entries are never changed except to drop vanished images.

    Parameters
    ----------
    plan : Plan
        Current decisions, possibly empty.
    measurements : sequence of Measurement
        Every image now in the shoot.

    Returns
    -------
    tuple of (Plan, list of str)
        The updated plan and the stems that were added.
    """
    present = {m.stem for m in measurements}
    for gid in list(plan.groups):
        group = plan.groups[gid]
        group.images = [s for s in group.images if s in present]
        if not group.images:
            del plan.groups[gid]
        elif group.pick not in group.images:
            group.pick = group.images[0]
    plan.images = {s: p for s, p in plan.images.items() if s in present}

    fresh = [m for m in measurements if m.stem not in plan.images]
    next_id = 1 + max((int(g[1:]) for g in plan.groups if g[1:].isdigit()), default=0)
    floor = focus_floor(measurements)
    shake = shake_floor(measurements)
    for i, members in enumerate(group_images(fresh)):
        verdicts = {m.name: judge(m, members, floor, shake) for m in members}
        deleted = {name for name, v in verdicts.items() if v.delete}
        plan.groups[f"g{next_id + i:02d}"] = GroupPlan(
            images=[m.stem for m in members],
            pick=Path(pick_best(members, deleted)).stem,
            look=plan.look,
        )
        for m in members:
            v = verdicts[m.name]
            plan.images[m.stem] = ImagePlan(
                delete=v.delete, reasons=v.reasons, flags=v.flags, warnings=v.warnings
            )
    return plan, [m.stem for m in fresh]


def motion_checks(plan: Plan, measurements: Mapping[str, Measurement]) -> list[str]:
    """Return the frames of people whose shutter may not have frozen them.

    Whole-frame sharpness misses blur confined to a moving hand when the face
    is sharp, so these frames need a look at the whole subject.

    Parameters
    ----------
    plan : Plan
        Reviewed decisions; only groups with the ``people`` look count.
    measurements : mapping of str to Measurement
        Measurements by file stem.

    Returns
    -------
    list of str
        Stems in group order, leaving out delete candidates.
    """
    return [
        stem
        for group in plan.groups.values()
        if group.look == "people"
        for stem in group.images
        if stem in measurements
        and may_show_motion(measurements[stem])
        and not plan.images.get(stem, ImagePlan()).delete
    ]


def load(path: Path) -> Plan:
    """Read and validate ``develop.yaml``.

    Parameters
    ----------
    path : path-like
        Plan file; a missing file yields an empty plan.

    Returns
    -------
    Plan
        Parsed decisions.

    Raises
    ------
    PlanError
        If an image sits in two groups, a pick is outside its group, a look is
        unknown, or a flag is not a lowercase file-name tag.
    """
    if not path.exists():
        return Plan()
    doc = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    plan = Plan(
        look=doc.get("look", "landscape"),
        dust_min_f=doc.get("dust_min_f"),
        groups={gid: GroupPlan(**g) for gid, g in (doc.get("groups") or {}).items()},
        images={stem: ImagePlan(**p) for stem, p in (doc.get("images") or {}).items()},
    )
    _validate(plan)
    return plan


def dump(plan: Plan, path: Path) -> None:
    """Write ``develop.yaml`` with its explanatory header.

    Parameters
    ----------
    plan : Plan
        Decisions to write.
    path : path-like
        Plan file.
    """
    _validate(plan)
    body = yaml.safe_dump(
        asdict(plan), sort_keys=False, allow_unicode=True, width=100, default_flow_style=None
    )
    path.write_text(HEADER + body, encoding="utf-8")


def _validate(plan: Plan) -> None:
    seen: dict[str, str] = {}
    for gid, group in plan.groups.items():
        if group.look not in LOOKS:
            raise PlanError(f"group {gid}: unknown look {group.look!r}, use one of {sorted(LOOKS)}")
        if group.pick not in group.images:
            raise PlanError(f"group {gid}: pick {group.pick} is not one of its images")
        if group.sky > 0:
            raise PlanError(
                f"group {gid}: sky darkens, so it must be 0 or negative, got {group.sky}"
            )
        for stem in group.images:
            if stem in seen:
                raise PlanError(f"{stem} is in both {seen[stem]} and {gid}")
            seen[stem] = gid
    if plan.look not in LOOKS:
        raise PlanError(f"unknown default look {plan.look!r}, use one of {sorted(LOOKS)}")
    for stem, image in plan.images.items():
        bad = [f for f in image.flags if not FLAG.match(f)]
        if bad:
            raise PlanError(f"{stem}: flags must be lowercase words or hyphens, got {bad}")
    missing = set(plan.images) - set(seen)
    if missing:
        raise PlanError(f"images missing from every group: {', '.join(sorted(missing))}")
