"""Tests for elevation and the trip window's weather history."""

import datetime as dt
import json
from pathlib import Path
from typing import Any

from lodging_finder import climate, elevation, merge, nearby, project, records
from lodging_finder.spec import parse_spec
from lodging_support import FakeTransport, listing_dict, make_fetcher, spec_dict

NOW = dt.datetime(2027, 1, 12, 10, 0, tzinfo=dt.UTC)
ARRIVAL, DEPARTURE = dt.date(2027, 3, 27), dt.date(2027, 3, 30)


def _spec(**factors: Any) -> Any:
    raw = spec_dict()
    raw["trip"] = {"name": "T", "arrival": "2027-03-27", "departure": "2027-03-30"}
    if factors:
        raw["factors"] = factors
    return parse_spec(raw)


def _daily(rain: float = 2.0, sun_hours: float = 8.0, temp: float = 10.0) -> Any:
    def answer(request: Any) -> dict[str, Any]:
        query = dict(part.split("=", 1) for part in request.url.split("?", 1)[1].split("&"))
        start = dt.date.fromisoformat(query["start_date"])
        end = dt.date.fromisoformat(query["end_date"])
        days = [(start + dt.timedelta(days=n)).isoformat() for n in range((end - start).days + 1)]
        return {
            "daily": {
                "time": days,
                "precipitation_sum": [rain] * len(days),
                "temperature_2m_mean": [temp] * len(days),
                "sunshine_duration": [sun_hours * 3600] * len(days),
            }
        }

    return answer


# Helpers


def test_cells_snap_to_a_tenth_of_a_degree() -> None:
    assert climate.cell_of(10.04, 20.06) == (10.0, 20.1)
    assert climate.cell_of(10.0499, 20.0501) == (10.0, 20.1)
    assert climate.cell_of(-33.87, 151.21) == (-33.9, 151.2)


def test_windows_never_exceed_fourteen_days() -> None:
    spans = climate.windows(dt.date(2027, 3, 1), dt.date(2027, 3, 20))

    assert spans == [
        (dt.date(2027, 3, 1), dt.date(2027, 3, 14)),
        (dt.date(2027, 3, 15), dt.date(2027, 3, 20)),
    ]


def test_a_short_range_is_one_window() -> None:
    assert climate.windows(ARRIVAL, DEPARTURE) == [(ARRIVAL, DEPARTURE)]


def test_leap_day_maps_to_february_28_in_other_years() -> None:
    assert climate.in_year(dt.date(2028, 2, 29), 2019) == dt.date(2019, 2, 28)
    assert climate.in_year(dt.date(2028, 2, 29), 2020) == dt.date(2020, 2, 29)


# Summaries


def test_summary_averages_the_window_over_years(tmp_path: Path) -> None:
    transport = FakeTransport([("archive-api", _daily(rain=2.0, sun_hours=8.0, temp=10.0))])
    fetcher, _, _ = make_fetcher(tmp_path, transport)

    summary = climate.summarize(fetcher, 10.03, 20.04, ARRIVAL, DEPARTURE, 2026, years=3)

    # Four days, each with 2 mm, a wet day, 8 sunny hours and 10 degrees
    assert summary.rain_mm == 8.0
    assert summary.wet_days == 4.0
    assert summary.sunny_days == 4.0
    assert summary.mean_temp_c == 10.0
    assert (summary.years, summary.days) == (3, 4)
    assert transport.count("archive-api") == 3


def test_requests_use_the_cell_center_and_trip_dates_in_past_years(tmp_path: Path) -> None:
    transport = FakeTransport([("archive-api", _daily())])
    fetcher, _, _ = make_fetcher(tmp_path, transport)

    climate.summarize(fetcher, 10.03, 20.04, ARRIVAL, DEPARTURE, 2026, years=2)

    urls = [call.url for call in transport.calls]
    assert any("start_date=2025-03-27" in url and "end_date=2025-03-30" in url for url in urls)
    assert any("start_date=2026-03-27" in url for url in urls)
    assert all("latitude=10.0" in url and "longitude=20.0" in url for url in urls)


