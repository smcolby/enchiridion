"""Tests for photos, hidden and visible browsing, Airbnb parsing, quotes, and source commands."""

import base64
import datetime as dt
import functools
import http.server
import importlib.util
import io
import json
import os
import sys
import threading
from pathlib import Path
from typing import Any

import pytest
from lodging_finder import airbnb, browse, cli, net, photos, project, quotes, render
from lodging_finder.records import parse_listing
from lodging_finder.spec import parse_spec
from lodging_support import FakeTransport, Seq, listing_dict, make_fetcher, spec_dict

# Photos

PAGE = """
<html><head>
<meta property="og:image" content="https://cdn.example.com/a.jpg?w=1&amp;h=2">
<meta content="https://cdn.example.com/b.jpg" name="twitter:image">
</head><body>
<img src="https://cdn.example.com/logo.jpg"><img src="https://cdn.example.com/c.jpg">
<img srcset="https://cdn.example.com/d.webp 2x, https://cdn.example.com/e.webp 1x">
<img src="https://cdn.example.com/icon.svg"><img src="/relative.jpg">
</body></html>
"""


def test_photo_urls_prefer_social_cards_then_gallery() -> None:
    assert photos.photo_urls(PAGE) == [
        "https://cdn.example.com/a.jpg?w=1&h=2",
        "https://cdn.example.com/b.jpg",
        "https://cdn.example.com/c.jpg",
        "https://cdn.example.com/d.webp",
    ]


def test_shared_photos_are_dropped() -> None:
    urls = {
        "a": ["https://site/hero.jpg", "https://site/a1.jpg"],
        "b": ["https://site/hero.jpg", "https://site/b1.jpg"],
        "c": ["https://site/c1.jpg"],
    }

    assert photos.drop_shared(urls) == {
        "a": ["https://site/a1.jpg"],
        "b": ["https://site/b1.jpg"],
        "c": ["https://site/c1.jpg"],
    }


def _png(width: int, height: int, noise: bool = False) -> bytes:
    from PIL import Image

    if noise:
        image = Image.frombytes("RGB", (width, height), os.urandom(width * height * 3))
    else:
        image = Image.new("RGB", (width, height), (200, 80, 40))
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def _size(jpeg: bytes) -> tuple[int, int]:
    from PIL import Image

    return Image.open(io.BytesIO(jpeg)).size


def test_resize_scales_the_longer_side_and_returns_jpeg() -> None:
    jpeg = photos.resize_jpeg(_png(2000, 1000), max_side=720)

    assert jpeg[:3] == b"\xff\xd8\xff"
    assert _size(jpeg) == (720, 360)


def test_small_images_are_not_enlarged() -> None:
    assert _size(photos.resize_jpeg(_png(300, 200))) == (300, 200)


def test_a_strip_fits_its_budget_by_stepping_down() -> None:
    sources = [_png(1200, 900, noise=True) for _ in range(3)]

    generous = photos.fit_strip(sources, 3, budget_bytes=10_000_000)
    tight = photos.fit_strip(sources, 3, budget_bytes=120_000)

    assert len(generous) == 3
    assert max(_size(item)[0] for item in generous) == 720
    assert sum(len(item) for item in tight) <= 120_000
    assert max(_size(item)[0] for item in tight) < 720


def test_strip_keeps_only_the_requested_count() -> None:
    sources = [_png(400, 300) for _ in range(5)]

    assert len(photos.fit_strip(sources, 2, budget_bytes=10_000_000)) == 2


def test_data_uri_wraps_jpeg_bytes() -> None:
    uri = photos.data_uri(b"abc")

    assert uri == "data:image/jpeg;base64," + base64.b64encode(b"abc").decode()


def test_resize_reports_missing_pillow(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "PIL", None)

    with pytest.raises(photos.PillowMissing):
        photos.resize_jpeg(b"x")


def test_binary_files_are_cached(tmp_path: Path) -> None:
    transport = FakeTransport([("cdn.example.com", net.RawResponse(200, b"\x00\x01binary"))])
    fetcher, _, _ = make_fetcher(tmp_path, transport)

    first = fetcher.fetch_bytes("https://cdn.example.com/a.jpg")
    second = fetcher.fetch_bytes("https://cdn.example.com/a.jpg")

    assert first == second == b"\x00\x01binary"
    assert transport.count("cdn.example.com") == 1


