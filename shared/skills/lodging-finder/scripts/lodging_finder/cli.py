"""Command-line interface for the lodging-finder engine."""

import argparse
import datetime as dt
import json
import sys
from collections.abc import Sequence
from pathlib import Path

from lodging_finder import (
    airbnb,
    booking,
    browse,
    doctor,
    photos,
    render,
    screen,
    sitecheck,
    validate,
)
from lodging_finder.check import check_project
from lodging_finder.climate import run_climate
from lodging_finder.elevation import run_elevation
from lodging_finder.facts import load_verdicts
from lodging_finder.geocode import geocode_listing
from lodging_finder.intake import KINDS, RecordExists, add_record
from lodging_finder.locking import atomic_write
from lodging_finder.merge import Property, group_listings, merge_group, stop_words_for
from lodging_finder.nearby import run_nearby
from lodging_finder.net import ChallengeDetected, Fetcher, NetError, copy_evidence
from lodging_finder.patch import add_patch, load_listings, record_path
from lodging_finder.picknotes import pick_note, render_note
from lodging_finder.picks import top_picks
from lodging_finder.platforms import platform_for
from lodging_finder.project import SPEC_NAME, init_project
from lodging_finder.records import Location, RecordError, parse_screened, parse_search
from lodging_finder.site import BUILT_SPEC_NAME, build_report, evaluate_all
from lodging_finder.spec import Spec, SpecError, load_spec
from lodging_finder.tags import choose_tags, factor_label