def test_a_dry_cloudy_day_is_neither_wet_nor_sunny(tmp_path: Path) -> None:
    fetcher, _, _ = make_fetcher(
        tmp_path, FakeTransport([("archive-api", _daily(rain=0.2, sun_hours=2.0))])
    )

    summary = climate.summarize(fetcher, 10.0, 20.0, ARRIVAL, DEPARTURE, 2026, years=1)

    assert (summary.wet_days, summary.sunny_days) == (0.0, 0.0)


def test_years_without_data_are_left_out(tmp_path: Path) -> None:
    def answer(request: Any) -> dict[str, Any]:
        if "start_date=2026" in request.url:
            return {"daily": {"time": []}}
        return _daily()(request)

    fetcher, _, _ = make_fetcher(tmp_path, FakeTransport([("archive-api", answer)]))

    summary = climate.summarize(fetcher, 10.0, 20.0, ARRIVAL, DEPARTURE, 2026, years=2)

    assert summary.years == 1


# Ratings


def _summary(rain: float, years: int = 30) -> climate.ClimateSummary:
    return climate.ClimateSummary(rain, 3.0, 2.0, 12.0, years, 4, (10.0, 20.0))


def test_rating_compares_rain_to_the_average_of_the_cards_shown() -> None:
    summaries = {
        "dry": _summary(50),
        "mid": _summary(100),
        "wet": _summary(135),
        "soaked": _summary(215),
    }

    # The average is 125, so the ratios are 0.4, 0.8, 1.08 and 1.72
    assert climate.rate_weather(summaries) == {
        "dry": "good",
        "mid": "good",
        "wet": "okay",
        "soaked": "bad",
    }


def test_rating_boundaries() -> None:
    summaries = {"a": _summary(85), "b": _summary(115), "c": _summary(150), "d": _summary(50)}
    average = (85 + 115 + 150 + 50) / 4

    ratings = climate.rate_weather(summaries)

    assert average == 100
    assert ratings == {"a": "good", "b": "okay", "c": "poor", "d": "good"}


def test_a_single_card_or_no_rain_rates_okay() -> None:
    assert climate.rate_weather({"a": _summary(80)}) == {"a": "okay"}
    assert climate.rate_weather({"a": _summary(0), "b": _summary(0)}) == {"a": "okay", "b": "okay"}
    assert climate.rate_weather({"a": _summary(0, years=0)}) == {"a": "unknown"}


# Running over a project


def _props(*specs: tuple[str, float, float]) -> list[merge.Property]:
    props = []
    for slug, lat, lng in specs:
        raw = listing_dict(
            slug=slug,
            name=slug,
            url=f"https://example.com/{slug}",
            location={"lat": lat, "lng": lng, "precision": "house", "source": "card"},
        )
        props.append(merge.merge_group([records.parse_listing(raw)]))
    return props


def test_weather_is_rated_and_stored_per_listing(tmp_path: Path) -> None:
    root = project.init_project(tmp_path / "trip").root
    rain_by_lat = {"10.0": 1.0, "11.0": 3.0}

    def answer(request: Any) -> dict[str, Any]:
        lat = request.url.split("latitude=")[1].split("&")[0]
        return _daily(rain=rain_by_lat[lat])(request)

    fetcher, _, _ = make_fetcher(tmp_path, FakeTransport([("archive-api", answer)]))
    props = _props(("dry-one", 10.01, 20.0), ("wet-one", 11.0, 20.0))

    written = climate.run_climate(root, _spec(), props, fetcher, now=NOW, last_year=2026)

    stored = {m.slug: m for m in nearby.load_measurements(root)}
    assert written == ["dry-one", "wet-one"]
    # Four days at 1 mm and 3 mm give 4 and 12, so the ratios against 8 are 0.5 and 1.5
    assert stored["dry-one"].value == 4.0
    assert stored["dry-one"].detail["class"] == "good"
    assert stored["wet-one"].detail["class"] == "poor"
    assert stored["wet-one"].unit == "mm"
    assert stored["wet-one"].detail["years"] == 30