def test_binary_fetch_refuses_errors_and_huge_files(tmp_path: Path) -> None:
    routes = [
        ("missing", net.RawResponse(404, b"")),
        ("huge", net.RawResponse(200, b"x" * (net.MAX_IMAGE_BYTES + 1))),
    ]
    fetcher, _, _ = make_fetcher(tmp_path, FakeTransport(routes))

    with pytest.raises(net.NetError, match="answered 404"):
        fetcher.fetch_bytes("https://cdn.example.com/missing.jpg")
    with pytest.raises(net.NetError, match="larger than"):
        fetcher.fetch_bytes("https://cdn.example.com/huge.jpg")


# Hidden browser


@pytest.mark.parametrize(
    ("url", "kind", "blocked"),
    [
        ("https://example.com/p.jpg", "image", True),
        ("https://example.com/f.woff2", "font", True),
        ("https://example.com/app.js", "script", False),
        ("https://www.google-analytics.com/collect", "script", True),
        ("https://static.hotjar.com/x.js", "script", True),
        ("https://example.com/api/rates", "fetch", False),
    ],
)
def test_request_blocking(url: str, kind: str, blocked: bool) -> None:
    assert render.should_block(url, kind) is blocked


def test_images_load_when_asked() -> None:
    assert render.should_block("https://example.com/p.jpg", "image", allow_images=True) is False
    assert render.should_block("https://hotjar.com/x", "image", allow_images=True) is True


def test_missing_playwright_has_a_fallback_message(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "playwright", None)
    monkeypatch.setitem(sys.modules, "playwright.sync_api", None)

    with pytest.raises(render.BrowserUnavailable, match="Playwright is not installed"):
        render.load_playwright()


class _QuietHandler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, format: str, *args: Any) -> None:
        return None


def _chrome_ready() -> bool:
    if importlib.util.find_spec("playwright") is None:
        return False
    chrome = browse.find_chrome()
    return chrome is not None and chrome.exists()


@pytest.mark.skipif(not _chrome_ready(), reason="needs Playwright and an installed Chrome")
def test_render_snapshots_script_output_and_json_calls(tmp_path: Path) -> None:
    site = tmp_path / "site"
    site.mkdir()
    (site / "index.html").write_text(
        "<html><head><title>Rates</title></head><body><div id=out>loading</div><script>"
        "fetch('/rates.json').then(r => r.json()).then(d => "
        "{document.getElementById('out').textContent = 'Total ' + d.total});"
        "</script></body></html>"
    )
    (site / "rates.json").write_text('{"total": 1234}')
    handler = functools.partial(_QuietHandler, directory=str(site))
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        url = f"http://127.0.0.1:{server.server_address[1]}/index.html"
        snapshot = render.render(url, tmp_path / "out", wait_seconds=0.5)
    finally:
        server.shutdown()

    assert snapshot.status == 200
    assert snapshot.title == "Rates"
    assert "Total 1234" in (tmp_path / "out/page.txt").read_text()
    assert snapshot.xhr == 1
    assert json.loads((tmp_path / "out/xhr/000.json").read_text()) == {"total": 1234}


# Visible browser


@pytest.mark.parametrize(
    ("label", "forbidden"),
    [
        ("Check availability", False),
        ("Show prices", False),
        ("Search", False),
        ("Update dates", False),
        ("Book now", True),
        ("Reserve", True),
        ("Request to book", True),
        ("Contact host", True),
        ("Send inquiry", True),
        ("Log in", True),
        ("Sign up", True),
        ("Continue to payment", True),
        ("Search and reserve", True),
    ],
)
def test_form_rule_labels(label: str, forbidden: bool) -> None:
    assert browse.is_forbidden_control(label) is forbidden


class _Locator:
    def __init__(self, log: list[str], name: str) -> None:
        self.log, self.name = log, name

    def or_(self, other: "_Locator") -> "_Locator":
        return self

    @property
    def first(self) -> "_Locator":
        return self

    def click(self, timeout: int) -> None:
        self.log.append(self.name)


class _Page:
    def __init__(self) -> None:
        self.clicks: list[str] = []

    def get_by_role(self, role: str, name: str) -> _Locator:
        return _Locator(self.clicks, name)


def test_safe_click_refuses_booking_controls_without_touching_the_page() -> None:
    page = _Page()

    with pytest.raises(PermissionError, match="never touches that form"):
        browse.safe_click(page, "Book now")

    assert page.clicks == []


