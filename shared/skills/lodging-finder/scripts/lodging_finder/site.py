"""Assemble the self-contained HTML report from the spec, records, and measurements.

The page is generated from the spec: tags, filters, sorts, groups, bands, and
the sections that apply to the trip. Per-trip wording lives in ``copy.yaml``.
"""

import datetime as dt
import json
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import yaml

from lodging_finder import photos as photos_mod
from lodging_finder import pricing, validate
from lodging_finder.facts import Facts, build_facts, load_verdicts
from lodging_finder.locking import atomic_write
from lodging_finder.merge import Property, group_listings, merge_group, stop_words_for
from lodging_finder.nearby import load_measurements
from lodging_finder.net import NetError
from lodging_finder.patch import load_listings
from lodging_finder.picknotes import pick_note
from lodging_finder.picks import cap_per_complex, top_picks
from lodging_finder.project import SPEC_NAME
from lodging_finder.records import Measurement, Verdict
from lodging_finder.score import BUILTIN_LABELS, FactorResult, Scorecard, rank, score_property
from lodging_finder.spec import Spec, load_spec

TEMPLATE = Path(__file__).resolve().parent.parent / "templates" / "report.html"
COPY_NAME = "copy.yaml"
BUILT_SPEC_NAME = "spec-built.yaml"
REPORT_PATH = ("site", "index.html")
TAG_DETAIL_LIMIT = 44
MAX_PHOTO_BUDGET = 150_000
TOTAL_PHOTO_BUDGET = 12_000_000
NUMERIC_IDS = ("restaurants", "groceries", "transit", "weather")
NUMERIC_KINDS = ("distance_to", "distance_away")
CLASS_WORD = {
    "good": "Good",
    "okay": "OK",
    "poor": "Poor",
    "bad": "Bad",
    "unknown": "Unknown",
    "neutral": "",
}
BAND_ORDER = ("green", "yellow", "orange", "red")
LOCALES = {"en": "en-US", "de": "de-DE", "nl": "nl-NL", "fr": "fr-FR", "es": "es-ES", "it": "it-IT"}

STRINGS: dict[str, dict[str, Any]] = {
    "en": {
        "bands": {
            "green": "Comfortably within budget",
            "yellow": "Within budget",
            "orange": "Close to the limit",
            "red": "At the limit",
            "over": "Over the limit",
            "unknown": "No price yet",
        },
        "top_picks": "Top picks",
        "legend": "How to read the colors",
        "all_properties": "All properties",
        "ruled_out": "Checked and ruled out",
        "methods": "How this was checked",
        "filters": "Filters",
        "area": "Area",
        "all_areas": "All areas",
        "budget": "Budget",
        "any_price": "Any price",
        "up_to_yellow": "Within budget or better",
        "only": "Good: {label}",
        "sort": "Sort",
        "count": "{shown} of {total}",
        "no_match": "No properties match these filters. Clear a filter to see more.",
        "no_picks": "No property meets every rule yet. The list below has the closest options.",
        "stay_nights": "{n}-night stay",
        "real_price": "Real price",
        "after_deductions": "{amount} deducted for included meals and passes",
        "all_in": "All in",
        "taxes_estimated": "taxes estimated",
        "per_night": "a night",
        "unconfirmed": "Price unconfirmed",
        "spare": "Spare",
        "no_rooms": "Not enough detail to plan rooms",
        "sleeping": "Who sleeps where",
        "details": "More details",
        "transit": "Public transport",
        "availability_price": "Availability and price",
        "no_evidence": "No availability evidence",
        "checked": "checked",
        "also_on": "Also listed on",
        "quoted_in": "Quoted in",
        "evidence": "Evidence",
        "more_here": "{n} more options here",
        "beds": "beds",
        "before_booking": "Before booking",
        "worth_knowing": "Worth knowing",
        "next_ask": "Next step: message the manager on {channel} about the points above.",
        "next_book": "Next step: book on {channel}.",
        "full_card": "See the full card",
        "property": "Property",
        "where": "Where",
        "why": "Why",
        "total": "Total",
        "weather_title": "Weather for {window}",
        "rain": "Rain",
        "wet_days": "Wet days",
        "sunny_days": "Sunny days",
        "listings": "Listings",
        "footer": (
            "Data gathered {date}. Availability and prices change daily; "
            "confirm with the booking site before paying."
        ),
    },
}


