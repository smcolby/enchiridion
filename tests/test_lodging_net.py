"""Tests for fetching: caching, pacing, back-off, challenges, and geocoding."""

import json
import subprocess
from pathlib import Path

import pytest
from lodging_finder import geocode, net
from lodging_finder.records import Location, parse_listing
from lodging_support import FakeTransport, Seq, listing_dict, make_fetcher

OVERPASS_OK = {"elements": []}


def _service_fetcher(tmp_path: Path, routes: list) -> tuple:
    transport = FakeTransport(routes)
    fetcher, sleeps, clock = make_fetcher(tmp_path, transport)
    return fetcher, transport, sleeps, clock


# Caching and pacing


def test_second_identical_request_is_served_from_the_cache(tmp_path: Path) -> None:
    fetcher, transport, _, _ = _service_fetcher(tmp_path, [("nominatim", [{"lat": "1"}])])

    first = fetcher.service("nominatim", params={"q": "x"})
    second = fetcher.service("nominatim", params={"q": "x"})

    assert not first.from_cache
    assert second.from_cache
    assert transport.count("nominatim") == 1


def test_cache_entry_expires_after_its_lifetime(tmp_path: Path) -> None:
    fetcher, transport, _, clock = _service_fetcher(tmp_path, [("elevation", {"elevation": [5]})])
    fetcher.service("elevation", params={"latitude": 1})

    clock[0] += 31 * net.DAY
    fetcher.service("elevation", params={"latitude": 1})

    assert transport.count("elevation") == 2


def test_listing_pages_are_never_reused_but_are_kept_for_evidence(tmp_path: Path) -> None:
    fetcher, transport, _, _ = _service_fetcher(tmp_path, [("example.com", "<html>listing</html>")])

    first = fetcher.page("https://example.com/villa")
    second = fetcher.page("https://example.com/villa")

    assert transport.count("example.com") == 2
    assert first.cache_path is not None
    assert json.loads(first.cache_path.read_text())["body"] == "<html>listing</html>"
    assert second.from_cache is False


def test_evidence_copy_lands_in_the_trip_folder(tmp_path: Path) -> None:
    fetcher, _, _, _ = _service_fetcher(tmp_path, [("example.com", "<html>listing</html>")])
    response = fetcher.page("https://example.com/villa")

    copied = net.copy_evidence(response, tmp_path / "trip/raw", "villa")

    assert json.loads(copied.read_text())["url"] == "https://example.com/villa"


def test_requests_to_one_host_are_spaced_by_its_gap(tmp_path: Path) -> None:
    fetcher, _, sleeps, _ = _service_fetcher(tmp_path, [("nominatim", [])])

    fetcher.service("nominatim", params={"q": "a"})
    fetcher.service("nominatim", params={"q": "b"})

    assert sleeps == [pytest.approx(1.1)]


def test_pacing_is_shared_through_the_cache_folder(tmp_path: Path) -> None:
    transport = FakeTransport([("nominatim", [])])
    first, _, clock = make_fetcher(tmp_path, transport)
    second, second_sleeps, _ = make_fetcher(tmp_path, transport)

    first.service("nominatim", params={"q": "a"})
    second.service("nominatim", params={"q": "b"})

    assert second_sleeps == [pytest.approx(1.1)]
    assert clock[0] > 0


