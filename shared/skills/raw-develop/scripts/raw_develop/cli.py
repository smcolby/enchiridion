"""Command line for the raw-develop engine."""

import argparse
import importlib.util
import json
import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from . import analysis, dust, naming, plan, render, sheets
from .darktable import Darktable, DarktableError, cli_version, find_cli
from .shoot import Shoot
from .xmp import SidecarConflictError

MIN_DARKTABLE = (5, 6)
MODULES = ("numpy", "rawpy", "PIL", "scipy", "yaml")
MIN_DUST_GROUPS = 2


def main(argv: list[str] | None = None) -> int:
    """Run one command.

    Parameters
    ----------
    argv : list of str, optional
        Arguments; defaults to ``sys.argv[1:]``.

    Returns
    -------
    int
        Process exit status.
    """
    parser = argparse.ArgumentParser(prog="develop.py", description="Develop a shoot of RAWs.")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("doctor", help="check darktable and Python dependencies")

    p = sub.add_parser("analyze", help="measure, group, flag, and seed develop.yaml")
    p.add_argument("shoot", type=Path)
    p.add_argument("--jobs", type=int, default=2)

    p = sub.add_parser(
        "sheet", help="redraw cull sheets, focus crops with --focus, or motion checks with --motion"
    )
    p.add_argument("shoot", type=Path)
    p.add_argument("--focus", nargs="+", metavar="STEM_OR_GROUP")
    p.add_argument(
        "--motion",
        action="store_true",
        help="whole people frames shot slower than 1/125 s, to check hands and faces",
    )
    p.add_argument(
        "--center", nargs=2, type=float, metavar=("X", "Y"), help="crop center as 0-1 fractions"
    )

    p = sub.add_parser("dust", help="map sensor dust and plan heals for small-aperture frames")
    p.add_argument("shoot", type=Path)
    p.add_argument("--min-f", type=float, default=11.0, help="smallest f-number to heal")
    p.add_argument("--jobs", type=int, default=2)

    p = sub.add_parser("render", help="write sidecars and render JPEGs")
    p.add_argument("shoot", type=Path)
    p.add_argument("--preview", action="store_true", help="review-size renders into the cache")
    p.add_argument("--only", nargs="+", default=[], metavar="STEM_OR_GROUP")
    p.add_argument(
        "--force",
        action="store_true",
        help="replace sidecars edited in darktable and JPEGs from elsewhere",
    )
    p.add_argument("--jobs", type=int, default=2)

    args = parser.parse_args(argv)
    if args.command == "doctor":
        return _doctor()
    try:
        shoot = Shoot.at(args.shoot)
        if args.command == "analyze":
            return _analyze(shoot, args.jobs)
        if args.command == "sheet":
            return _sheet(shoot, args.focus, args.center, args.motion)
        if args.command == "dust":
            return _dust(shoot, args.min_f, args.jobs)
        return _render(shoot, args.preview, args.only, args.force, args.jobs)
    except (
        DarktableError,
        FileNotFoundError,
        plan.PlanError,
        render.MissingProbeError,
        render.MissingDustMapError,
        render.OutputConflictError,
        SidecarConflictError,
    ) as err:
        print(f"error: {err}")
        return 1


def _doctor() -> int:
    ok = True
    cli = find_cli()
    if cli is None:
        print("FAIL darktable-cli not found; install darktable or set RAW_DEVELOP_DARKTABLE_CLI")
        ok = False
    else:
        version = cli_version(cli)
        found = tuple(int(n) for n in re.findall(r"(\d+)\.(\d+)", version)[0])
        status = "ok  " if found >= MIN_DARKTABLE else "FAIL"
        ok &= found >= MIN_DARKTABLE
        print(f"{status} {version} at {cli}")
    for name in MODULES:
        found_module = importlib.util.find_spec(name) is not None
        ok &= found_module
        print(f"{'ok  ' if found_module else 'FAIL'} python module {name}")
    if not ok:
        print('install the Python modules with: python -m pip install -e ".[raw-develop]"')
    return 0 if ok else 1


def _darktable(shoot: Shoot, jobs: int) -> Darktable:
    cli = find_cli()
    if cli is None:
        raise FileNotFoundError("darktable-cli not found; run doctor")
    return Darktable(cli, shoot.cache / "darktable", jobs)


def _load_measurements(shoot: Shoot) -> dict[str, analysis.Measurement]:
    path = shoot.cache / "measurements.json"
    if not path.exists():
        return {}
    loaded = (analysis.from_json(d) for d in json.loads(path.read_text()))
    return {m.stem: m for m in loaded if m is not None}


def _analyze(shoot: Shoot, jobs: int) -> int:
    raws = shoot.raws()
    cached = _load_measurements(shoot)
    stale = [r for r in raws if r.stem not in cached or not analysis.is_current(cached[r.stem], r)]
    print(f"{len(raws)} RAW files, measuring {len(stale)}")

    # Measure new or changed files, keeping cached results for the rest
    dt = _darktable(shoot, jobs)
    with ThreadPoolExecutor(jobs) as pool:
        fresh = list(pool.map(lambda r: analysis.measure(r, dt, shoot.cache), stale))
    measurements = {r.stem: cached[r.stem] for r in raws if r.stem in cached}
    measurements.update({m.stem: m for m in fresh})
    (shoot.cache / "measurements.json").write_text(
        json.dumps([analysis.to_json(m) for m in measurements.values()])
    )

    current, added = plan.update(plan.load(shoot.plan_path), list(measurements.values()))
    plan.dump(current, shoot.plan_path)
    pages = sheets.group_sheets(
        current, measurements, sheets.embedded_preview(shoot, measurements), shoot.sheet_dir, "cull"
    )
    _summarize(current, added)
    print(f"\nplan: {shoot.plan_path}")
    for page in pages:
        print(f"cull sheet: {page}")
    return 0