def format_spec_summary(spec: Spec) -> str:
    """Summarize a spec the way the read-back needs it.

    Parameters
    ----------
    spec : Spec
        A validated spec.

    Returns
    -------
    str
        Multi-line summary of dates, party, budget bands, and tags.
    """
    trip, budget = spec.trip, spec.budget
    bands = budget.bands()
    proposal = spec.propose_tags()
    lines = [
        f"Trip: {trip.name}, {trip.arrival} to {trip.departure} ({trip.nights} nights, "
        f"arriving {trip.arrival_weekday})",
        f"Party: {spec.party.adults} adults, {spec.party.children} children, "
        f"{spec.party.infants} infants, in {len(spec.party.groups)} groups",
        f"Limit: {budget.total_limit:,.0f} {budget.currency} for the stay; green to "
        f"{bands.green:,.0f}, yellow to {bands.yellow:,.0f}, orange to {bands.orange:,.0f}",
        "Factors on: " + ", ".join(name for name, factor in spec.factors.items() if factor.enabled),
        "Tags: " + ", ".join(spec.tags),
    ]
    if spec.display.tags is None and proposal.overflow:
        lines.append("Qualifying but not proposed: " + ", ".join(proposal.overflow))
    placeholders = [rule.id for rule in budget.taxes if rule.placeholder]
    if placeholders:
        lines.append("Placeholder tax rates to replace: " + ", ".join(placeholders))
    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    """Build the argument parser with one subcommand per engine command.

    Returns
    -------
    argparse.ArgumentParser
        Parser for ``lodging.py``.
    """
    parser = argparse.ArgumentParser(prog="lodging.py", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)

    init = commands.add_parser("init", help="create an empty trip project folder")
    init.add_argument("folder", type=Path)

    commands.add_parser("doctor", help="check the Python environment")

    check = commands.add_parser("check-spec", help="validate a trip spec and summarize it")
    check.add_argument("path", type=Path, help="a trip.yaml file or a trip project folder")

    records = commands.add_parser("check-records", help="validate every record in a trip folder")
    records.add_argument("folder", type=Path)

    patch = commands.add_parser("patch", help="correct a listing record without editing JSON")
    patch.add_argument("folder", type=Path)
    patch.add_argument("slug")
    patch.add_argument(
        "--set",
        dest="changes",
        action="append",
        default=[],
        metavar="FIELD=JSON",
        help="field to replace; the value is JSON, or plain text when it is not valid JSON",
    )
    patch.add_argument("--unset", action="append", default=[], metavar="FIELD")
    patch.add_argument("--reason", required=True)
    patch.add_argument("--by", default="")

    geocode = commands.add_parser("geocode", help="locate listings that have no coordinates")
    geocode.add_argument("folder", type=Path)

    nearby = commands.add_parser("nearby", help="measure food, groceries, and spec features")
    nearby.add_argument("folder", type=Path)
    nearby.add_argument("--refresh", action="store_true", help="measure every listing again")
    nearby.add_argument("--only", nargs="*", default=[], metavar="SLUG")

    elevation = commands.add_parser("elevation", help="look up each listing's elevation")
    elevation.add_argument("folder", type=Path)
    elevation.add_argument("--refresh", action="store_true")

    climate = commands.add_parser("climate", help="read the trip window's weather history")
    climate.add_argument("folder", type=Path)

    abnb = commands.add_parser("airbnb-search", help="search Airbnb and write listing records")
    abnb.add_argument("folder", type=Path)
    abnb.add_argument(
        "--query", required=True, help="place to search, such as 'Hohe Tauern, Austria'"
    )
    abnb.add_argument(
        "--filter",
        dest="filters",
        action="append",
        default=[],
        metavar="PARAM=VALUE",
        help="extra search parameter, such as amenities%%5B%%5D=7",
    )
    abnb.add_argument(
        "--criterion",
        dest="criteria",
        action="append",
        default=[],
        help="criterion id the filters stand for; repeat as needed",
    )
    abnb.add_argument("--max-pages", type=int, default=airbnb.MAX_PAGES)

    room = commands.add_parser("airbnb-listing", help="read one Airbnb listing page")
    room.add_argument("folder", type=Path)
    room.add_argument("id", help="numeric Airbnb room id")

    bsearch = commands.add_parser(
        "booking-search", help="read saved Booking.com result pages and write listing records"
    )
    bsearch.add_argument("folder", type=Path)
    bsearch.add_argument("pages", nargs="+", type=Path, help="page.html files from `browse`")
    bsearch.add_argument(
        "--criterion",
        dest="criteria",
        action="append",
        default=[],
        help="criterion id the search filters stand for; repeat as needed",
    )

    bproperty = commands.add_parser(
        "booking-listing", help="add coordinates, photos, and crib policy from a property page"
    )
    bproperty.add_argument("folder", type=Path)
    bproperty.add_argument("slug", help="listing slug written by booking-search")
    bproperty.add_argument("page_dir", type=Path, help="folder `browse` wrote for the property")

    snap = commands.add_parser("render", help="snapshot a JavaScript page with hidden Chrome")
    snap.add_argument("url")
    snap.add_argument("--out", required=True, type=Path)
    snap.add_argument("--wait", type=float, default=3.0)
    snap.add_argument("--scroll", action="store_true")
    snap.add_argument("--headed", action="store_true")

    browser = commands.add_parser("browser", help="start or check the visible browser")
    browser.add_argument("action", choices=("start", "status"))

    page = commands.add_parser("browse", help="read a page in the visible browser")
    page.add_argument("url")
    page.add_argument("--out", required=True, type=Path)
    page.add_argument("--folder", type=Path, help="trip folder for the checklist fallback")

    pics = commands.add_parser("photos", help="find a photo URL for listings that have none")
    pics.add_argument("folder", type=Path)

    build = commands.add_parser("build", help="build site/index.html from the trip folder")
    build.add_argument("folder", type=Path)
    build.add_argument(
        "--no-photos", action="store_true", help="leave photo URLs out of the report"
    )

    add = commands.add_parser("add", help="validate a record and write it to the trip folder")
    add.add_argument("kind", choices=KINDS)
    add.add_argument("folder", type=Path)
    add.add_argument("--file", type=Path, help="JSON file; reads standard input when omitted")
    add.add_argument("--agent", default="agent", help="name for the screened file")
    add.add_argument("--replace", action="store_true", help="overwrite an existing listing record")

    tags_cmd = commands.add_parser("tags", help="show the card tags, applying swaps and an order")
    tags_cmd.add_argument("folder", type=Path)
    tags_cmd.add_argument(
        "--swap",
        action="append",
        default=[],
        metavar="OUT=IN",
        help="replace a shown tag with another qualifying factor",
    )
    tags_cmd.add_argument("--order", help="comma-separated final order of the tags")

    notes_cmd = commands.add_parser(
        "pick-notes", help="print the generated note for each top pick, ready to condense"
    )
    notes_cmd.add_argument("folder", type=Path)

    screen_cmd = commands.add_parser("screen", help="record every rejection with its criterion")
    screen_cmd.add_argument("folder", type=Path)

    queue = commands.add_parser("queue", help="write the work queue of missing facts")
    queue.add_argument("folder", type=Path)

    diff = commands.add_parser("spec-diff", help="show what a spec edit puts back in the queue")
    diff.add_argument("folder", type=Path)
    diff.add_argument("--old", type=Path, help="spec to compare with; defaults to the last build's")

    check_site = commands.add_parser("check-site", help="test the built report's layout")
    check_site.add_argument("folder", type=Path)
    check_site.add_argument("--static", action="store_true", help="skip the browser layout checks")
    return parser