def test_user_agent_names_the_tool_and_the_contact(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LODGING_FINDER_CONTACT", "trips@example.org")

    assert net.user_agent() == f"lodging-finder/{net.VERSION} (+trips@example.org)"


def test_cache_folder_follows_the_override(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("LODGING_FINDER_CACHE", str(tmp_path / "elsewhere"))

    assert net.default_cache_dir() == tmp_path / "elsewhere"


# Back-off and stopping


def test_overloaded_mirror_is_rotated_with_a_pause(tmp_path: Path) -> None:
    answers = [
        net.RawResponse(429, b"slow down"),
        net.RawResponse(200, json.dumps(OVERPASS_OK).encode()),
    ]
    fetcher, transport, sleeps, _ = _service_fetcher(tmp_path, [("interpreter", Seq(*answers))])

    response = fetcher.service("overpass", data="[out:json];out;")

    assert response.json() == OVERPASS_OK
    urls = [call.url for call in transport.calls]
    assert urls[0] != urls[1]
    assert 10.0 in sleeps


def test_overpass_remark_on_a_200_counts_as_overloaded(tmp_path: Path) -> None:
    busy = json.dumps({"elements": [], "remark": "runtime error: Query timed out"})
    answers = [net.RawResponse(200, busy.encode()), net.RawResponse(200, b'{"elements": [1]}')]
    fetcher, _, _, _ = _service_fetcher(tmp_path, [("interpreter", Seq(*answers))])

    response = fetcher.service("overpass", data="q")

    assert response.json() == {"elements": [1]}


def test_a_server_error_on_one_mirror_moves_on_to_the_next(tmp_path: Path) -> None:
    answers = [net.RawResponse(500, b"backend down"), net.RawResponse(200, b'{"elements": [1]}')]
    fetcher, transport, _, _ = _service_fetcher(tmp_path, [("interpreter", Seq(*answers))])

    response = fetcher.service("overpass", data="q")

    assert response.json() == {"elements": [1]}
    assert transport.calls[0].url != transport.calls[1].url


def test_a_timeout_on_one_mirror_moves_on_to_the_next(tmp_path: Path) -> None:
    def timed_out(request: net.Request) -> net.RawResponse:
        raise net.NetError("curl failed for overpass.kumi.systems with exit status 28")

    answers = [timed_out, net.RawResponse(200, b'{"elements": [2]}')]
    fetcher, _, _, _ = _service_fetcher(tmp_path, [("interpreter", Seq(*answers))])

    response = fetcher.service("overpass", data="q")

    assert response.json() == {"elements": [2]}


def test_timeouts_on_every_mirror_end_in_a_rate_limited_error(tmp_path: Path) -> None:
    def timed_out(request: net.Request) -> net.RawResponse:
        raise net.NetError("curl failed with exit status 28")

    fetcher, transport, _, _ = _service_fetcher(tmp_path, [("interpreter", timed_out)])

    with pytest.raises(net.RateLimited, match="exit status 28"):
        fetcher.service("overpass", data="q")

    assert transport.count("interpreter") == net.MAX_ATTEMPTS


def test_a_server_error_from_a_single_mirror_service_is_not_retried(tmp_path: Path) -> None:
    fetcher, transport, _, _ = _service_fetcher(
        tmp_path, [("nominatim", net.RawResponse(500, b"broken"))]
    )

    with pytest.raises(net.NetError, match="answered 500"):
        fetcher.service("nominatim", params={"q": "x"})

    assert transport.count("nominatim") == 1


def test_back_off_gives_up_with_a_rate_limited_error(tmp_path: Path) -> None:
    fetcher, transport, sleeps, _ = _service_fetcher(
        tmp_path, [("interpreter", net.RawResponse(429, b"no"))]
    )

    with pytest.raises(net.RateLimited, match="overpass is overloaded"):
        fetcher.service("overpass", data="q")

    assert transport.count("interpreter") == net.MAX_ATTEMPTS
    assert [s for s in sleeps if s >= 10] == [10.0, 20.0, 30.0, 40.0, 50.0, 60.0]


def test_a_not_found_is_not_retried(tmp_path: Path) -> None:
    fetcher, transport, _, _ = _service_fetcher(
        tmp_path, [("nominatim", net.RawResponse(404, b"missing"))]
    )

    with pytest.raises(net.NetError, match="answered 404"):
        fetcher.service("nominatim", params={"q": "x"})

    assert transport.count("nominatim") == 1


def test_booking_site_rate_limit_stops_immediately(tmp_path: Path) -> None:
    fetcher, transport, _, _ = _service_fetcher(
        tmp_path, [("example.com", net.RawResponse(429, b"too many"))]
    )

    with pytest.raises(net.RateLimited, match="rate limiting"):
        fetcher.page("https://example.com/villa")

    assert transport.count("example.com") == 1


@pytest.mark.parametrize(
    ("status", "body"),
    [
        (403, "Forbidden"),
        (200, "<title>Just a moment...</title>"),
        (200, "Please complete the CAPTCHA to continue"),
    ],
)
def test_challenge_pages_are_reported(tmp_path: Path, status: int, body: str) -> None:
    fetcher, _, _, _ = _service_fetcher(
        tmp_path, [("example.com", net.RawResponse(status, body.encode()))]
    )

    with pytest.raises(net.ChallengeDetected, match="use the visible browser"):
        fetcher.page("https://example.com/villa")


def test_challenge_detection_looks_at_status_and_markers() -> None:
    assert net.looks_like_challenge(429, "")
    assert net.looks_like_challenge(200, "verify you are human")
    assert not net.looks_like_challenge(200, "<html>A lovely villa</html>")


def test_unresolvable_host_stops_with_a_clear_message(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fake_run(*args: object, **kwargs: object) -> subprocess.CompletedProcess[bytes]:
        return subprocess.CompletedProcess(args=[], returncode=6, stdout=b"", stderr=b"")

    monkeypatch.setattr(net.subprocess, "run", fake_run)

    with pytest.raises(net.HostUnresolvable, match="could not resolve example.com"):
        net.curl_transport(net.Request("https://example.com/", "ua"))


def test_curl_status_is_split_from_the_body(monkeypatch: pytest.MonkeyPatch) -> None:
    def fake_run(*args: object, **kwargs: object) -> subprocess.CompletedProcess[bytes]:
        return subprocess.CompletedProcess(
            args=[], returncode=0, stdout=b'{"a": 1}\n200', stderr=b""
        )

    monkeypatch.setattr(net.subprocess, "run", fake_run)

    response = net.curl_transport(net.Request("https://example.com/", "ua"))

    assert (response.status, response.body) == (200, b'{"a": 1}')


# Geocoding


def _listing(**fields: object):
    return parse_listing(listing_dict(**fields))


def _nominatim(kind: str = "house") -> list[dict[str, str]]:
    return [{"lat": "52.37", "lon": "4.89", "addresstype": kind}]


def test_listing_coordinates_win_over_any_geocoder(tmp_path: Path) -> None:
    fetcher, transport, _, _ = _service_fetcher(tmp_path, [])
    pin = {"lat": 1.0, "lng": 2.0, "precision": "area", "source": "airbnb pin"}

    result = geocode.geocode_listing(_listing(location=pin, address="1 A St"), fetcher)

    assert result.location == Location(1.0, 2.0, "area", "airbnb pin")
    assert transport.calls == []


def test_address_goes_to_nominatim_with_the_trip_country(tmp_path: Path) -> None:
    fetcher, transport, _, _ = _service_fetcher(tmp_path, [("nominatim", _nominatim("house"))])

    result = geocode.geocode_listing(_listing(address="12 Keizersgracht, Unit 4B"), fetcher, "nl")

    assert result.location == Location(52.37, 4.89, "house", "nominatim")
    url = transport.calls[0].url
    assert "countrycodes=nl" in url
    assert "Unit" not in url


def test_no_country_lock_without_a_trip_country(tmp_path: Path) -> None:
    fetcher, transport, _, _ = _service_fetcher(tmp_path, [("nominatim", _nominatim())])

    geocode.geocode_listing(_listing(address="12 Keizersgracht"), fetcher)

    assert "countrycodes" not in transport.calls[0].url


def test_photon_is_the_fallback(tmp_path: Path) -> None:
    photon = {
        "features": [
            {"geometry": {"coordinates": [4.9, 52.4]}, "properties": {"osm_value": "street"}}
        ]
    }
    fetcher, _, _, _ = _service_fetcher(tmp_path, [("nominatim", []), ("photon", photon)])

    result = geocode.geocode_listing(_listing(address="Keizersgracht"), fetcher)

    assert result.location == Location(52.4, 4.9, "street", "photon")


def test_house_number_retry_lowers_precision_to_street(tmp_path: Path) -> None:
    def answer(request: net.Request) -> net.RawResponse:
        found = "12+Keizersgracht" not in request.url and "12%20Keizersgracht" not in request.url
        body = _nominatim("house") if found else []
        return net.RawResponse(200, json.dumps(body).encode())

    fetcher, _, _, _ = _service_fetcher(
        tmp_path, [("nominatim", answer), ("photon", {"features": []})]
    )

    result = geocode.geocode_listing(_listing(address="12 Keizersgracht"), fetcher)

    assert result.location is not None
    assert result.location.precision == "street"
    assert "house number not matched" in result.note


def test_nothing_found_is_none_not_a_guess(tmp_path: Path) -> None:
    fetcher, _, _, _ = _service_fetcher(tmp_path, [("nominatim", []), ("photon", {"features": []})])

    result = geocode.geocode_listing(_listing(address="Nowhere Lane"), fetcher)

    assert result.location is None
    assert "no geocoder matched" in result.note


def test_listing_without_address_or_pin_cannot_be_located(tmp_path: Path) -> None:
    fetcher, _, _, _ = _service_fetcher(tmp_path, [])

    result = geocode.geocode_listing(_listing(), fetcher)

    assert result.location is None
    assert result.note == "no coordinates and no address"


def test_geocoder_failure_falls_through_to_the_next_source(tmp_path: Path) -> None:
    photon = {
        "features": [
            {"geometry": {"coordinates": [4.9, 52.4]}, "properties": {"osm_value": "house"}}
        ]
    }
    fetcher, _, _, _ = _service_fetcher(
        tmp_path, [("nominatim", net.RawResponse(500, b"boom")), ("photon", photon)]
    )

    result = geocode.geocode_listing(_listing(address="Keizersgracht 5"), fetcher)

    assert result.location == Location(52.4, 4.9, "house", "photon")


def test_precision_mapping() -> None:
    assert geocode.precision_for("house") == "house"
    assert geocode.precision_for("road") == "street"
    assert geocode.precision_for("suburb") == "area"
    assert geocode.precision_for(None) == "unknown"