def _summarize(current: plan.Plan, added: list[str]) -> None:
    deletes = {s: p for s, p in current.images.items() if p.delete}
    warned = {s: p for s, p in current.images.items() if p.warnings}
    print(
        f"{len(current.images)} photos ({len(added)} new) in {len(current.groups)} groups, "
        f"{len(deletes)} delete candidates, {len(warned)} with warnings"
    )
    for gid, group in current.groups.items():
        print(f"  {gid}  {group.look:9s}  pick {group.pick}  of {', '.join(group.images)}")
    if deletes:
        print("delete candidates:")
        for stem, p in deletes.items():
            print(f"  {stem}  {'; '.join(p.reasons)}")
    if warned:
        print("warnings:")
        for stem, p in warned.items():
            print(f"  {stem}  {'; '.join(p.warnings)}")


def _dust(shoot: Shoot, min_f: float, jobs: int) -> int:
    current = plan.load(shoot.plan_path)
    measurements = _load_measurements(shoot)
    stems = [s for s, m in measurements.items() if (m.f_number or 0) >= min_f]
    groups = [current.group_of(s)[0] for s in stems]
    if len(set(groups)) < MIN_DUST_GROUPS:
        print(f"dust mapping needs frames from at least two scenes at f/{min_f:g} or smaller")
        return 1
    print(f"mapping dust on {len(stems)} frames at f/{min_f:g} or smaller")

    # Measure every frame, map spots fixed across scenes, then plan heals per frame
    def maps(stem: str) -> dust.FrameMaps:
        return dust.frame_maps(dust.decode_sensor(shoot.raw_dir / measurements[stem].name))

    with ThreadPoolExecutor(jobs) as pool:
        frames = list(pool.map(maps, stems))
    group_index = {g: i for i, g in enumerate(sorted(set(groups)))}
    scene = [group_index[g] for g in groups]
    spots = dust.fixed_spots(frames, scene)
    spots += dust.consensus_spots(frames, scene, spots)
    heals = {}
    residuals = {}
    for stem, f in zip(stems, frames, strict=True):
        frame_spots = spots + dust.local_spots(f, spots)
        heals[stem] = dust.plan_heals(f, frame_spots)
        residuals[stem] = dust.residual(f, frame_spots, heals[stem])
    doc = dust.to_json(heals, spots, residuals)
    (shoot.cache / "dust.json").write_text(json.dumps(doc, indent=1))
    current.dust_min_f = min_f
    plan.dump(current, shoot.plan_path)

    print(f"{len(spots)} spots mapped")
    for stem in sorted(heals):
        left = f", {residuals[stem]} visible spots left" if residuals[stem] else ""
        print(f"  {stem}  {len(heals[stem])} heals{left}")
    for page in sheets.dust_sheets(shoot, measurements, heals, shoot.sheet_dir):
        print(f"dust sheet: {page}")
    return 0


def _residual(shoot: Shoot) -> dict[str, int]:
    path = shoot.cache / "dust.json"
    return dust.residual_from_json(json.loads(path.read_text())) if path.exists() else {}


def _expand(current: plan.Plan, names: list[str]) -> list[str]:
    stems = []
    for name in names:
        stems += current.groups[name].images if name in current.groups else [name]
    return stems


def _sheet(shoot: Shoot, focus: list[str] | None, center: list[float] | None, motion: bool) -> int:
    current = plan.load(shoot.plan_path)
    measurements = _load_measurements(shoot)
    if motion:
        pages = sheets.motion_sheets(
            current, measurements, sheets.embedded_preview(shoot, measurements), shoot.sheet_dir
        )
        for page in pages:
            print(f"motion sheet: {page}")
        if not pages:
            print("no people frames slower than 1/125 s")
        return 0
    if focus:
        at = (center[0], center[1]) if center else None
        where = f"-at-{at[0]:.2f}-{at[1]:.2f}" if at else ""
        out = shoot.sheet_dir / f"focus-{'-'.join(focus)[:60]}{where}.jpg"
        path = sheets.focus_sheet(shoot, measurements, _expand(current, focus), out, at)
        print(f"focus sheet: {path}")
        return 0
    pages = sheets.group_sheets(
        current, measurements, sheets.embedded_preview(shoot, measurements), shoot.sheet_dir, "cull"
    )
    for page in pages:
        print(f"cull sheet: {page}")
    return 0


def _render(shoot: Shoot, preview: bool, only: list[str], force: bool, jobs: int) -> int:
    current = plan.load(shoot.plan_path)
    measurements = _load_measurements(shoot)
    texts, evs = render.sidecars(shoot, current, measurements)
    names = None if preview else naming.output_names(current, measurements, _residual(shoot))
    outcomes = render.render_all(
        shoot,
        texts,
        _darktable(shoot, jobs),
        jobs,
        preview,
        _expand(current, only),
        force,
        names,
    )
    rendered = sum(o.rendered for o in outcomes)
    renamed = sum(o.renamed for o in outcomes)
    changed = sum(o.sidecar_changed for o in outcomes)
    print(
        f"{rendered} rendered, {renamed} renamed, {len(outcomes) - rendered} up to date, "
        f"{changed} sidecars updated"
    )
    if preview:
        pages = sheets.group_sheets(
            current, measurements, sheets.rendered_preview(shoot), shoot.sheet_dir, "review", evs
        )
        for page in pages:
            print(f"review sheet: {page}")
    else:
        print(f"jpegs: {shoot.jpeg_dir}")
    return 0