@dataclass(frozen=True)
class Evaluated:
    """A property with its facts, scorecard, and gaps."""

    prop: Property
    facts: Facts
    card: Scorecard
    gaps: list[validate.Gap]


def pretty(text: str) -> str:
    """Return a level label as readable text: underscores to spaces, first letter up."""
    spaced = text.replace("_", " ").strip()
    return spaced[:1].upper() + spaced[1:]


def short(text: str, limit: int = TAG_DETAIL_LIMIT) -> str:
    """Trim text to a limit with an ellipsis."""
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "\u2026"


def tag_payload(result: FactorResult | None, label: str, factor_id: str) -> dict[str, Any]:
    """Return one tag or detail entry for a factor result.

    Parameters
    ----------
    result : FactorResult or None
        The result, or None when the factor has none for this property.
    label : str
        Display label.
    factor_id : str
        Factor or criterion id.

    Returns
    -------
    dict
        ``id``, ``label``, ``cls``, ``value`` and ``detail``. Numeric measures
        show a class word with the time first in the detail line; level-based
        factors show the level.
    """
    if result is None:
        return {
            "id": factor_id,
            "label": label,
            "cls": "unknown",
            "value": "Unknown",
            "detail": "not recorded",
        }
    if result.cls == "unknown":
        value, detail = "Unknown", result.detail
    elif result.id in NUMERIC_IDS or result.kind in NUMERIC_KINDS:
        value, detail = CLASS_WORD.get(result.cls, pretty(result.cls)), result.detail
    elif result.id == "type":
        value, detail = pretty(result.detail) or "Not stated", ""
    else:
        value = pretty(result.level)
        detail = (
            "" if result.detail in (result.level, f"{label}: {result.level}") else result.detail
        )
    return {
        "id": factor_id,
        "label": label,
        "cls": result.cls,
        "value": short(value, 40),
        "detail": short(detail),
    }


def _host(url: str) -> str:
    return (urlsplit(url).hostname or "").removeprefix("www.")


def evaluate_all(root: Path, spec: Spec) -> list[Evaluated]:
    """Load a project and score every property.

    Parameters
    ----------
    root : path-like
        Trip project folder.
    spec : Spec
        The trip spec.

    Returns
    -------
    list of Evaluated
        One per merged property, in the order listings were found.
    """
    listings, _ = load_listings(root)
    verdicts = load_verdicts(root)
    measurements = load_measurements(root) if (root / "measurements").is_dir() else []
    groups = group_listings(listings, stop_words_for(spec))
    evaluated = []
    for group in groups:
        prop = merge_group(group)
        facts = build_facts(prop, spec, verdicts, measurements)
        card = score_property(spec, facts)
        evaluated.append(Evaluated(prop, facts, card, validate.gaps_for(spec, card, facts)))
    return evaluated


def _price_payload(spec: Spec, facts: Facts) -> dict[str, Any]:
    price = facts.price
    currency = spec.budget.currency
    if price is None:
        return {
            "band": "unknown",
            "total": None,
            "deducted": None,
            "deductions": 0,
            "nights": spec.trip.nights,
            "month": False,
            "estimated": False,
            "range": None,
            "per_night": None,
            "original": None,
            "notes": [],
            "currency": currency,
        }
    worst = price.worst_case
    band = pricing.classify(worst, spec.budget.bands())
    nights = price.nights or spec.trip.nights
    shown = price.deducted if price.deducted is not None else price.total
    original = None
    if price.original_currency != currency and price.original_total is not None:
        original = {"currency": price.original_currency, "total": price.original_total}
    return {
        "band": band,
        "total": price.total,
        "deducted": price.deducted if price.total is not None else None,
        "deductions": price.deductions,
        "nights": nights,
        "month": price.month_minimum,
        "estimated": price.estimated,
        "range": {"low": price.low, "high": price.high} if price.is_range else None,
        "per_night": round(shown / nights) if shown is not None and nights else None,
        "original": original,
        "notes": list(price.notes),
        "currency": currency,
    }