def new_fetcher() -> Fetcher:
    """Return the fetcher the network commands use; tests replace this."""
    return Fetcher()


def _location_value(location: Location) -> dict[str, object]:
    return {
        "lat": location.lat,
        "lng": location.lng,
        "precision": location.precision,
        "source": location.source,
    }


def _parse_assignment(text: str) -> tuple[str, object]:
    field, separator, raw = text.partition("=")
    if not separator or not field:
        raise ValueError(f"expected FIELD=VALUE, found {text!r}")
    try:
        return field, json.loads(raw)
    except json.JSONDecodeError:
        return field, raw


def main(argv: Sequence[str] | None = None) -> int:
    """Run one engine command.

    Parameters
    ----------
    argv : sequence of str, optional
        Arguments after the program name. Defaults to ``sys.argv[1:]``.

    Returns
    -------
    int
        Process exit status.
    """
    args = build_parser().parse_args(argv)

    # Dispatch to the chosen command
    if args.command == "doctor":
        checks = doctor.run_checks()
        print(doctor.format_report(checks))
        return doctor.exit_code(checks)

    if args.command == "check-spec":
        path = args.path.expanduser()
        spec_file = path / SPEC_NAME if path.is_dir() else path
        try:
            spec = load_spec(spec_file)
        except (OSError, SpecError) as err:
            print(f"error: {err}", file=sys.stderr)
            return 1
        print(format_spec_summary(spec))
        return 0

    if args.command == "check-records":
        report = check_project(args.folder.expanduser())
        counts = ", ".join(f"{count} {name}" for name, count in report.counts.items())
        print(f"Checked {counts}")
        for note in report.notes:
            print(f"  note: {note}")
        for problem in report.problems:
            print(f"  {problem}", file=sys.stderr)
        return 0 if report.ok else 1

    if args.command == "patch":
        try:
            changes = dict(_parse_assignment(item) for item in args.changes)
            add_patch(
                args.folder.expanduser(),
                args.slug,
                changes=changes,
                unset=args.unset,
                reason=args.reason,
                by=args.by,
            )
        except (OSError, ValueError, RecordError) as err:
            print(f"error: {err}", file=sys.stderr)
            return 1
        print(f"Patched {args.slug}")
        return 0

    if args.command == "geocode":
        return _geocode(args.folder.expanduser())

    if args.command == "airbnb-search":
        return _airbnb_search(args)

    if args.command == "airbnb-listing":
        return _airbnb_listing(args.folder.expanduser(), args.id)

    if args.command == "booking-search":
        return _booking_search(args)

    if args.command == "booking-listing":
        return _booking_listing(args)

    if args.command == "render":
        return _render(args)

    if args.command == "browser":
        return _browser(args.action)

    if args.command == "browse":
        return _browse(args)

    if args.command == "photos":
        return _photos(args.folder.expanduser())

    if args.command == "add":
        return _add(args)

    if args.command == "tags":
        return _tags(args.folder.expanduser(), args.swap, args.order)

    if args.command == "pick-notes":
        return _pick_notes(args.folder.expanduser())

    if args.command == "screen":
        return _screen(args.folder.expanduser())

    if args.command == "queue":
        return _queue(args.folder.expanduser())

    if args.command == "spec-diff":
        return _spec_diff(args.folder.expanduser(), args.old)

    if args.command == "build":
        return _build(args.folder.expanduser(), args.no_photos)

    if args.command == "check-site":
        return _check_site(args.folder.expanduser(), args.static)

    if args.command == "nearby":
        return _nearby(args.folder.expanduser(), args.refresh, args.only)

    if args.command == "elevation":
        return _elevation(args.folder.expanduser(), args.refresh)

    if args.command == "climate":
        return _climate(args.folder.expanduser())

    try:
        project = init_project(args.folder.expanduser())
    except FileExistsError as err:
        print(f"error: {err}", file=sys.stderr)
        return 1
    print(f"Created {project.root}")
    return 0