def test_safe_click_clicks_an_availability_check() -> None:
    page = _Page()

    browse.safe_click(page, "Check availability")

    assert page.clicks == ["Check availability"]


def test_chrome_path_can_be_overridden(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    fake = tmp_path / "chrome"
    monkeypatch.setenv("LODGING_FINDER_CHROME", str(fake))

    assert browse.find_chrome() == fake


def test_start_launches_chrome_with_a_saved_profile(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    chrome = tmp_path / "chrome"
    chrome.write_text("")
    monkeypatch.setenv("LODGING_FINDER_CHROME", str(chrome))
    monkeypatch.setenv("LODGING_FINDER_CACHE", str(tmp_path / "cache"))
    monkeypatch.setenv("LODGING_FINDER_CDP_PORT", "9455")
    commands: list[list[str]] = []

    port = browse.start_browser(launcher=commands.append, wait=lambda: True)

    assert port == 9455
    assert commands[0][0] == str(chrome)
    assert "--remote-debugging-port=9455" in commands[0]
    assert f"--user-data-dir={tmp_path / 'cache' / 'chrome-profile'}" in commands[0]


def test_start_without_chrome_explains_the_fallback(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("LODGING_FINDER_CHROME", str(tmp_path / "missing"))
    monkeypatch.setenv("LODGING_FINDER_CDP_PORT", "9456")

    with pytest.raises(render.BrowserUnavailable, match="Google Chrome was not found"):
        browse.start_browser()


def test_a_second_concurrent_browse_is_refused(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    pytest.importorskip("playwright")
    monkeypatch.setenv("LODGING_FINDER_CACHE", str(tmp_path / "cache"))
    monkeypatch.setattr(browse, "is_running", lambda port=None: True)
    from lodging_finder.locking import file_lock

    with file_lock(tmp_path / "cache" / "browse.lock"):
        with pytest.raises(render.BrowserUnavailable, match="another browse is running"):
            with browse.session():
                pass


def test_browse_needs_the_browser_to_be_running(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    pytest.importorskip("playwright")
    monkeypatch.setattr(browse, "is_running", lambda port=None: False)

    with pytest.raises(render.BrowserUnavailable, match="browser start"):
        browse.browse("https://example.com", tmp_path / "out")


def test_checklist_lists_each_url_once(tmp_path: Path) -> None:
    path = browse.add_to_checklist(tmp_path, "https://example.com/a", "Chrome missing")
    browse.add_to_checklist(tmp_path, "https://example.com/a", "Chrome missing")
    browse.add_to_checklist(tmp_path, "https://example.com/b", "Chrome missing")

    lines = path.read_text().splitlines()

    assert lines[0] == "# Pages to open by hand"
    assert [line for line in lines if line.startswith("- [ ]")] == [
        "- [ ] https://example.com/a (Chrome missing)",
        "- [ ] https://example.com/b (Chrome missing)",
    ]


def test_challenge_evaluation_reads_title_and_text() -> None:
    assert browse.evaluate_challenge(200, "Just a moment...", "")
    assert browse.evaluate_challenge(403, "", "")
    assert not browse.evaluate_challenge(200, "Villa Rosa", "Sleeps 8")


def test_running_check_is_false_when_nothing_listens() -> None:
    assert browse.is_running(port=9) is False


# Airbnb


def _search_html(ids: list[str], cursors: list[str]) -> str:
    def result(room: str) -> dict[str, Any]:
        encoded = base64.b64encode(f"StayListing:{room}".encode()).decode()
        return {
            "demandStayListing": {
                "id": encoded,
                "location": {"coordinate": {"latitude": 47.1, "longitude": 12.7}},
            },
            "nameLocalized": {"localizedStringWithTranslationPreference": f"Chalet {room}"},
            "title": "Chalet in Kals",
            "subtitle": "Mountain view",
            "structuredContent": {"primaryLine": [{"body": "3 bedrooms"}, {"body": "5 beds"}]},
            "avgRatingLocalized": "4.9",
            "structuredDisplayPrice": {
                "primaryLine": {"accessibilityLabel": "$2,410 total before taxes"}
            },
            "contextualPictures": [{"picture": f"https://img.example.com/{room}.jpg"}],
        }

    state = {
        "niobeClientData": [
            [
                "key",
                {
                    "data": {
                        "presentation": {
                            "staysSearch": {
                                "results": {
                                    "searchResults": [result(room) for room in ids],
                                    "paginationInfo": {"pageCursors": cursors},
                                }
                            }
                        }
                    }
                },
            ]
        ]
    }
    script = (
        f'<script id="data-deferred-state-0" type="application/json">{json.dumps(state)}</script>'
    )
    return f"<html>{script}</html>"


def _listing_html() -> str:
    state = {
        "sections": [
            {"__typename": "AmenityItem", "title": "Private pool", "available": True},
            {"__typename": "AmenityItem", "title": "Crib", "available": False},
            {"__typename": "AmenityItem", "title": "Kitchen"},
            {
                "__typename": "MediaTourStop",
                "name": "Bedroom 1",
                "description": {
                    "descriptions": [{"text": "1 queen bed"}, {"text": "1 single bed"}]
                },
            },
            {
                "__typename": "MediaTourStop",
                "name": "Living room",
                "description": {"descriptions": [{"text": "1 sofa bed"}]},
            },
            {
                "__typename": "ListingPdpHighlight",
                "headline": {"localizedContent": "Self check-in"},
                "body": {"localizedContent": "Lockbox"},
            },
            {
                "__typename": "Html",
                "htmlText": "<p>"
                + "A quiet chalet beside the stream. " * 8
                + "The private pool is heated.</p>",
            },
            {"lat": 47.12, "lng": 12.71},
        ]
    }
    return (
        "<html><head><title>Chalet 11 - Airbnb</title></head>"
        f'<script id="data-deferred-state-0">{json.dumps(state)}</script></html>'
    )


def _spec(**sections: Any) -> Any:
    raw = spec_dict()
    raw["party"]["groups"][0].update(children=[5], infants=1)
    raw["party"]["groups"][0]["sleeping"] = {"beds": [2, 1], "cot": True}
    raw.update(sections)
    return parse_spec(raw)


def test_search_page_parses_results_and_cursors() -> None:
    results, cursors = airbnb.parse_search_page(_search_html(["11", "12"], ["c1", "c2"]), _spec())

    assert [r.id for r in results] == ["11", "12"]
    assert cursors == ["c1", "c2"]
    first = results[0]
    assert first.name == "Chalet 11"
    assert first.rooms == ("3 bedrooms", "5 beds")
    assert (first.lat, first.lng) == (47.1, 12.7)
    assert first.photo == "https://img.example.com/11.jpg"


def test_room_url_carries_dates_and_guests() -> None:
    url = airbnb.room_url("11", _spec(), "EUR")

    assert "check_in=2027-06-05" in url
    assert "check_out=2027-06-12" in url
    assert "adults=2" in url
    assert "children=1" in url
    assert "infants=1" in url
    assert "currency=EUR" in url


def test_search_url_takes_caller_filters() -> None:
    url = airbnb.search_url("Hohe Tauern, Austria", _spec(), {"amenities[]": 7})

    assert url.startswith("https://www.airbnb.com/s/Hohe%20Tauern%2C%20Austria/homes?")
    assert "checkin=2027-06-05" in url
    assert "amenities%5B%5D=7" in url


def test_search_follows_cursors_and_dedupes(tmp_path: Path) -> None:
    pages = Seq(
        _search_html(["11", "12"], ["c1"]),
        _search_html(["12", "13"], ["c1", "c2"]),
        _search_html(["14"], ["c1", "c2"]),
    )
    transport = FakeTransport([("airbnb.com/s/", pages)])
    fetcher, _, _ = make_fetcher(tmp_path, transport)
    spec = _spec()

    results = airbnb.search(fetcher, airbnb.search_url("Kals", spec), spec)

    assert [r.id for r in results] == ["11", "12", "13", "14"]
    assert "cursor=c1" in transport.calls[1].url
    assert "cursor=c2" in transport.calls[2].url


def test_a_page_without_data_is_blocked() -> None:
    with pytest.raises(airbnb.AirbnbBlocked):
        airbnb.parse_search_page("<html>nothing</html>", _spec())


@pytest.mark.parametrize(
    ("label", "amount"),
    [
        ("$12,345 total before taxes", 12345.0),
        ("€ 1.234 total", 1234.0),
        ("1.234,56 € insgesamt", 1234.56),
        ("12 345 € pour 8 nuits", 12345.0),
        ("$950", 950.0),
        ("US$2,100.50 total", 2100.5),
        ("no price shown", None),
    ],
)
def test_price_labels(label: str, amount: float | None) -> None:
    assert airbnb.parse_price(label) == amount


def test_listing_digest_sections() -> None:
    digest = airbnb.digest_listing(_listing_html())

    assert digest.title == "Chalet 11 - Airbnb"
    assert digest.amenities == ("Private pool", "Kitchen")
    assert digest.unavailable == ("Crib",)
    assert digest.sleeping == ("Bedroom 1: 1 queen bed, 1 single bed", "Living room: 1 sofa bed")
    assert digest.coordinates == ((47.12, 12.71),)
    assert "## Not available\nCrib" in digest.text


def test_bedrooms_quote_their_source_line() -> None:
    rooms = airbnb.bedrooms_from_digest(airbnb.digest_listing(_listing_html()))

    assert rooms[0] == {
        "room": "Bedroom 1",
        "beds": ["1 queen bed", "1 single bed"],
        "quote": "Bedroom 1: 1 queen bed, 1 single bed",
    }


def test_signals_flag_mentions_of_a_criterion() -> None:
    criteria = [
        {
            "id": "pool",
            "kind": "graded",
            "label": "Pool",
            "levels": [{"label": "private", "class": "good"}, {"label": "none", "class": "bad"}],
        },
        {
            "id": "sauna",
            "kind": "graded",
            "label": "Sauna",
            "levels": [{"label": "yes", "class": "good"}, {"label": "no", "class": "poor"}],
        },
    ]
    spec = _spec(criteria=criteria)

    found = airbnb.signals(airbnb.digest_listing(_listing_html()), spec)

    assert "Private pool" in found["pool"]
    assert any("heated" in line for line in found["pool"])
    assert "sauna" not in found


def test_a_search_result_becomes_a_valid_record() -> None:
    spec = _spec()
    results, _ = airbnb.parse_search_page(_search_html(["11"], []), spec)
    digest = airbnb.digest_listing(_listing_html())
    stamp = "2027-01-12T10:00:00+01:00"

    record = airbnb.to_listing_record(results[0], spec, stamp, "EUR", digest)
    listing = parse_listing(record)

    assert listing.slug == "airbnb-11"
    assert listing.platform_ids == {"airbnb": "11"}
    assert listing.location is not None
    assert listing.location.precision == "area"
    assert listing.quotes[0].total == 2410.0
    assert listing.quotes[0].taxes_in_total is False
    assert listing.availability is not None
    assert listing.availability.method == "date_filtered_search"
    assert listing.bedrooms[0].beds == ("1 queen bed", "1 single bed")


# Quotes


def test_quote_without_an_adapter_is_none() -> None:
    quotes.clear_adapters()

    assert (
        quotes.quote(
            "https://agency.example.com/villa", dt.date(2027, 6, 5), dt.date(2027, 6, 12), 2
        )
        is None
    )


def test_adapter_is_matched_on_the_host_suffix() -> None:
    quotes.clear_adapters()
    seen: list[quotes.QuoteRequest] = []

    def adapter(request: quotes.QuoteRequest) -> Any:
        seen.append(request)
        return None

    quotes.register_adapter("bookings.example.com", adapter)
    try:
        quotes.quote(
            "https://www.bookings.example.com/v/1",
            dt.date(2027, 6, 5),
            dt.date(2027, 6, 12),
            2,
            1,
            1,
        )
        quotes.quote("https://other.example.com/v/1", dt.date(2027, 6, 5), dt.date(2027, 6, 12), 2)
    finally:
        quotes.clear_adapters()

    assert len(seen) == 1
    assert (seen[0].adults, seen[0].children, seen[0].infants) == (2, 1, 1)


# Commands


def _trip(tmp_path: Path) -> Path:
    created = project.init_project(tmp_path / "trip")
    created.spec_path.write_text(json.dumps(spec_dict()))
    return created.root


def test_airbnb_search_command_writes_records_and_a_search_record(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    root = _trip(tmp_path)
    transport = FakeTransport([("airbnb.com/s/", _search_html(["11", "12"], []))])
    fetcher, _, _ = make_fetcher(tmp_path, transport)
    monkeypatch.setattr(cli, "new_fetcher", lambda: fetcher)

    status = cli.main(
        [
            "airbnb-search",
            str(root),
            "--query",
            "Kals",
            "--filter",
            "amenities[]=7",
            "--criterion",
            "pool",
        ]
    )

    assert status == 0
    assert "2 results, 2 new records" in capsys.readouterr().out
    assert (
        parse_listing(json.loads((root / "records/airbnb-11.json").read_text())).slug == "airbnb-11"
    )
    search = json.loads(next((root / "searches").glob("airbnb-*.json")).read_text())
    assert search["filters"] == {"amenities[]": "7"}
    assert search["criteria"] == ["pool"]


def test_airbnb_search_reports_a_challenge_with_status_3(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    root = _trip(tmp_path)
    transport = FakeTransport([("airbnb.com", net.RawResponse(403, b"blocked"))])
    fetcher, _, _ = make_fetcher(tmp_path, transport)
    monkeypatch.setattr(cli, "new_fetcher", lambda: fetcher)

    status = cli.main(["airbnb-search", str(root), "--query", "Kals"])

    assert status == 3
    assert "visible browser" in capsys.readouterr().err


def test_airbnb_listing_command_patches_bedrooms_and_keeps_the_page(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    root = _trip(tmp_path)
    record = listing_dict(slug="airbnb-11", url="https://www.airbnb.com/rooms/11")
    (root / "records/airbnb-11.json").write_text(json.dumps(record))
    transport = FakeTransport([("airbnb.com/rooms/11", _listing_html())])
    fetcher, _, _ = make_fetcher(tmp_path, transport)
    monkeypatch.setattr(cli, "new_fetcher", lambda: fetcher)

    status = cli.main(["airbnb-listing", str(root), "11"])

    patches = json.loads((root / "patches/airbnb-11.json").read_text())
    assert status == 0
    assert patches[0]["set"]["bedrooms"][0]["room"] == "Bedroom 1"
    assert (root / "raw/airbnb-11/page.json").is_file()
    assert (root / "raw/airbnb-11/sections.txt").is_file()
    assert "2 bedrooms read" in capsys.readouterr().out


def test_render_command_falls_back_when_the_browser_is_missing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setitem(sys.modules, "playwright", None)
    monkeypatch.setitem(sys.modules, "playwright.sync_api", None)

    status = cli.main(["render", "https://example.com", "--out", str(tmp_path / "out")])

    assert status == 4
    assert "Playwright is not installed" in capsys.readouterr().err


def test_browse_command_adds_the_url_to_the_checklist_when_unavailable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _trip(tmp_path)
    monkeypatch.setitem(sys.modules, "playwright", None)
    monkeypatch.setitem(sys.modules, "playwright.sync_api", None)

    status = cli.main(
        ["browse", "https://www.vrbo.com/1", "--out", str(tmp_path / "out"), "--folder", str(root)]
    )

    assert status == 4
    checklist = (root / "queue/browser-checklist.md").read_text()
    assert "https://www.vrbo.com/1" in checklist


def test_browse_command_reports_a_challenge_with_status_3(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def challenged(url: str, out: Path, **kwargs: Any) -> Any:
        raise browse.ChallengeShown(
            "challenge on x: solve it in the open Chrome window, then retry"
        )

    monkeypatch.setattr(browse, "browse", challenged)

    status = cli.main(["browse", "https://example.com", "--out", str(tmp_path / "out")])

    assert status == browse.CHALLENGE_EXIT == 3
    assert "solve it in the open Chrome window" in capsys.readouterr().err


def test_photos_command_finds_urls_and_drops_shared_ones(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    root = _trip(tmp_path)
    for slug in ("one", "two"):
        record = listing_dict(slug=slug, name=slug, url=f"https://agency.example.com/{slug}")
        (root / f"records/{slug}.json").write_text(json.dumps(record))

    def page(request: net.Request) -> str:
        own = request.url.rsplit("/", 1)[1]
        return (
            '<meta property="og:image" content="https://cdn.example.com/site-hero.jpg">'
            f'<img src="https://cdn.example.com/{own}-1.jpg">'
        )

    fetcher, _, _ = make_fetcher(tmp_path, FakeTransport([("agency.example.com", page)]))
    monkeypatch.setattr(cli, "new_fetcher", lambda: fetcher)

    status = cli.main(["photos", str(root)])

    one = json.loads((root / "patches/one.json").read_text())
    assert status == 0
    assert one[0]["set"]["photos"] == ["https://cdn.example.com/one-1.jpg"]
    assert "Photos set for 2 listings" in capsys.readouterr().out
