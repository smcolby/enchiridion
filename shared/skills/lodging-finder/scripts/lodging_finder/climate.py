"""Historical weather for the trip window at each listing.

The Open-Meteo archive is read for the trip's dates in each of the last 30
years, in windows of 14 days or less, at the center of a 0.1 degree weather-grid
cell so listings in one cell share every request. A listing may carry a
``weather_station`` location that overrides its own coordinates. Each listing is
rated against the average of the cards shown, so the rating says which places are
wetter than the others, not how wet the region is.
"""

import datetime as dt
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from lodging_finder.merge import Property
from lodging_finder.nearby import PRECISION_RANK, store_measurements
from lodging_finder.net import Fetcher
from lodging_finder.records import Location, Measurement
from lodging_finder.spec import Spec

YEARS = 30
MAX_WINDOW_DAYS = 14
WET_DAY_MM = 1.0
SUNNY_DAY_HOURS = 6.0
CELL_DEGREES = 0.1
SOURCE = "Open-Meteo historical archive"
DAILY = "precipitation_sum,temperature_2m_mean,sunshine_duration"
# Rain relative to the average of the cards shown
GOOD_RATIO = 0.85
OKAY_RATIO = 1.15
POOR_RATIO = 1.5


@dataclass(frozen=True)
class ClimateSummary:
    """Averages over the sampled years for the trip window."""

    rain_mm: float
    wet_days: float
    sunny_days: float
    mean_temp_c: float | None
    years: int
    days: int
    cell: tuple[float, float]


def cell_of(lat: float, lng: float) -> tuple[float, float]:
    """Return the center of the weather-grid cell containing a point."""
    return (
        round(round(lat / CELL_DEGREES) * CELL_DEGREES, 4),
        round(round(lng / CELL_DEGREES) * CELL_DEGREES, 4),
    )


def windows(
    start: dt.date, end: dt.date, size: int = MAX_WINDOW_DAYS
) -> list[tuple[dt.date, dt.date]]:
    """Split an inclusive date range into windows of at most ``size`` days.

    Parameters
    ----------
    start, end : date
        First and last day, inclusive.
    size : int, optional
        Longest window in days. Defaults to 14.

    Returns
    -------
    list of tuple
        Consecutive inclusive ranges that cover the input.
    """
    spans = []
    cursor = start
    while cursor <= end:
        stop = min(cursor + dt.timedelta(days=size - 1), end)
        spans.append((cursor, stop))
        cursor = stop + dt.timedelta(days=1)
    return spans


def in_year(day: dt.date, year: int) -> dt.date:
    """Return the same calendar day in another year, using Feb 28 for Feb 29."""
    try:
        return day.replace(year=year)
    except ValueError:
        return day.replace(year=year, day=28)


def summarize(
    fetcher: Fetcher,
    lat: float,
    lng: float,
    arrival: dt.date,
    departure: dt.date,
    last_year: int,
    years: int = YEARS,
) -> ClimateSummary:
    """Average the trip window's weather over past years at a grid cell.

    Parameters
    ----------
    fetcher : Fetcher
        Cached fetcher.
    lat, lng : float
        Any point in the cell; the cell center is requested.
    arrival, departure : date
        The trip window, inclusive of both days.
    last_year : int
        Most recent year to sample, usually the last complete year.
    years : int, optional
        Number of years back from ``last_year``. Defaults to 30.

    Returns
    -------
    ClimateSummary
        Mean total rain, wet days, sunny days, and mean temperature per year
        over the window. Years with no data are left out of the average.
    """
    cell = cell_of(lat, lng)
    totals: list[tuple[float, float, float, list[float], int]] = []
    for year in range(last_year - years + 1, last_year + 1):
        rain = wet = sunny = 0.0
        temps: list[float] = []
        days = 0
        for first, last in windows(in_year(arrival, year), in_year(departure, year)):
            data = fetcher.service(
                "climate",
                params={
                    "latitude": cell[0],
                    "longitude": cell[1],
                    "start_date": first.isoformat(),
                    "end_date": last.isoformat(),
                    "daily": DAILY,
                    "timezone": "UTC",
                },
            ).json()
            daily = data.get("daily", {})
            for index, _ in enumerate(daily.get("time", [])):
                precipitation = _value(daily, "precipitation_sum", index)
                sunshine = _value(daily, "sunshine_duration", index)
                temperature = _value(daily, "temperature_2m_mean", index)
                if precipitation is None:
                    continue
                days += 1
                rain += precipitation
                wet += precipitation >= WET_DAY_MM
                if sunshine is not None and sunshine / 3600 >= SUNNY_DAY_HOURS:
                    sunny += 1
                if temperature is not None:
                    temps.append(temperature)
        if days:
            totals.append((rain, wet, sunny, temps, days))

    count = len(totals)
    if count == 0:
        return ClimateSummary(0.0, 0.0, 0.0, None, 0, 0, cell)
    temps = [t for entry in totals for t in entry[3]]
    return ClimateSummary(
        rain_mm=sum(entry[0] for entry in totals) / count,
        wet_days=sum(entry[1] for entry in totals) / count,
        sunny_days=sum(entry[2] for entry in totals) / count,
        mean_temp_c=sum(temps) / len(temps) if temps else None,
        years=count,
        days=round(sum(entry[4] for entry in totals) / count),
        cell=cell,
    )


