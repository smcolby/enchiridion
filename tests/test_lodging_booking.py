"""Tests for the Booking.com page parsers and the booking-search and booking-listing commands."""

import json
from pathlib import Path

import pytest
import yaml
from lodging_finder import booking, cli, project, records
from lodging_finder.spec import parse_spec
from lodging_support import make_spec, spec_dict

CARD = """
<div data-testid="property-card" role="listitem" aria-label="Hotel The Bird, Property">
  <a href="https://www.booking.com/hotel/nl/the-bird.html?aid=1&amp;label=x">
    <img src="https://cf.bstatic.com/xdata/images/hotel/square600/1.webp?k=a&amp;o=" alt="x">
  </a>
  <h3>Hotel The Bird</h3>
  <span>Amsterdam City Center, Amsterdam</span><span>Show on map</span>
  <span>0.4 miles from downtown</span>
  <div>Recommended for your group</div>
  <div>Triple Room</div><div>3 twin beds</div>
  <div>Free cancellation</div>
  <div>Per night</div><span>€\xa0233</span>
  <span>€\xa01,600</span><span>€\xa01,401</span>
  <div>Original price €\xa01,600. Current price €\xa01,401.</div>
</div>
"""

CRIB_CARD = CARD.replace("3 twin beds", "2 twin beds • Free crib always available")

PROPERTY_HTML = """
<div data-atlas-latlng="52.36694752820348,4.8949456214904785"></div>
<script>{"streetAddress": "Amstel 30, Amsterdam City Center, 1017 AB Amsterdam"}</script>
<img src="https://cf.bstatic.com/xdata/images/hotel/max1024x768/11.jpg?k=a">
<img src="https://cf.bstatic.com/xdata/images/hotel/max1024x768/11.jpg?k=a">
<img src="https://cf.bstatic.com/xdata/images/hotel/max1024x768/22.jpg?k=b">
"""

PROPERTY_TEXT = """Children & Beds
Crib and extra bed policies
0 - 2 years
Crib upon request EUR 15 per child, per night
Age restriction
The minimum age for check-in is 18
"""


def _cot_spec() -> dict:
    raw = spec_dict()
    raw["criteria"] = [
        {
            "id": "cot",
            "kind": "graded",
            "label": "Crib",
            "levels": [
                {"label": "provided", "class": "good", "points": 10},
                {"label": "on_request", "class": "okay", "points": 7},
                {"label": "unavailable", "class": "bad", "points": 0, "reject": True},
            ],
        }
    ]
    return raw


def test_a_card_reads_name_area_distance_and_the_discounted_price() -> None:
    (card,) = booking.parse_search_page(CARD)

    assert card.slug == "the-bird"
    assert card.name == "Hotel The Bird"
    assert card.area == "Amsterdam City Center"
    assert card.km_from_center == 0.64
    assert card.per_night == 233
    assert card.total == 1401
    assert card.room == "Triple Room"
    assert card.beds == "3 twin beds"
    assert card.free_cancellation is True


def test_a_card_keeps_the_crib_line_shown_with_the_beds() -> None:
    (card,) = booking.parse_search_page(CRIB_CARD)

    assert card.crib_line == "2 twin beds • Free crib always available"


def test_a_page_with_no_cards_raises_blocked() -> None:
    with pytest.raises(booking.BookingBlocked):
        booking.parse_search_page("<html><body>Verify you are human</body></html>")


def test_a_property_page_gives_coordinates_address_gallery_and_policy() -> None:
    facts = booking.parse_property_page(PROPERTY_HTML, PROPERTY_TEXT)

    assert (facts.lat, facts.lng) == (52.36694752820348, 4.8949456214904785)
    assert facts.address == "Amstel 30, Amsterdam City Center, 1017 AB Amsterdam"
    assert len(facts.photos) == 2
    assert facts.crib_policy == "0 - 2 years Crib upon request EUR 15 per child, per night"


@pytest.mark.parametrize(
    ("policy", "card_line", "status"),
    [
        ("Cribs and extra beds aren't available at this property.", "", "no"),
        ("0 - 2 years Crib upon request EUR 15 per child, per night", "", "on_request"),
        ("0 - 2 years Crib Free!", "", "yes"),
        ("", "2 twin beds • Free crib always available", "yes"),
    ],
    ids=["unavailable", "on-request", "free", "card-fallback"],
)
def test_a_crib_policy_is_classified(policy: str, card_line: str, status: str) -> None:
    crib = booking.read_crib(policy, card_line)

    assert crib is not None
    assert crib.status == status


def test_a_policy_that_never_mentions_cribs_is_unknown() -> None:
    assert booking.read_crib("Children of all ages are welcome.") is None


def test_a_card_becomes_a_valid_listing_with_a_dated_quote() -> None:
    (card,) = booking.parse_search_page(CARD)
    spec = make_spec()

    record = booking.to_listing_record(card, spec, "2026-10-12T10:00:00+02:00", "EUR")
    listing = records.parse_listing(record)

    assert listing.slug == "booking-the-bird"
    assert listing.quotes[0].rent == 1401.0
    assert listing.availability is not None
    assert listing.availability.method == "date_filtered_search"


def test_property_changes_map_the_crib_status_to_the_specs_cot_level() -> None:
    spec = parse_spec(_cot_spec())
    facts = booking.parse_property_page(PROPERTY_HTML, PROPERTY_TEXT)

    changes = booking.property_changes(spec, facts)

    assert changes["location"]["precision"] == "house"
    assert changes["cot"]["status"] == "on_request"
    assert changes["graded"]["cot"]["level"] == "on_request"


@pytest.fixture
def trip(tmp_path: Path) -> Path:
    created = project.init_project(tmp_path / "trip")
    created.spec_path.write_text(yaml.safe_dump(_cot_spec()))
    return created.root


def test_booking_search_writes_each_card_once(trip: Path, tmp_path: Path) -> None:
    page = tmp_path / "page.html"
    page.write_text(CARD)

    assert cli.main(["booking-search", str(trip), str(page)]) == 0
    first = (trip / "records" / "booking-the-bird.json").read_text()
    assert cli.main(["booking-search", str(trip), str(page)]) == 0

    assert json.loads(first)["source"] == "booking"
    assert (trip / "records" / "booking-the-bird.json").read_text() == first


def test_booking_listing_patches_location_and_crib_into_the_record(
    trip: Path, tmp_path: Path
) -> None:
    page = tmp_path / "page.html"
    page.write_text(CARD)
    cli.main(["booking-search", str(trip), str(page)])
    folder = tmp_path / "raw"
    folder.mkdir()
    (folder / "page.html").write_text(PROPERTY_HTML)
    (folder / "page.txt").write_text(PROPERTY_TEXT)

    status = cli.main(["booking-listing", str(trip), "booking-the-bird", str(folder)])

    patches = json.loads((trip / "patches" / "booking-the-bird.json").read_text())
    assert status == 0
    assert patches[0]["set"]["location"]["lat"] == pytest.approx(52.3669475)
    assert patches[0]["set"]["cot"]["status"] == "on_request"


def test_booking_listing_refuses_a_slug_with_no_record(trip: Path, tmp_path: Path) -> None:
    assert cli.main(["booking-listing", str(trip), "booking-missing", str(tmp_path)]) == 1