def _geocode(root: Path) -> int:
    """Geocode every listing without coordinates and patch the result in."""
    try:
        spec = load_spec(root / SPEC_NAME)
    except (OSError, SpecError) as err:
        print(f"error: {err}", file=sys.stderr)
        return 1
    listings, problems = load_listings(root)
    for problem in problems:
        print(f"  {problem}", file=sys.stderr)
    fetcher = new_fetcher()
    done = missed = 0
    for listing in listings:
        if listing.location is not None:
            continue
        try:
            result = geocode_listing(listing, fetcher, spec.trip.country)
        except NetError as err:
            print(f"error: {err}", file=sys.stderr)
            return 1
        found = result.location
        if found is None:
            print(f"  {listing.slug}: {result.note}", file=sys.stderr)
            missed += 1
            continue
        add_patch(
            root,
            listing.slug,
            changes={"location": _location_value(found)},
            reason=result.note,
            by="lodging.py geocode",
        )
        done += 1
    print(f"Located {done} listings, {missed} not found")
    return 0 if not problems else 1


def _nearby(root: Path, refresh: bool, only: list[str]) -> int:
    """Measure listings and store the results."""
    try:
        spec = load_spec(root / SPEC_NAME)
    except (OSError, SpecError) as err:
        print(f"error: {err}", file=sys.stderr)
        return 1
    listings, problems = load_listings(root)
    for problem in problems:
        print(f"  {problem}", file=sys.stderr)
    properties = [merge_group(group) for group in group_listings(listings, stop_words_for(spec))]
    try:
        report = run_nearby(root, spec, properties, new_fetcher(), refresh=refresh, only=only)
    except NetError as err:
        print(f"error: {err}", file=sys.stderr)
        return 1
    print(
        f"Measured {len(report.scored)}, kept {len(report.kept)}, "
        f"no location for {len(report.unlocated)}"
    )
    for slug in report.unlocated:
        print(f"  {slug}: no coordinates; run geocode or add a location", file=sys.stderr)
    return 0


def _load_properties(root: Path) -> tuple[Spec, list[Property]]:
    spec = load_spec(root / SPEC_NAME)
    listings, problems = load_listings(root)
    for problem in problems:
        print(f"  {problem}", file=sys.stderr)
    groups = group_listings(listings, stop_words_for(spec))
    return spec, [merge_group(group) for group in groups]


def _elevation(root: Path, refresh: bool) -> int:
    """Look up elevation for located properties."""
    try:
        _, properties = _load_properties(root)
        done = run_elevation(root, properties, new_fetcher(), refresh=refresh)
    except (OSError, SpecError, NetError) as err:
        print(f"error: {err}", file=sys.stderr)
        return 1
    print(f"Looked up elevation for {len(done)} listings")
    return 0


def _climate(root: Path) -> int:
    """Read weather history for located properties and rate it."""
    try:
        spec, properties = _load_properties(root)
        done = run_climate(root, spec, properties, new_fetcher())
    except (OSError, SpecError, NetError) as err:
        print(f"error: {err}", file=sys.stderr)
        return 1
    if not spec.factors["weather"].enabled:
        print("Weather is off in the spec; nothing to do")
    else:
        print(f"Rated weather for {len(done)} listings")
    return 0


def _now_iso() -> str:
    return dt.datetime.now().astimezone().isoformat(timespec="seconds")