def _rooms_payload(spec: Spec, ev: Evaluated) -> dict[str, Any]:
    colors = {group.id: (index % 6) + 1 for index, group in enumerate(spec.party.groups)}
    labels = {group.id: group.label for group in spec.party.groups}
    rows = []
    used = set()
    for placement in ev.facts.bed_plan.placements:
        used.add((placement.building, placement.room))
        group = {
            "label": labels.get(placement.group, placement.group),
            "color": colors.get(placement.group, 1),
        }
        rows.append(
            {
                "group": group,
                "room": placement.room,
                "beds": list(placement.beds),
                "note": placement.compromise.split(": ", 1)[-1] if placement.compromise else "",
            }
        )
    for bedroom in (*ev.prop.base.bedrooms, *ev.prop.base.extra_sleeping):
        if (bedroom.building, bedroom.room) not in used:
            rows.append(
                {"group": None, "room": bedroom.room, "beds": list(bedroom.beds), "note": ""}
            )
    return {"summary": ev.facts.bed_plan.summary, "rows": rows}


def _fields(spec: Spec, ev: Evaluated, measures: Mapping[str, Measurement]) -> list[dict[str, str]]:
    base = ev.prop.base
    fields = []
    if "elevation" in spec.display.show:
        measurement = measures.get("elevation")
        value = (
            f"{measurement.value:,.0f} m"
            if measurement and measurement.value is not None
            else "not measured"
        )
        fields.append({"label": "Elevation", "value": value})
    if spec.shows_floor_and_lift:
        floor = next((x.floor for x in ev.prop.channels if x.floor), None)
        lift = next((x.lift for x in ev.prop.channels if x.lift), None)
        fields.append({"label": "Floor", "value": floor.level if floor else "not stated"})
        fields.append({"label": "Lift", "value": pretty(lift.level) if lift else "not stated"})
    if "registration_number" in spec.display.show:
        number = next(
            (x.registration_number for x in ev.prop.channels if x.registration_number), ""
        )
        fields.append({"label": "Registration number", "value": number or "not stated"})
    del base
    return fields


def _transit_payload(measures: Mapping[str, Measurement]) -> dict[str, Any] | None:
    measurement = measures.get("transit")
    if measurement is None:
        return None
    stops = measurement.detail.get("stops") or {}
    return {
        "summary": measurement.detail.get("summary", ""),
        "stops": [
            {
                "kind": pretty(kind),
                "name": info.get("name", ""),
                "minutes": info.get("minutes"),
                "lines": info.get("lines", []),
            }
            for kind, info in stops.items()
        ],
    }


def _channels(spec: Spec, ev: Evaluated, primary_url: str) -> list[dict[str, Any]]:
    seen = {_host(primary_url)}
    result = []
    for price in pricing.channel_prices(ev.prop.channels, spec):
        host = _host(price.url)
        if not host or host in seen or price.is_range:
            continue
        seen.add(host)
        result.append({"channel": price.channel, "url": price.url, "total": price.deducted})
    return result


