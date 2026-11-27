"""Tests for grouping listings into properties and flagging duplicates."""

from typing import Any

from lodging_finder import merge, records
from lodging_support import listing_dict


def _listing(**fields: Any) -> records.Listing:
    return records.parse_listing(listing_dict(**fields))


def test_url_normalization_drops_tracking_and_search_parameters() -> None:
    a = merge.normalize_url(
        "https://www.Example.com/Villa/?utm_source=x&checkin=2027-03-27&adults=2"
    )
    b = merge.normalize_url("http://example.com/villa")

    assert a == b == "example.com/villa"


def test_url_normalization_keeps_identifying_parameters() -> None:
    a = merge.normalize_url("https://example.com/property?id=12&checkin=2027-03-27")
    b = merge.normalize_url("https://example.com/property?id=13")

    assert a == "example.com/property?id=12"
    assert a != b


def test_shared_url_groups_listings() -> None:
    a = _listing(slug="a", url="https://example.com/x?utm_campaign=1")
    b = _listing(
        slug="b",
        name="Different name",
        url="https://other.com/y",
        other_urls=["http://www.example.com/x"],
    )

    assert merge.same_property(a, b)


def test_shared_platform_id_groups_listings() -> None:
    a = _listing(slug="a", name="One", url="https://a.com/1", platform_ids={"expedia": "777"})
    b = _listing(slug="b", name="Two", url="https://b.com/2", platform_ids={"expedia": "777"})

    assert merge.same_property(a, b)


def test_different_unit_numbers_stay_apart_in_one_complex() -> None:
    a = _listing(slug="a", name="Sunset Towers 224", url="https://a.com/1", address="1 Shore Rd")
    b = _listing(slug="b", name="Sunset Towers 318", url="https://b.com/2", address="1 Shore Rd")

    assert not merge.same_property(a, b)


def test_same_address_and_unit_group_listings() -> None:
    a = _listing(slug="a", name="Casa Bella", url="https://a.com/1", address="12 Shore Rd.")
    b = _listing(slug="b", name="Villa Different", url="https://b.com/2", address="12 shore rd")

    assert merge.same_property(a, b)


def test_name_overlap_groups_listings_with_stop_words_removed() -> None:
    a = _listing(slug="a", name="Hale Kai Estate Villa", url="https://a.com/1")
    b = _listing(slug="b", name="Hale Kai Estate House", url="https://b.com/2")

    assert merge.same_property(a, b)


def test_generic_words_alone_do_not_group() -> None:
    a = _listing(slug="a", name="Beach House", url="https://a.com/1")
    b = _listing(slug="b", name="Mountain House", url="https://b.com/2")

    assert not merge.same_property(a, b)


def test_close_positions_lower_the_name_bar() -> None:
    near = {"lat": 20.0, "lng": -156.0, "precision": "house", "source": "card"}
    close = {"lat": 20.0005, "lng": -156.0, "precision": "house", "source": "card"}
    a = _listing(slug="a", name="Kai Palms Cottage", url="https://a.com/1", location=near)
    b = _listing(slug="b", name="Kai Nui Cottage", url="https://b.com/2", location=close)
    far = _listing(
        slug="c",
        name="Kai Nui Cottage",
        url="https://c.com/3",
        location={"lat": 20.01, "lng": -156.0, "precision": "house", "source": "card"},
    )

    assert merge.same_property(a, b, frozenset({"cottage"}))
    assert not merge.same_property(a, far, frozenset({"cottage"}))


def test_different_regions_never_group() -> None:
    a = _listing(slug="a", url="https://same.com/x", region="Maui")
    b = _listing(slug="b", url="https://same.com/x", region="Kauai")

    assert not merge.same_property(a, b)


def test_group_listings_links_transitively() -> None:
    a = _listing(slug="a", name="Aaa", url="https://x.com/1", other_urls=["https://y.com/1"])
    b = _listing(slug="b", name="Bbb", url="https://y.com/1", other_urls=["https://z.com/1"])
    c = _listing(slug="c", name="Ccc", url="https://z.com/1")
    d = _listing(slug="d", name="Ddd", url="https://w.com/1")

    groups = merge.group_listings([a, b, c, d])

    assert sorted(sorted(item.slug for item in group) for group in groups) == [
        ["a", "b", "c"],
        ["d"],
    ]


def test_merge_prefers_an_agency_record_as_base() -> None:
    airbnb = _listing(
        slug="a", source="airbnb", url="https://airbnb.com/1", photos=["p1"], notes="n"
    )
    agency = _listing(slug="b", source="agency", url="https://agency.com/1")

    prop = merge.merge_group([airbnb, agency])

    assert prop.slug == "b"
    assert prop.urls == ("https://airbnb.com/1",)
    assert [item.slug for item in prop.channels] == ["b", "a"]


def test_duplicate_check_after_correction_finds_shared_ids() -> None:
    a = merge.merge_group([_listing(slug="a", name="Aaa", url="https://x.com/1")])
    b = merge.merge_group([_listing(slug="b", name="Bbb", url="https://y.com/1")])
    c = merge.merge_group(
        [_listing(slug="c", name="Ccc", url="https://z.com/1", platform_ids={"vrbo": "9"})]
    )
    d = merge.merge_group(
        [_listing(slug="d", name="Ddd", url="https://w.com/1", platform_ids={"vrbo": "9"})]
    )

    assert merge.duplicate_groups([a, b, c, d]) == [("c", "d")]