def _airbnb_search(args: argparse.Namespace) -> int:
    """Search Airbnb, write new listing records, and record the search."""
    root = args.folder.expanduser()
    try:
        spec = load_spec(root / SPEC_NAME)
        filters = dict(_parse_assignment(item) for item in args.filters)
        url = airbnb.search_url(args.query, spec, {k: str(v) for k, v in filters.items()})
        results = airbnb.search(new_fetcher(), url, spec, args.max_pages)
    except ChallengeDetected as err:
        print(f"challenge: {err}", file=sys.stderr)
        return 3
    except (OSError, ValueError, SpecError, NetError) as err:
        print(f"error: {err}", file=sys.stderr)
        return 1

    stamp = _now_iso()
    created = 0
    for result in results:
        record = airbnb.to_listing_record(result, spec, stamp, spec.budget.currency)
        path = record_path(root, record["slug"])
        if path.exists():
            continue
        atomic_write(path, json.dumps(record, indent=2, ensure_ascii=False) + "\n")
        created += 1
    search_record = {
        "site": "airbnb",
        "url": url,
        "filters": {k: str(v) for k, v in filters.items()},
        "criteria": list(args.criteria),
        "run_at": stamp,
        "results": len(results),
    }
    name = f"airbnb-{dt.datetime.now().strftime('%Y%m%d-%H%M%S')}.json"
    atomic_write(root / "searches" / name, json.dumps(search_record, indent=2) + "\n")
    print(f"{len(results)} results, {created} new records, search saved as {name}")
    return 0


def _airbnb_listing(root: Path, room_id: str) -> int:
    """Read one listing page, keep the page as evidence, and print its signals."""
    try:
        spec = load_spec(root / SPEC_NAME)
        fetcher = new_fetcher()
        response = fetcher.page(airbnb.room_url(room_id, spec, spec.budget.currency))
        digest = airbnb.digest_listing(response.body)
        copy_evidence(response, root / "raw" / f"airbnb-{room_id}", "page")
    except ChallengeDetected as err:
        print(f"challenge: {err}", file=sys.stderr)
        return 3
    except (OSError, SpecError, NetError) as err:
        print(f"error: {err}", file=sys.stderr)
        return 1
    atomic_write(root / "raw" / f"airbnb-{room_id}" / "sections.txt", digest.text + "\n")
    rooms = airbnb.bedrooms_from_digest(digest)
    slug = f"airbnb-{room_id}"
    if rooms and record_path(root, slug).exists():
        add_patch(
            root,
            slug,
            changes={"bedrooms": rooms},
            reason="read from listing page",
            by="lodging.py",
        )
    for criterion_id, lines in airbnb.signals(digest, spec).items():
        print(f"{criterion_id}: {len(lines)} mention(s)")
        for line in lines[:3]:
            print(f"  {line}")
    print(f"{len(rooms)} bedrooms read; page kept under raw/{slug}/")
    return 0


def _booking_search(args: argparse.Namespace) -> int:
    """Turn saved Booking.com result pages into new listing records."""
    root = args.folder.expanduser()
    try:
        spec = load_spec(root / SPEC_NAME)
        cards = {}
        for page in args.pages:
            for card in booking.parse_search_page(page.expanduser().read_text(encoding="utf-8")):
                cards.setdefault(card.slug, card)
    except (OSError, SpecError, NetError) as err:
        print(f"error: {err}", file=sys.stderr)
        return 1

    stamp = _now_iso()
    created = 0
    for card in cards.values():
        record = booking.to_listing_record(card, spec, stamp, spec.budget.currency)
        path = record_path(root, record["slug"])
        if path.exists():
            continue
        atomic_write(path, json.dumps(record, indent=2, ensure_ascii=False) + "\n")
        created += 1
    search_record = {
        "site": "booking",
        "url": ", ".join(str(page) for page in args.pages),
        "filters": {},
        "criteria": list(args.criteria),
        "run_at": stamp,
        "results": len(cards),
    }
    name = f"booking-{dt.datetime.now().strftime('%Y%m%d-%H%M%S')}.json"
    atomic_write(root / "searches" / name, json.dumps(search_record, indent=2) + "\n")
    print(f"{len(cards)} cards, {created} new records, search saved as {name}")
    return 0