def _card_payload(
    spec: Spec,
    ev: Evaluated,
    measures: Mapping[str, Measurement],
    verdicts: Sequence[Verdict],
) -> dict[str, Any]:
    tag_ids = list(spec.tags)
    results = {result.id: result for result in ev.card.results}
    by_id = {criterion.id: criterion.label for criterion in spec.criteria}

    def label(factor_id: str) -> str:
        return BUILTIN_LABELS.get(factor_id) or by_id.get(factor_id, factor_id)

    tags = [tag_payload(results.get(tag_id), label(tag_id), tag_id) for tag_id in tag_ids]
    details = [
        tag_payload(result, label(result.id), result.id)
        for result in ev.card.results
        if result.id not in tag_ids and result.id != "price"
    ]
    base = ev.prop.base
    best = ev.facts.price
    url = best.url if best is not None and not best.is_range and best.url else base.url
    note_items = pick_note(spec, ev.card, ev.facts, verdicts)
    availability = base.availability
    evidence = []
    for verdict in verdicts:
        slugs = {listing.slug for listing in ev.prop.channels}
        if verdict.slug in slugs or (
            verdict.complex and verdict.complex.lower() == base.complex.lower()
        ):
            evidence.extend(
                f"{by_id.get(verdict.criterion, verdict.criterion)}: {item.quote} ({item.source})"
                for item in verdict.evidence
                if item.independent
            )
    weather = measures.get("weather")
    return {
        "slug": ev.prop.slug,
        "name": ev.prop.name,
        "url": url,
        "area": base.area,
        "region": base.region,
        "complex": base.complex,
        "type": pretty(base.room_type or base.property_type),
        "photos": list(base.photos[: max(spec.display.photo_strip, 0)]),
        "price": _price_payload(spec, ev.facts),
        "tags": tags,
        "details": details,
        "beds": _rooms_payload(spec, ev),
        "fields": _fields(spec, ev, measures),
        "transit": _transit_payload(measures) if spec.factors["transit"].enabled else None,
        "availability": {
            "evidence": availability.evidence if availability else "",
            "checked": availability.checked_at.date().isoformat() if availability else "",
        },
        "channels": _channels(spec, ev, url),
        "notes": [item.text for item in note_items if item.kind == "caveat"],
        "questions": validate.before_booking(ev.gaps),
        "evidence": evidence[:8],
        "more": [],
        "score": ev.card.match_score,
        "rain": weather.value if weather is not None else None,
        "rejected": ev.card.rejected,
    }


def _count(number: int, singular: str, plural: str | None = None) -> str:
    """Return a count with the right noun form, such as ``1 infant`` or ``2 infants``."""
    return f"{number} {singular if number == 1 else plural or singular + 's'}"


def _weekday_date(date: dt.date) -> str:
    return f"{date.strftime('%a')} {date.strftime('%b')} {date.day}"


def _legend(spec: Spec) -> list[str]:
    bands = spec.budget.bands()
    cur = spec.budget.currency

    def money(value: float) -> str:
        return f"{value:,.0f} {cur}"

    return [
        "<b>Green</b>: as good as this measure gets. <b>Yellow</b>: acceptable. "
        "<b>Orange</b>: weak. <b>Red</b>: the level you would regret. <b>Grey</b>: not yet known.",
        f"Price bands after deductions: green up to {money(bands.green)}, yellow to "
        f"{money(bands.yellow)}, orange to {money(bands.orange)}, red to {money(bands.red)}.",
        "<b>Pink</b> boxes are notes worth knowing. <b>Cyan</b> boxes are questions to ask "
        "the manager before booking.",
    ]


def _methods(spec: Spec) -> list[str]:
    lines = [
        f"Dates: {spec.trip.arrival} to {spec.trip.departure} ({spec.trip.nights} nights). "
        "Availability counts only when seen for these exact nights.",
        f"Budget: {spec.budget.total_limit:,.0f} {spec.budget.currency} for the stay, counting "
        "cleaning, fees and taxes, after deducting included meals and passes.",
        "Times come from OpenStreetMap ways at the stated walking and cycling paces, and from "
        "OSRM for driving. Map coverage varies, so ride times and trail counts are approximate.",
        "Place checks that depend on an exact position show unknown when a listing's pin is "
        "approximate, rather than a guess.",
    ]
    if spec.factors["transit"].enabled:
        lines.append(
            "Transit grades use mapped stops and the lines that serve them. OpenStreetMap does "
            "not record how often a line runs, so timetables are checked for the top picks."
        )
    if spec.include_sources:
        lines.append("Sources used: " + ", ".join(spec.include_sources) + ".")
    if spec.avoid_sources:
        lines.append("Sources left out: " + ", ".join(spec.avoid_sources) + ".")
    return lines


