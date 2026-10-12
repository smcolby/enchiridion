"""Tests for the report builder, its payload, and the layout checks."""

import datetime as dt
import importlib.util
import io
import json
import re
from pathlib import Path
from typing import Any

import pytest
import yaml
from lodging_finder import browse, cli, net, project, site, sitecheck
from lodging_support import listing_dict, measurement_dict, quote_dict

REPO = Path(__file__).parents[1]
DOC = (REPO / "shared/skills/lodging-finder/references/trip-spec.md").read_text()
EXAMPLES = dict(re.findall(r"<!-- example: (\w+) -->\n```yaml\n(.*?)```", DOC, re.DOTALL))
NOW = dt.datetime(2027, 1, 12, 10, 0, tzinfo=dt.UTC)
BEDS = [
    {"room": "Zimmer 1", "beds": ["king bed"], "quote": "Zimmer 1: 1 Kingsize-Bett"},
    {"room": "Zimmer 2", "beds": ["queen bed"], "quote": "Zimmer 2: 1 Queensize-Bett"},
]
COT = {"status": "yes", "quote": "Babybett vorhanden"}
CHROME_READY = importlib.util.find_spec("playwright") is not None and (
    (browse.find_chrome() or Path("/nonexistent")).exists()
)


def _write(root: Path, folder: str, name: str, value: Any) -> None:
    path = root / folder / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value))


def _listing(slug: str, total: float | None, **fields: Any) -> dict[str, Any]:
    quotes = [quote_dict(total=total)] if total is not None else []
    base = {
        "slug": slug,
        "name": slug.replace("-", " ").title(),
        "url": f"https://agency-{slug}.example.com/{slug}",
        "bedrooms": BEDS,
        "cot": COT,
        "max_occupancy": 6,
        "min_stay_nights": 6,
        "quotes": quotes,
        "area": "Kals",
    }
    base.update(fields)
    return listing_dict(**base)


@pytest.fixture
def trip(tmp_path: Path) -> Path:
    created = project.init_project(tmp_path / "trip")
    spec = yaml.safe_load(EXAMPLES["hohe_tauern"])
    spec["trip"]["country"] = "at"
    created.spec_path.write_text(yaml.safe_dump(spec))
    root = created.root
    _write(root, "records", "chalet-a.json", _listing("chalet-a", 3000, breakfast_included=True))
    _write(root, "records", "chalet-b.json", _listing("chalet-b", 9000, area="Matrei"))
    _write(
        root,
        "records",
        "chalet-c.json",
        _listing(
            "chalet-c",
            None,
            area="Heiligenblut",
            quotes=[
                quote_dict(
                    kind="price_range", total=None, rent=4000, rent_high=5200, taxes_in_total=True
                )
            ],
            availability={
                "status": "available",
                "method": "rate_table_only",
                "evidence": "Rate table lists the week",
                "checked_at": "2027-01-10T10:05:00+01:00",
            },
        ),
    )
    for number in range(5):
        _write(
            root,
            "records",
            f"hotel-room-{number}.json",
            _listing(
                f"hotel-room-{number}",
                2000 + number * 10,
                complex="Hotel Alpenblick",
                area="Kals",
                room_type=f"Room type {number}",
                property_type="hotel",
            ),
        )
    _write(
        root,
        "measurements",
        "chalet-a.json",
        [
            measurement_dict("chalet-a", "trails_from_door", 4, unit="count"),
            measurement_dict("chalet-a", "hikes_within_drive", 7, unit="count"),
            measurement_dict("chalet-a", "elevation", 1250.0, unit="meters"),
        ],
    )
    return root


def _payload(root: Path) -> dict[str, Any]:
    spec = site.load_spec(root / "trip.yaml")
    evaluated = site.evaluate_all(root, spec)
    from lodging_finder import nearby
    from lodging_finder.facts import load_verdicts

    measurements = nearby.load_measurements(root)
    return site.build_payload(
        root, spec, evaluated, load_verdicts(root), site.load_copy(root), NOW, measurements
    )


def _card(payload: dict[str, Any], slug: str) -> dict[str, Any]:
    return next(card for card in payload["cards"] if card["slug"] == slug)