def _booking_listing(args: argparse.Namespace) -> int:
    """Patch a Booking.com record with what its saved property page shows."""
    root = args.folder.expanduser()
    page_dir = args.page_dir.expanduser()
    if not record_path(root, args.slug).exists():
        print(f"error: no listing {args.slug}; run booking-search first", file=sys.stderr)
        return 1
    try:
        spec = load_spec(root / SPEC_NAME)
        facts = booking.parse_property_page(
            (page_dir / "page.html").read_text(encoding="utf-8"),
            (page_dir / "page.txt").read_text(encoding="utf-8"),
        )
    except (OSError, SpecError) as err:
        print(f"error: {err}", file=sys.stderr)
        return 1

    changes = booking.property_changes(spec, facts)
    if not changes:
        print(f"nothing readable in {page_dir}", file=sys.stderr)
        return 1
    add_patch(root, args.slug, changes=changes, reason=f"read from {page_dir}", by="lodging.py")
    print(f"{args.slug}: patched {', '.join(sorted(changes))}")
    return 0


def _render(args: argparse.Namespace) -> int:
    """Snapshot a page with hidden Chrome."""
    try:
        snapshot = render.render(
            args.url,
            args.out.expanduser(),
            wait_seconds=args.wait,
            scroll=args.scroll,
            headed=args.headed,
        )
    except render.BrowserUnavailable as err:
        print(f"unavailable: {err}", file=sys.stderr)
        return 4
    print(
        f"status={snapshot.status} title={snapshot.title!r} text_chars={snapshot.text_chars} "
        f"xhr_json={snapshot.xhr} -> {snapshot.folder}"
    )
    return 0


def _browser(action: str) -> int:
    """Start or check the long-lived visible browser."""
    if action == "status":
        running = browse.is_running()
        print("running" if running else "not running")
        return 0 if running else 1
    try:
        port = browse.start_browser()
    except render.BrowserUnavailable as err:
        print(f"unavailable: {err}", file=sys.stderr)
        return 4
    print(f"Visible browser ready on port {port}. {browse.stop_message()}")
    return 0


def _browse(args: argparse.Namespace) -> int:
    """Read a page in the visible browser; report a challenge with status 3."""
    try:
        result = browse.browse(args.url, args.out.expanduser())
    except browse.ChallengeShown as err:
        print(f"challenge: {err}", file=sys.stderr)
        return browse.CHALLENGE_EXIT
    except render.BrowserUnavailable as err:
        if args.folder is not None:
            checklist = browse.add_to_checklist(args.folder.expanduser(), args.url, str(err))
            print(f"unavailable: {err}; added to {checklist}", file=sys.stderr)
        else:
            print(f"unavailable: {err}", file=sys.stderr)
        return 4
    print(
        f"status={result.status} title={result.title!r} text_chars={result.text_chars} "
        f"-> {result.folder}"
    )
    return 0


def _photos(root: Path) -> int:
    """Find photo URLs for listings with none, then drop photos shared across listings."""
    listings, problems = load_listings(root)
    for problem in problems:
        print(f"  {problem}", file=sys.stderr)
    fetcher = new_fetcher()
    urls: dict[str, list[str]] = {}
    for listing in listings:
        found = list(listing.photos)
        platform = platform_for(listing.url)
        skip = platform is not None and (platform.browser or not platform.photos)
        if not found and not skip:
            try:
                found = photos.photo_urls(fetcher.page(listing.url).body)
            except NetError as err:
                print(f"  {listing.slug}: {err}", file=sys.stderr)
        urls[listing.slug] = found
    cleaned = photos.drop_shared(urls)
    changed = 0
    for listing in listings:
        if cleaned[listing.slug] != list(listing.photos) and cleaned[listing.slug]:
            add_patch(
                root,
                listing.slug,
                changes={"photos": cleaned[listing.slug][:6]},
                reason="photo urls found on the listing page, shared images dropped",
                by="lodging.py photos",
            )
            changed += 1
    missing = sum(1 for listing in listings if not cleaned[listing.slug])
    print(f"Photos set for {changed} listings, {missing} still without")
    return 0 if not problems else 1