def _weather_payload(
    spec: Spec,
    evaluated: Sequence[Evaluated],
    all_measures: Mapping[str, Mapping[str, Measurement]],
) -> dict[str, Any] | None:
    if not spec.factors["weather"].enabled:
        return None
    cells: dict[tuple[float, float], dict[str, Any]] = {}
    for ev in evaluated:
        weather = all_measures.get(ev.prop.slug, {}).get("weather")
        if weather is None or weather.value is None:
            continue
        cell = tuple(weather.detail.get("cell", ()))
        if len(cell) != 2:
            continue
        row = cells.setdefault(
            (cell[0], cell[1]),
            {
                "names": [],
                "rain_mm": weather.detail.get("rain_mm"),
                "wet_days": weather.detail.get("wet_days"),
                "sunny_days": weather.detail.get("sunny_days"),
                "listings": 0,
            },
        )
        row["listings"] += 1
        place = ev.prop.base.area or ev.prop.base.region
        if place and place not in row["names"]:
            row["names"].append(place)
    if not cells:
        return None
    rows = [
        {
            "label": ", ".join(row["names"]) or f"{cell[0]:.1f}, {cell[1]:.1f}",
            "rain_mm": row["rain_mm"],
            "wet_days": row["wet_days"],
            "sunny_days": row["sunny_days"],
            "listings": row["listings"],
        }
        for cell, row in cells.items()
    ]
    rows.sort(key=lambda row: row["rain_mm"] or 0)
    window = f"{_weekday_date(spec.trip.arrival)} to {_weekday_date(spec.trip.departure)}"
    return {
        "window": window,
        "note": "Average of the trip dates over the last 30 years at each weather-grid cell, "
        "from the Open-Meteo historical archive. Cells are about 10 km across, so steep terrain "
        "can differ.",
        "rows": rows,
    }