# Payload


def test_every_card_has_the_same_tags_in_the_same_order(trip: Path) -> None:
    payload = _payload(trip)

    orders = {tuple(tag["id"] for tag in card["tags"]) for card in payload["cards"]}

    assert len(orders) == 1
    assert len(next(iter(orders))) <= 8


def test_numeric_tags_show_a_class_word_with_the_time_first(trip: Path) -> None:
    payload = _payload(trip)

    tags = {tag["id"]: tag for tag in _card(payload, "chalet-a")["tags"]}

    assert tags["trails_from_door"]["value"] == "Good"
    assert tags["trails_from_door"]["cls"] == "good"
    assert tags["trails_from_door"]["detail"].startswith("4")


def test_unmeasured_factors_read_unknown_not_blank(trip: Path) -> None:
    payload = _payload(trip)

    tags = {tag["id"]: tag for tag in _card(payload, "chalet-a")["tags"]}

    assert tags["restaurants"]["cls"] == "unknown"
    assert tags["restaurants"]["value"] == "Unknown"


def test_price_shows_the_real_total_and_the_deduction(trip: Path) -> None:
    price = _card(_payload(trip), "chalet-a")["price"]

    # Breakfast for four adults over six nights at 15 each is 360
    assert price["total"] == 3000
    assert price["deductions"] == 360
    assert price["deducted"] == 2640
    assert price["band"] == "green"
    assert price["per_night"] == 440


def test_a_range_is_flagged_and_unverified_dates_become_a_note(trip: Path) -> None:
    card = _card(_payload(trip), "chalet-c")

    assert card["price"]["range"] == {"low": 4000.0, "high": 5200.0}
    assert card["price"]["total"] is None
    assert any("Dates" in note for note in card["notes"])


def test_over_budget_places_are_ruled_out_with_the_reason(trip: Path) -> None:
    payload = _payload(trip)

    assert "chalet-b" not in {card["slug"] for card in payload["cards"]}
    row = next(r for r in payload["ruled_out"] if r["name"] == "Chalet B")
    assert "above the 5,400 limit" in row["reason"]
    assert row["total"] == 9000 - 0


def test_manager_questions_and_more_at_a_complex(trip: Path) -> None:
    payload = _payload(trip)
    hotel_cards = [c for c in payload["cards"] if c["complex"] == "Hotel Alpenblick"]

    assert len(hotel_cards) == 3
    assert len(hotel_cards[0]["more"]) == 2


def test_top_picks_take_one_per_complex_and_name_a_channel(trip: Path) -> None:
    payload = _payload(trip)

    slugs = [pick["slug"] for pick in payload["picks"]]

    assert "chalet-a" in slugs
    assert sum(1 for slug in slugs if slug.startswith("hotel-room")) == 1
    assert all(pick["channel"] for pick in payload["picks"])
    assert "chalet-c" not in slugs


def test_a_card_links_to_the_cheapest_channel_and_lists_only_other_sites(trip: Path) -> None:
    cheaper = _listing(
        "chalet-a-mirror",
        2500,
        name="Chalet A",
        url="https://other-site.example.org/chalet-a",
        source="other",
        platform_ids={"agency": "chalet-a"},
        other_urls=["https://agency-chalet-a.example.com/chalet-a"],
    )
    _write(trip, "records", "chalet-a-mirror.json", cheaper)

    card = _card(_payload(trip), "chalet-a")

    assert card["url"] == "https://other-site.example.org/chalet-a"
    assert [c["url"] for c in card["channels"]] == ["https://agency-chalet-a.example.com/chalet-a"]


def test_elevation_is_a_field_when_shown(trip: Path) -> None:
    fields = {f["label"]: f["value"] for f in _card(_payload(trip), "chalet-a")["fields"]}

    assert fields["Elevation"] == "1,250 m"