def _build(root: Path, no_photos: bool) -> int:
    """Build the report, embedding photos when Pillow and the network allow it."""
    fetch = None
    if not no_photos and photos.pillow_available():
        fetch = new_fetcher().fetch_bytes
    elif not no_photos:
        print("Pillow is not installed; building without photos", file=sys.stderr)
    try:
        path = build_report(root, fetch_photo=fetch)
    except (OSError, SpecError, RecordError) as err:
        print(f"error: {err}", file=sys.stderr)
        return 1
    print(f"Built {path} ({path.stat().st_size // 1024} KB)")
    return 0


def _check_site(root: Path, static_only: bool) -> int:
    """Check the built report; the layout half needs Playwright and Chrome."""
    path = root / "site" / "index.html"
    if not path.is_file():
        print(f"error: {path} does not exist; run build first", file=sys.stderr)
        return 1
    report = sitecheck.check_site(path, layout=not static_only)
    for problem in report.problems:
        print(f"  {problem}", file=sys.stderr)
    if report.layout_tested:
        widths = ", ".join(f"{width}px" for width in report.widths)
        print(f"Layout checked at {widths}")
    else:
        print(
            "Layout not tested (Playwright or Chrome unavailable, or --static); static checks only"
        )
    return 0 if report.ok else 1


def _add(args: argparse.Namespace) -> int:
    """Validate JSON records from a file or standard input and write them."""
    root = args.folder.expanduser()
    text = args.file.expanduser().read_text(encoding="utf-8") if args.file else sys.stdin.read()
    try:
        loaded = json.loads(text)
    except json.JSONDecodeError as err:
        print(f"error: input is not valid JSON ({err})", file=sys.stderr)
        return 1
    items = loaded if isinstance(loaded, list) else [loaded]
    status = 0
    for index, item in enumerate(items):
        try:
            path = add_record(root, args.kind, item, agent=args.agent, replace=args.replace)
        except RecordExists as err:
            print(f"error: item {index}: {err}", file=sys.stderr)
            status = 1
        except RecordError as err:
            for problem in err.problems:
                print(f"error: item {index}: {problem}", file=sys.stderr)
            status = 1
        else:
            print(f"Wrote {path.relative_to(root)}")
    return status


def _screen(root: Path) -> int:
    """Write one screened entry per failed criterion for every ruled-out property."""
    try:
        spec = load_spec(root / SPEC_NAME)
    except (OSError, SpecError) as err:
        print(f"error: {err}", file=sys.stderr)
        return 1
    stamp = dt.datetime.now().astimezone()
    lines = []
    kept = 0
    by_criterion: dict[str, int] = {}
    for ev in evaluate_all(root, spec):
        entries = screen.screened_records(ev.card, ev.facts, stamp)
        if not entries:
            kept += 1
            continue
        for entry in entries:
            by_criterion[entry.criterion] = by_criterion.get(entry.criterion, 0) + 1
            lines.append(
                json.dumps(
                    {
                        "name": entry.name,
                        "url": entry.url,
                        "reason": entry.reason,
                        "criterion": entry.criterion,
                        "evidence": entry.evidence,
                        "checked_at": entry.checked_at.isoformat(timespec="seconds"),
                        "total": entry.total,
                        "slug": entry.slug,
                    },
                    ensure_ascii=False,
                )
            )
    atomic_write(root / "screened" / "engine.jsonl", "".join(line + "\n" for line in lines))
    print(f"{kept} kept, {len({json.loads(line)['slug'] for line in lines})} ruled out")
    for criterion, count in sorted(by_criterion.items()):
        print(f"  {criterion}: {count}")
    return 0