def test_listings_in_one_cell_share_requests(tmp_path: Path) -> None:
    root = project.init_project(tmp_path / "trip").root
    transport = FakeTransport([("archive-api", _daily())])
    fetcher, _, _ = make_fetcher(tmp_path, transport)
    props = _props(("one", 10.01, 20.01), ("two", 10.04, 20.04))

    climate.run_climate(root, _spec(), props, fetcher, now=NOW, last_year=2026)

    # Thirty years, one window each, one shared cell
    assert transport.count("archive-api") == 30


def test_a_weather_station_overrides_the_listing_location(tmp_path: Path) -> None:
    root = project.init_project(tmp_path / "trip").root
    transport = FakeTransport([("archive-api", _daily())])
    fetcher, _, _ = make_fetcher(tmp_path, transport)
    raw = listing_dict(
        location={"lat": 10.0, "lng": 20.0, "precision": "house", "source": "card"},
        weather_station={"lat": 12.0, "lng": 22.0, "precision": "area", "source": "valley station"},
    )
    prop = merge.merge_group([records.parse_listing(raw)])

    climate.run_climate(root, _spec(), [prop], fetcher, now=NOW, last_year=2026)

    assert "latitude=12.0" in transport.calls[0].url
    stored = nearby.load_measurements(root)[0]
    assert (stored.detail["lat"], stored.detail["lng"]) == (12.0, 22.0)


def test_nothing_runs_when_weather_is_off(tmp_path: Path) -> None:
    root = project.init_project(tmp_path / "trip").root
    transport = FakeTransport([])
    fetcher, _, _ = make_fetcher(tmp_path, transport)

    written = climate.run_climate(
        root, _spec(weather="off"), _props(("one", 10.0, 20.0)), fetcher, now=NOW, last_year=2026
    )

    assert written == []
    assert transport.calls == []


def test_unlocated_listings_are_skipped(tmp_path: Path) -> None:
    root = project.init_project(tmp_path / "trip").root
    transport = FakeTransport([])
    fetcher, _, _ = make_fetcher(tmp_path, transport)
    prop = merge.merge_group([records.parse_listing(listing_dict())])

    assert climate.run_climate(root, _spec(), [prop], fetcher, now=NOW, last_year=2026) == []


# Elevation


def test_elevations_are_requested_in_batches(tmp_path: Path) -> None:
    def answer(request: Any) -> dict[str, Any]:
        count = request.url.split("latitude=")[1].split("&")[0].count("%2C") + 1
        return {"elevation": [float(100 + n) for n in range(count)]}

    transport = FakeTransport([("open-meteo", answer)])
    fetcher, _, _ = make_fetcher(tmp_path, transport)
    points = [(10.0 + n * 0.001, 20.0) for n in range(120)]

    values = elevation.fetch_elevations(fetcher, points)

    assert len(values) == 120
    assert values[0] == 100.0
    assert values[50] == 100.0
    assert transport.count("open-meteo") == 3


def test_missing_elevation_values_are_none(tmp_path: Path) -> None:
    fetcher, _, _ = make_fetcher(tmp_path, FakeTransport([("open-meteo", {"elevation": [5.0]})]))

    assert elevation.fetch_elevations(fetcher, [(1.0, 2.0), (3.0, 4.0)]) == [5.0, None]


def test_run_elevation_stores_and_keeps_results(tmp_path: Path) -> None:
    root = project.init_project(tmp_path / "trip").root
    transport = FakeTransport([("open-meteo", {"elevation": [1250.0]})])
    fetcher, _, _ = make_fetcher(tmp_path, transport)
    props = _props(("alpha", 47.1, 12.7))

    first = elevation.run_elevation(root, props, fetcher, now=NOW)
    second = elevation.run_elevation(root, props, fetcher, now=NOW)
    third = elevation.run_elevation(root, props, fetcher, refresh=True, now=NOW)

    stored = json.loads((root / "measurements/alpha.json").read_text())
    assert first == ["alpha"]
    assert second == []
    assert third == ["alpha"]
    assert stored[0]["value"] == 1250.0
    assert stored[0]["unit"] == "meters"