def test_weather_table_only_appears_when_weather_is_on(trip: Path) -> None:
    assert _payload(trip)["weather"] is None

    spec = yaml.safe_load((trip / "trip.yaml").read_text())
    spec["factors"] = {}
    (trip / "trip.yaml").write_text(yaml.safe_dump(spec))
    _write(
        trip,
        "measurements",
        "chalet-a.json",
        [
            measurement_dict(
                "chalet-a",
                "weather",
                420.0,
                unit="mm",
                detail={
                    "class": "okay",
                    "summary": "420 mm",
                    "rain_mm": 420.0,
                    "wet_days": 9.0,
                    "sunny_days": 12.0,
                    "cell": [47.0, 12.7],
                },
            )
        ],
    )

    weather = _payload(trip)["weather"]

    assert weather is not None
    assert weather["rows"][0]["rain_mm"] == 420.0
    assert weather["rows"][0]["label"] == "Kals"
    assert any(sort["id"] == "weather" for sort in _payload(trip)["sorts"])


def test_dollar_quote_shows_the_original_currency(tmp_path: Path) -> None:
    created = project.init_project(tmp_path / "trip")
    spec = yaml.safe_load(EXAMPLES["hohe_tauern"])
    spec["budget"]["exchange_rates"] = [{"currency": "USD", "rate": 0.9, "date": "2027-01-01"}]
    created.spec_path.write_text(yaml.safe_dump(spec))
    listing = _listing(
        "usd-house", 3000, currency="USD", quotes=[quote_dict(currency="USD", total=3000)]
    )
    _write(created.root, "records", "usd-house.json", listing)

    price = _card(_payload(created.root), "usd-house")["price"]

    assert price["total"] == pytest.approx(2700)
    assert price["original"] == {"currency": "USD", "total": 3000}


def test_filters_follow_the_tags(trip: Path) -> None:
    payload = _payload(trip)

    ids = [item["id"] for item in payload["filters"]]

    assert ids == [tag["id"] for tag in payload["cards"][0]["tags"]]
    assert payload["sorts"][0]["id"] == "rank"


def test_copy_file_overrides_wording(trip: Path) -> None:
    (trip / "copy.yaml").write_text(
        yaml.safe_dump({"lede": "Two couples and a baby.", "eyebrow": "August 2027"})
    )

    payload = _payload(trip)

    assert payload["copy"]["lede"] == "Two couples and a baby."
    assert payload["meta"]["eyebrow"] == "August 2027"


# Photos


def _png() -> bytes:
    from PIL import Image

    buffer = io.BytesIO()
    Image.new("RGB", (1200, 800), (30, 120, 90)).save(buffer, format="PNG")
    return buffer.getvalue()


def test_photos_are_embedded_within_the_budget() -> None:
    payload = {"cards": [{"photos": ["https://p/1", "https://p/2"]}, {"photos": ["https://p/3"]}]}

    embedded = site.attach_photos(payload, 2, lambda url: _png(), total_budget=400_000)

    assert embedded == 3
    assert payload["cards"][0]["photos"][0].startswith("data:image/jpeg;base64,")
    assert len(payload["cards"][0]["photos"]) == 2


def test_failed_photo_downloads_are_recorded_and_skipped() -> None:
    def fetch(url: str) -> bytes:
        if url.endswith("bad"):
            raise net.NetError("answered 404")
        return _png()

    payload = {"cards": [{"photos": ["https://p/bad", "https://p/good"]}]}

    site.attach_photos(payload, 2, fetch)

    assert len(payload["cards"][0]["photos"]) == 1
    assert payload["photo_errors"] == ["https://p/bad: answered 404"]


def test_without_a_fetcher_photos_are_left_out_not_linked() -> None:
    payload = {"cards": [{"photos": ["https://p/1"]}]}

    assert site.attach_photos(payload, 3, None) == 0
    assert payload["cards"][0]["photos"] == []


def test_zero_photos_removes_them() -> None:
    payload = {"cards": [{"photos": ["https://p/1"]}]}

    assert site.attach_photos(payload, 0, None) == 0
    assert payload["cards"][0]["photos"] == []


# HTML and checks


def test_the_report_is_one_self_contained_file(trip: Path) -> None:
    path = site.build_report(trip, now=NOW)
    html = path.read_text()

    assert path == trip / "site" / "index.html"
    assert html.startswith("<!doctype html>")
    assert '<meta charset="utf-8">' in html
    assert '<html lang="en">' in html
    assert "<title>Hohe Tauern, August 2027</title>" in html
    assert sitecheck.static_checks(html) == []