def build_payload(
    root: Path,
    spec: Spec,
    evaluated: Sequence[Evaluated],
    verdicts: Sequence[Verdict],
    copy: Mapping[str, Any],
    now: dt.datetime,
    measurements: Sequence[Measurement],
) -> dict[str, Any]:
    """Build the report data from evaluated properties.

    Parameters
    ----------
    root : path-like
        Trip project folder, used to key stored filters.
    spec : Spec
        The trip spec.
    evaluated : sequence of Evaluated
        Every property with its scorecard.
    verdicts : sequence of Verdict
        Verdicts, quoted as evidence on cards.
    copy : mapping
        Per-trip wording from ``copy.yaml``.
    now : datetime
        Generation time.
    measurements : sequence of Measurement
        Measurements, used for elevation, transit stops, and weather.

    Returns
    -------
    dict
        The JSON payload the template renders.
    """
    by_slug: dict[str, dict[str, Measurement]] = {}
    for measurement in sorted(measurements, key=lambda m: m.computed_at):
        by_slug.setdefault(measurement.slug, {})[measurement.measure] = measurement

    def measures_for(ev: Evaluated) -> dict[str, Measurement]:
        merged: dict[str, Measurement] = {}
        for listing in ev.prop.channels:
            merged.update(by_slug.get(listing.slug, {}))
        return merged

    ordered = sorted(
        evaluated, key=lambda ev: (ev.card.rejected, -ev.card.match_score, ev.prop.slug)
    )
    kept = [ev for ev in ordered if not ev.card.rejected]
    entries = [(ev.card, ev.facts) for ev in kept]
    capped = cap_per_complex(entries)
    shown = set(capped.kept)
    cards_by_slug = {
        ev.prop.slug: _card_payload(spec, ev, measures_for(ev), verdicts) for ev in kept
    }
    first_of_complex: dict[str, str] = {}
    for ev in kept:
        key = ev.prop.complex.lower()
        if key and ev.prop.slug in shown:
            first_of_complex.setdefault(key, ev.prop.slug)
    for name, slugs in capped.overflow.items():
        host = cards_by_slug.get(first_of_complex.get(name.lower(), ""))
        if host is None:
            continue
        for slug in slugs:
            extra = cards_by_slug[slug]
            host["more"].append(
                {
                    "name": extra["name"],
                    "url": extra["url"],
                    "total": extra["price"]["deducted"] or extra["price"]["total"],
                    "fit": next(
                        (ev.facts.bed_plan.level for ev in kept if ev.prop.slug == slug), ""
                    ),
                }
            )
    cards = [cards_by_slug[slug] for slug in capped.kept]

    picks = []
    pick_entries = top_picks(spec, entries)
    by_eval = {ev.prop.slug: ev for ev in kept}
    for pick in pick_entries:
        ev = by_eval[pick.slug]
        items = pick_note(spec, ev.card, ev.facts, verdicts)
        best = ev.facts.price
        channel = _host(best.url) if best is not None and best.url else _host(ev.prop.base.url)
        picks.append(
            {
                "slug": pick.slug,
                "notes": [i.text for i in items if i.kind in ("layout", "evidence", "caveat")],
                "channel": channel,
            }
        )

    ruled_out = []
    for ev in ordered:
        if not ev.card.rejected:
            continue
        reasons = "; ".join(r.reject_reason or r.detail for r in ev.card.rejections)
        price = ev.facts.price
        ruled_out.append(
            {
                "name": ev.prop.name,
                "url": ev.prop.base.url,
                "where": ", ".join(x for x in (ev.prop.base.area, ev.prop.base.region) if x),
                "reason": reasons,
                "total": price.worst_case if price is not None else None,
            }
        )

    group_text = []
    for index, group in enumerate(spec.party.groups):
        people = [_count(group.adults, "adult")]
        if group.children:
            people.append(_count(len(group.children), "child", "children"))
        if group.infants:
            people.append(_count(group.infants, "infant"))
        text = ", ".join(people) + (", cot needed" if group.cot else "")
        group_text.append({"label": group.label, "text": text, "color": (index % 6) + 1})

    language = spec.language
    strings = {**STRINGS["en"], **STRINGS.get(language, {}), **(copy.get("strings") or {})}
    attribution = [
        '\u00a9 <a href="https://www.openstreetmap.org/copyright">OpenStreetMap contributors</a>'
    ]
    uses_open_meteo = any(m.measure in ("weather", "elevation") for m in measurements)
    if uses_open_meteo:
        attribution.append(
            'Weather and elevation data by <a href="https://open-meteo.com/">Open-Meteo.com</a> '
            '(<a href="https://creativecommons.org/licenses/by/4.0/">CC BY 4.0</a>)'
        )
    if any(m.measure == "elevation" for m in measurements):
        attribution.append("Elevation: Copernicus DEM, \u00a9 Copernicus Service information")

    sorts = [
        {"id": "rank", "label": "Best match first"},
        {"id": "price", "label": "Lowest price first"},
    ]
    weather = _weather_payload(spec, kept, by_slug)
    if weather is not None:
        sorts.append({"id": "weather", "label": "Driest first"})

    trip_lines = [
        f"<strong>{_weekday_date(spec.trip.arrival)}</strong> to "
        f"<strong>{_weekday_date(spec.trip.departure)}, {spec.trip.departure.year}</strong> "
        f"({spec.trip.nights} nights)",
        f"<strong>{_count(spec.party.adults, 'adult')}</strong>"
        + (f", {_count(spec.party.children, 'child', 'children')}" if spec.party.children else "")
        + (f", {_count(spec.party.infants, 'infant')}" if spec.party.infants else ""),
        f"Up to <strong>{spec.budget.total_limit:,.0f} {spec.budget.currency}</strong> "
        "for the stay",
    ]
    return {
        "meta": {
            "title": spec.trip.name,
            "eyebrow": copy.get("eyebrow", "Lodging shortlist"),
            "currency": spec.budget.currency,
            "locale": LOCALES.get(language, "en-US"),
            "generated": now.date().isoformat(),
            "key": re.sub(r"[^a-z0-9]+", "-", spec.trip.name.lower()).strip("-") or "trip",
        },
        "strings": strings,
        "trip": trip_lines,
        "groups": group_text,
        "copy": {k: v for k, v in copy.items() if k != "strings"},
        "filters": [
            {"id": tag_id, "label": _filter_label(spec, tag_id)}
            for tag_id in spec.tags
            if tag_id not in ("price",)
        ],
        "sorts": sorts,
        "cards": cards,
        "picks": picks,
        "ruled_out": ruled_out,
        "weather": weather,
        "legend": _legend(spec),
        "methods": _methods(spec),
        "attribution": attribution,
    }


def _filter_label(spec: Spec, tag_id: str) -> str:
    if tag_id in BUILTIN_LABELS:
        return BUILTIN_LABELS[tag_id]
    for criterion in spec.criteria:
        if criterion.id == tag_id:
            return criterion.label
    return tag_id