def _queue(root: Path) -> int:
    """Write the work queue of missing facts, grouped by who can close each gap."""
    try:
        spec = load_spec(root / SPEC_NAME)
    except (OSError, SpecError) as err:
        print(f"error: {err}", file=sys.stderr)
        return 1
    gaps = []
    for ev in evaluate_all(root, spec):
        if not ev.card.rejected:
            gaps.extend(ev.gaps)
    grouped = validate.work_queue(gaps)
    payload = {
        closer: [
            {
                "slug": gap.slug,
                "field": gap.field,
                "criterion": gap.criterion,
                "detail": gap.detail,
                "brief": gap.brief,
            }
            for gap in items
        ]
        for closer, items in grouped.items()
    }
    atomic_write(root / "queue" / "work-queue.json", json.dumps(payload, indent=2) + "\n")
    for closer, items in grouped.items():
        fields: dict[str, int] = {}
        for gap in items:
            fields[gap.field] = fields.get(gap.field, 0) + 1
        detail = ", ".join(f"{name} {count}" for name, count in sorted(fields.items()))
        print(f"{closer}: {len(items)}" + (f" ({detail})" if detail else ""))
    return 0


def _spec_diff(root: Path, old_path: Path | None) -> int:
    """Show which ids, listings, and searches a spec edit puts back in the queue."""
    previous = old_path.expanduser() if old_path else root / "queue" / BUILT_SPEC_NAME
    try:
        new = load_spec(root / SPEC_NAME)
        old = load_spec(previous)
    except (OSError, SpecError) as err:
        print(f"error: {err}", file=sys.stderr)
        return 1
    change = screen.diff_specs(old, new)
    if not change.changed:
        print("No change that affects the search")
        return 0
    for reason in change.reasons:
        print(f"- {reason}")
    if change.requeue:
        print("Gather again: " + ", ".join(sorted(change.requeue)))
    if change.rescore:
        print("Rescore only: " + ", ".join(sorted(change.rescore)))

    screened = []
    for path in sorted((root / "screened").glob("*.jsonl")):
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                screened.append(parse_screened(json.loads(line)))
    evaluated = evaluate_all(root, new)
    kept = [ev.prop.slug for ev in evaluated if not ev.card.rejected]
    queued = screen.affected_listings(change, kept, screened)
    print(f"Listings to queue again: {len(queued)}")
    for slug in queued:
        print(f"  {slug}")
    searches = [
        parse_search(json.loads(path.read_text(encoding="utf-8")))
        for path in sorted((root / "searches").glob("*.json"))
    ]
    for search in screen.affected_searches(change, searches):
        print(f"Rerun search: {search.site} {search.url}")
    return 0


def _tags(root: Path, swaps: list[str], order: str | None) -> int:
    """Print the card tags after the traveler's swaps and ordering, as spec YAML."""
    try:
        spec = load_spec(root / SPEC_NAME)
        replacements = {}
        for item in swaps:
            out, separator, replacement = item.partition("=")
            if not separator:
                raise ValueError(f"expected OUT=IN, found {item!r}")
            replacements[out] = replacement
        chosen = choose_tags(spec, replacements, order.split(",") if order else None)
    except (OSError, SpecError, ValueError) as err:
        print(f"error: {err}", file=sys.stderr)
        return 1
    print("display:")
    print("  tags:")
    for tag_id in chosen:
        print(f"    - {tag_id}  # {factor_label(spec, tag_id)}")
    rest = [name for name, _ in spec.tag_candidates() if name not in chosen]
    if rest:
        print("Qualifying but not shown: " + ", ".join(rest))
    return 0


def _pick_notes(root: Path) -> int:
    """Print each top pick's generated note for a condensing pass."""
    try:
        spec = load_spec(root / SPEC_NAME)
        evaluated = [ev for ev in evaluate_all(root, spec) if not ev.card.rejected]
        verdicts = load_verdicts(root)
    except (OSError, SpecError, RecordError) as err:
        print(f"error: {err}", file=sys.stderr)
        return 1
    by_slug = {ev.prop.slug: ev for ev in evaluated}
    picks = top_picks(spec, [(ev.card, ev.facts) for ev in evaluated])
    if not picks:
        print("No property meets every rule yet")
        return 0
    for number, pick in enumerate(picks, start=1):
        ev = by_slug[pick.slug]
        print(f"## {number}. {ev.prop.name} ({pick.slug})")
        print(render_note(pick_note(spec, ev.card, ev.facts, verdicts)))
        print()
    return 0