def test_data_cannot_close_its_script_tag(trip: Path) -> None:
    listing = _listing("evil", 3000, name="</script><b>x</b>")
    _write(trip, "records", "evil.json", listing)

    html = site.build_report(trip, now=NOW).read_text()

    assert "</script><b>" not in html
    assert sitecheck.static_checks(html) == []


def test_static_checks_report_structural_problems(trip: Path) -> None:
    html = site.build_report(trip, now=NOW).read_text()

    broken = html.replace('<meta charset="utf-8">', "")
    remote = html.replace("</head>", '<script src="https://cdn.example.com/x.js"></script></head>')
    no_data = html.replace('id="data"', 'id="nope"')

    assert "character set is not declared" in sitecheck.static_checks(broken)
    assert "report loads a remote stylesheet or script" in sitecheck.static_checks(remote)
    assert "report data is missing or not valid JSON" in sitecheck.static_checks(no_data)


def test_static_checks_flag_cards_that_disagree_on_tags(trip: Path) -> None:
    html = site.build_report(trip, now=NOW).read_text()
    data = sitecheck._data(html)
    assert data is not None
    data["cards"][0]["tags"] = list(reversed(data["cards"][0]["tags"]))
    rebuilt = re.sub(
        r'(<script type="application/json" id="data">).*?(</script>)',
        lambda m: m.group(1) + json.dumps(data).replace("</", "<\\/") + m.group(2),
        html,
        flags=re.DOTALL,
    )

    assert "cards do not share one tag order" in sitecheck.static_checks(rebuilt)


@pytest.mark.skipif(not CHROME_READY, reason="needs Playwright and an installed Chrome")
def test_layout_is_clean_at_phone_and_desktop_widths(trip: Path) -> None:
    path = site.build_report(trip, now=NOW)

    assert sitecheck.layout_checks(path) == []


@pytest.mark.skipif(not CHROME_READY, reason="needs Playwright and an installed Chrome")
def test_layout_checks_catch_sideways_scroll_script_errors_and_clipped_text(trip: Path) -> None:
    path = site.build_report(trip, now=NOW)
    html = path.read_text()
    wide = trip / "site" / "wide.html"
    wide.write_text(html.replace("<body>", '<body><div style="width:2400px;height:4px"></div>', 1))
    broken = trip / "site" / "broken.html"
    broken.write_text(html.replace("JSON.parse(", "JSON.parsee(", 1))
    data = sitecheck._data(html)
    assert data is not None
    data["cards"][0]["tags"][0]["detail"] = "word " * 40
    clipped = trip / "site" / "clipped.html"
    clipped.write_text(
        re.sub(
            r'(<script type="application/json" id="data">).*?(</script>)',
            lambda m: m.group(1) + json.dumps(data).replace("</", "<\\/") + m.group(2),
            html,
            flags=re.DOTALL,
        )
    )

    assert any("scrolls sideways" in p for p in sitecheck.layout_checks(wide, (390,)))
    assert any("script error" in p for p in sitecheck.layout_checks(broken, (390,)))
    assert any("clipped text" in p for p in sitecheck.layout_checks(clipped, (390,)))


def test_check_site_falls_back_to_static_checks(
    trip: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = site.build_report(trip, now=NOW)

    def unavailable(path: Path, widths: tuple[int, ...] = ()) -> list[str]:
        raise sitecheck.BrowserUnavailable("no chrome")

    monkeypatch.setattr(sitecheck, "layout_checks", unavailable)

    report = sitecheck.check_site(path)

    assert report.ok
    assert not report.layout_tested


def test_build_and_check_site_commands(trip: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["build", str(trip), "--no-photos"]) == 0
    assert "Built" in capsys.readouterr().out

    status = cli.main(["check-site", str(trip), "--static"])

    assert status == 0
    assert "Layout not tested" in capsys.readouterr().out


def test_check_site_needs_a_build(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    root = project.init_project(tmp_path / "trip").root

    assert cli.main(["check-site", str(root)]) == 1
    assert "run build first" in capsys.readouterr().err