def attach_photos(
    payload: dict[str, Any],
    count: int,
    fetch: Callable[[str], bytes] | None,
    total_budget: int = TOTAL_PHOTO_BUDGET,
) -> int:
    """Embed resized photos in each card, keeping the report within a size budget.

    Parameters
    ----------
    payload : dict
        The report payload; each card's ``photos`` holds source URLs.
    count : int
        Photos per card; 0 removes photos.
    fetch : callable, optional
        Returns a file's bytes for a URL. With None, photos are left out, because
        the report stays self-contained and never links to remote images.
    total_budget : int, optional
        Largest total size of embedded photos in bytes.

    Returns
    -------
    int
        Number of photos embedded.
    """
    cards = payload["cards"]
    if count <= 0 or fetch is None:
        for card in cards:
            card["photos"] = []
        return 0
    per_card = min(MAX_PHOTO_BUDGET, total_budget // max(len(cards), 1))
    embedded = 0
    skipped: list[str] = payload.setdefault("photo_errors", [])
    for card in cards:
        sources = []
        for url in card["photos"][:count]:
            try:
                sources.append(fetch(url))
            except NetError as err:
                skipped.append(f"{url}: {err}")
        if not sources:
            card["photos"] = []
            continue
        try:
            strip = photos_mod.fit_strip(sources, count, per_card)
        except photos_mod.PillowMissing:
            return embedded
        card["photos"] = [photos_mod.data_uri(item) for item in strip]
        embedded += len(strip)
    return embedded


def render_html(payload: Mapping[str, Any]) -> str:
    """Fill the report template with a payload.

    Parameters
    ----------
    payload : mapping
        Data from `build_payload`.

    Returns
    -------
    str
        A single self-contained HTML document.
    """
    template = TEMPLATE.read_text(encoding="utf-8")
    data = json.dumps(payload, ensure_ascii=False)
    data = data.replace("</", "<\\/").replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")
    html = template.replace("/*__DATA__*/", data)
    html = html.replace("__TITLE__", _escape(str(payload["meta"]["title"])))
    return html.replace("__LANG__", _escape(str(payload["meta"].get("lang", "en"))))


def _escape(text: str) -> str:
    return (
        text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")
    )


def load_copy(root: Path) -> dict[str, Any]:
    """Load per-trip wording from ``copy.yaml``, or return defaults when absent."""
    path = root / COPY_NAME
    if not path.is_file():
        return {}
    loaded = yaml.safe_load(path.read_text(encoding="utf-8"))
    return loaded if isinstance(loaded, dict) else {}


def build_report(
    root: Path,
    *,
    fetch_photo: Callable[[str], bytes] | None = None,
    now: dt.datetime | None = None,
) -> Path:
    """Build ``site/index.html`` for a trip project.

    Parameters
    ----------
    root : path-like
        Trip project folder with ``trip.yaml``.
    fetch_photo : callable, optional
        Returns a photo's bytes for a URL. Photos are embedded only when given.
    now : datetime, optional
        Generation time; defaults to the current time.

    Returns
    -------
    Path
        The report file.
    """
    stamp = now or dt.datetime.now().astimezone()
    spec = load_spec(root / SPEC_NAME)
    evaluated = evaluate_all(root, spec)
    verdicts = load_verdicts(root)
    measurements = load_measurements(root) if (root / "measurements").is_dir() else []
    payload = build_payload(root, spec, evaluated, verdicts, load_copy(root), stamp, measurements)
    payload["meta"]["lang"] = spec.language
    attach_photos(payload, spec.display.photo_strip, fetch_photo)
    path = root.joinpath(*REPORT_PATH)
    atomic_write(path, render_html(payload))

    # Keep the spec this report was built from, so a later edit can be compared with it
    atomic_write(root / "queue" / BUILT_SPEC_NAME, (root / SPEC_NAME).read_text(encoding="utf-8"))
    return path


def rank_cards(evaluated: Sequence[Evaluated]) -> list[Scorecard]:
    """Return scorecards ordered best first with rejected ones last."""
    return rank([ev.card for ev in evaluated])