def _value(daily: Mapping[str, Sequence[object]], key: str, index: int) -> float | None:
    values = daily.get(key) or []
    if index >= len(values):
        return None
    value = values[index]
    return float(value) if isinstance(value, (int, float)) else None


def rate_weather(summaries: Mapping[str, ClimateSummary]) -> dict[str, str]:
    """Rate each place's rain against the average of the places shown.

    Parameters
    ----------
    summaries : mapping
        Slug to summary for the cards shown.

    Returns
    -------
    dict
        Slug to ``good`` (at most 85 percent of the average), ``okay`` (up to
        115 percent), ``poor`` (up to 150 percent), or ``bad``. Every place
        rates ``okay`` when there is nothing to compare, such as one card or no rain.
    """
    usable = {slug: s for slug, s in summaries.items() if s.years}
    average = sum(s.rain_mm for s in usable.values()) / len(usable) if usable else 0.0
    ratings = {}
    for slug, summary in summaries.items():
        if not summary.years or len(usable) < 2 or average <= 0:
            ratings[slug] = "okay" if summary.years else "unknown"
            continue
        ratio = summary.rain_mm / average
        if ratio <= GOOD_RATIO:
            ratings[slug] = "good"
        elif ratio <= OKAY_RATIO:
            ratings[slug] = "okay"
        elif ratio <= POOR_RATIO:
            ratings[slug] = "poor"
        else:
            ratings[slug] = "bad"
    return ratings


def weather_location(prop: Property) -> tuple[str, Location] | None:
    """Return the listing slug and the point to read weather for.

    A listing's ``weather_station`` wins; otherwise the most precise listing
    location is used.
    """
    for listing in prop.channels:
        if listing.weather_station is not None:
            return listing.slug, listing.weather_station
    located = [(listing, listing.location) for listing in prop.channels if listing.location]
    if not located:
        return None
    listing, location = max(located, key=lambda pair: PRECISION_RANK[pair[1].precision])
    return listing.slug, location


def run_climate(
    root: Path,
    spec: Spec,
    properties: Sequence[Property],
    fetcher: Fetcher,
    *,
    now: dt.datetime | None = None,
    last_year: int | None = None,
    shown: Sequence[str] | None = None,
) -> list[str]:
    """Measure weather for each property and rate it against the cards shown.

    Parameters
    ----------
    root : path-like
        Trip project folder.
    spec : Spec
        The trip spec. Nothing runs when weather is off.
    properties : sequence of Property
        Merged properties.
    fetcher : Fetcher
        Cached fetcher.
    now : datetime, optional
        Timestamp to record; defaults to the current time with an offset.
    last_year : int, optional
        Most recent year to sample; defaults to last year.
    shown : sequence of str, optional
        Slugs the average is taken over. Defaults to every located property.

    Returns
    -------
    list of str
        Slugs with a weather measurement written.
    """
    if not spec.factors["weather"].enabled:
        return []
    stamp = now or dt.datetime.now().astimezone()
    year = last_year if last_year is not None else stamp.year - 1
    summaries: dict[str, ClimateSummary] = {}
    where: dict[str, tuple[str, Location]] = {}
    for prop in properties:
        found = weather_location(prop)
        if found is None:
            continue
        slug, location = found
        where[prop.slug] = (slug, location)
        summaries[prop.slug] = summarize(
            fetcher, location.lat, location.lng, spec.trip.arrival, spec.trip.departure, year
        )

    pool = {slug: summary for slug, summary in summaries.items() if shown is None or slug in shown}
    ratings = rate_weather(pool)
    written = []
    for prop_slug, summary in summaries.items():
        slug, location = where[prop_slug]
        cls = ratings.get(prop_slug) or rate_weather({**pool, prop_slug: summary})[prop_slug]
        detail = {
            "lat": location.lat,
            "lng": location.lng,
            "class": cls,
            "summary": (
                f"{summary.rain_mm:.0f} mm rain, {summary.wet_days:.1f} wet days, "
                f"{summary.sunny_days:.1f} sunny days"
            ),
            "rain_mm": round(summary.rain_mm, 1),
            "wet_days": round(summary.wet_days, 1),
            "sunny_days": round(summary.sunny_days, 1),
            "mean_temp_c": None if summary.mean_temp_c is None else round(summary.mean_temp_c, 1),
            "years": summary.years,
            "cell": list(summary.cell),
            "source": SOURCE,
        }
        measurement = Measurement(
            slug,
            "weather",
            round(summary.rain_mm, 1) if summary.years else None,
            "mm",
            SOURCE,
            location.precision,
            stamp,
            detail,
        )
        store_measurements(root, slug, [measurement])
        written.append(slug)
    return written
