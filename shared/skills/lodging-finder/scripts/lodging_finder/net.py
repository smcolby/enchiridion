"""Fetching through a shared cache, with pacing and per-service back-off.

Every request goes through curl with an honest user agent. Responses are cached
per kind of data in a user-level folder shared across trips, with a lifetime for
each kind. A lock file holds per-host pacing across processes, so parallel
agents together stay within a service's limits.

Map services (Overpass, Nominatim, Photon, OSRM, the OSM foot and bike routers)
back off and rotate servers on "too many requests" responses, server errors, and
timeouts. Booking sites stop and report on rate limits and
challenge pages, and a host that will not resolve stops with a clear message.
"""

import base64
import hashlib
import json
import os
import subprocess
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlencode, urlsplit

from lodging_finder.locking import atomic_write, file_lock

VERSION = "0.1"
CONTACT_ENV = "LODGING_FINDER_CONTACT"
CACHE_ENV = "LODGING_FINDER_CACHE"
DAY = 86_400.0

# Seconds a cached response stays valid; None means never reused
LIFETIMES: dict[str, float | None] = {
    "overpass": 90 * DAY,
    "ways": 90 * DAY,
    "osrm": 90 * DAY,
    "nominatim": 365 * DAY,
    "photon": 365 * DAY,
    "elevation": 30 * DAY,
    "climate": 30 * DAY,
    "photo": 30 * DAY,
    "page": None,
    "price": None,
    "availability": None,
}

MAX_ATTEMPTS = 6
BACKOFF_SECONDS = 10.0
TRANSIENT_STATUSES = (429, 502, 503, 504)
CHALLENGE_MARKERS = (
    "captcha",
    "cf-chl",
    "just a moment",
    "verify you are human",
    "unusual traffic",
    "access denied",
    "are you a robot",
    "px-captcha",
)
DEFAULT_GAP_SECONDS = 3.0
MAX_IMAGE_BYTES = 15_000_000
IMAGE_GAP_SECONDS = 1.0


class NetError(RuntimeError):
    """A request could not be completed."""


class HostUnresolvable(NetError):
    """The host did not resolve; no further requests should be made."""


class RateLimited(NetError):
    """The service refused to serve more requests for now."""


class ChallengeDetected(NetError):
    """A site answered with a bot challenge page."""


@dataclass(frozen=True)
class Service:
    """A remote service and how to treat it.

    ``mirrors`` are base URLs tried in rotation. ``gap`` is the minimum seconds
    between requests to one host. ``backoff`` services retry after a transient
    failure on the next mirror; others stop.
    """

    name: str
    mirrors: tuple[str, ...]
    gap: float
    backoff: bool = True


SERVICES = {
    service.name: service
    for service in (
        Service(
            "overpass",
            (
                "https://overpass-api.de/api/interpreter",
                "https://overpass.kumi.systems/api/interpreter",
                "https://overpass.private.coffee/api/interpreter",
            ),
            gap=1.05,
        ),
        Service("nominatim", ("https://nominatim.openstreetmap.org/search",), gap=1.1),
        Service("photon", ("https://photon.komoot.io/api/",), gap=0.6),
        Service("osrm", ("https://router.project-osrm.org",), gap=1.05),
        Service("routed-foot", ("https://routing.openstreetmap.de/routed-foot",), gap=1.05),
        Service("routed-bike", ("https://routing.openstreetmap.de/routed-bike",), gap=1.05),
        Service("elevation", ("https://api.open-meteo.com/v1/elevation",), gap=0.3),
        Service("climate", ("https://archive-api.open-meteo.com/v1/archive",), gap=0.5),
    )
}


@dataclass(frozen=True)
class Request:
    """One HTTP request handed to the transport."""

    url: str
    user_agent: str
    data: str | None = None
    timeout: int = 90


@dataclass(frozen=True)
class RawResponse:
    """What a transport returns."""

    status: int
    body: bytes


Transport = Callable[[Request], RawResponse]


@dataclass(frozen=True)
class Response:
    """A fetched response, from the network or the cache."""

    url: str
    status: int
    body: str
    fetched_at: float
    from_cache: bool
    cache_path: Path | None = None

    def json(self) -> Any:
        """Decode the body as JSON, raising ``NetError`` when it is not."""
        try:
            return json.loads(self.body)
        except json.JSONDecodeError as err:
            raise NetError(f"{urlsplit(self.url).netloc} did not return JSON") from err


def user_agent() -> str:
    """Return the honest user agent, naming the tool and a contact.

    Returns
    -------
    str
        ``lodging-finder/<version> (+<contact>)``. The contact is read from the
        ``LODGING_FINDER_CONTACT`` environment variable, which should hold an
        email address or a URL; map services' usage policies ask for one.
    """
    contact = os.environ.get(CONTACT_ENV, "").strip() or "set LODGING_FINDER_CONTACT"
    return f"lodging-finder/{VERSION} (+{contact})"


def default_cache_dir() -> Path:
    """Return the user-level cache folder shared across trips."""
    override = os.environ.get(CACHE_ENV)
    if override:
        return Path(override).expanduser()
    if os.name == "nt":
        base = os.environ.get("LOCALAPPDATA")
        return (Path(base) if base else Path.home() / ".cache") / "lodging-finder"
    base = os.environ.get("XDG_CACHE_HOME")
    return (Path(base) if base else Path.home() / ".cache") / "lodging-finder"


def curl_transport(request: Request) -> RawResponse:
    """Send a request with curl.

    Parameters
    ----------
    request : Request
        The request to send.

    Returns
    -------
    RawResponse
        Status and body.

    Raises
    ------
    HostUnresolvable
        If curl cannot resolve the host (exit status 6).
    NetError
        For any other curl failure.
    """
    command = [
        "curl",
        "-s",
        "-L",
        "--max-time",
        str(request.timeout),
        "-A",
        request.user_agent,
        "-w",
        "\n%{http_code}",
    ]
    if request.data is not None:
        command += ["--data-urlencode", f"data={request.data}"]
    command.append(request.url)
    result = subprocess.run(command, capture_output=True, check=False)
    host = urlsplit(request.url).netloc
    if result.returncode == 6:
        raise HostUnresolvable(
            f"could not resolve {host}; check the network or DNS before continuing, "
            "and make no further requests until it resolves"
        )
    if result.returncode != 0:
        raise NetError(f"curl failed for {host} with exit status {result.returncode}")
    body, _, status = result.stdout.rpartition(b"\n")
    try:
        return RawResponse(int(status), body)
    except ValueError as err:
        raise NetError(f"curl returned no status for {host}") from err


class Cache:
    """A folder of cached responses, one file per request."""

    def __init__(self, root: Path) -> None:
        self.root = root

    def path(self, kind: str, key: str) -> Path:
        """Return the file that holds a request's cached response."""
        digest = hashlib.sha256(key.encode()).hexdigest()
        return self.root / kind / digest[:2] / f"{digest}.json"

    def get(self, kind: str, key: str, now: float) -> tuple[dict[str, Any], Path] | None:
        """Return a still-valid cached entry and its path, or None."""
        lifetime = LIFETIMES.get(kind)
        path = self.path(kind, key)
        if lifetime is None or not path.is_file():
            return None
        try:
            entry = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None
        if now - float(entry.get("fetched_at", 0)) > lifetime:
            return None
        return entry, path

    def put(self, kind: str, key: str, response: Response) -> Path:
        """Write a response atomically and return its path."""
        path = self.path(kind, key)
        entry = {
            "key": key,
            "url": response.url,
            "status": response.status,
            "fetched_at": response.fetched_at,
            "body": response.body,
        }
        atomic_write(path, json.dumps(entry))
        return path


class Pacer:
    """Reserve request slots per host across processes."""

    def __init__(
        self,
        root: Path,
        sleep: Callable[[float], None] = time.sleep,
        now: Callable[[], float] = time.time,
    ) -> None:
        self.root = root
        self._sleep = sleep
        self._now = now

    def wait(self, host: str, gap: float) -> None:
        """Block until this process's slot for ``host`` arrives.

        The slot is reserved under a file lock, so processes started together
        queue one gap apart instead of all firing at once.
        """
        state_path = self.root / "pacing.json"
        with file_lock(self.root / "pacing.lock"):
            try:
                state = json.loads(state_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                state = {}
            now = self._now()
            slot = max(now, float(state.get(host, 0.0)) + gap)
            state[host] = slot
            atomic_write(state_path, json.dumps(state))
        delay = slot - self._now()
        if delay > 0:
            self._sleep(delay)


def looks_like_challenge(status: int, body: str) -> bool:
    """Return whether a response is a bot challenge or an access block.

    Parameters
    ----------
    status : int
        HTTP status.
    body : str
        Response text.

    Returns
    -------
    bool
        True for a 403 or 429, or a page carrying a known challenge marker.
    """
    lowered = body[:20_000].lower()
    if status in (403, 429):
        return True
    return any(marker in lowered for marker in CHALLENGE_MARKERS)


def _overpass_overloaded(body: str) -> bool:
    head = body[:2_000].lower()
    return "rate_limited" in head or "runtime error" in head or "too many requests" in head


class Fetcher:
    """Cached, paced fetching for map services and booking sites."""

    def __init__(
        self,
        cache: Cache | None = None,
        transport: Transport = curl_transport,
        sleep: Callable[[float], None] = time.sleep,
        now: Callable[[], float] = time.time,
        agent: str | None = None,
    ) -> None:
        self.cache = cache or Cache(default_cache_dir())
        self._transport = transport
        self._sleep = sleep
        self._now = now
        self._agent = agent
        self._pacer = Pacer(self.cache.root, sleep, now)

    @property
    def agent(self) -> str:
        """User agent sent with every request."""
        return self._agent or user_agent()

    def _send(self, url: str, gap: float, data: str | None) -> RawResponse:
        self._pacer.wait(urlsplit(url).netloc, gap)
        return self._transport(Request(url, self.agent, data))

    def service(
        self,
        name: str,
        *,
        params: Mapping[str, Any] | None = None,
        data: str | None = None,
        path: str = "",
        kind: str | None = None,
    ) -> Response:
        """Request a map or data service, rotating mirrors on overload.

        Parameters
        ----------
        name : str
            A key of `SERVICES`.
        params : mapping, optional
            Query parameters, sorted into the cache key.
        data : str, optional
            Form field ``data`` sent with POST, as Overpass expects.
        path : str, optional
            Appended to the mirror's base URL.
        kind : str, optional
            Cache kind; defaults to the service name.

        Returns
        -------
        Response
            A successful response, from the cache when still valid.

        Raises
        ------
        RateLimited
            If every attempt on every mirror met an overload response, a server
            error, or a timeout.
        HostUnresolvable
            If a host does not resolve.
        NetError
            For other failures, including a non-success status that is not transient.
        """
        service = SERVICES[name]
        kind = kind or name
        query = urlencode(sorted((params or {}).items()))
        key = f"{name}|{path}|{query}|{data or ''}"
        cached = self.cache.get(kind, key, self._now())
        if cached is not None:
            entry, cache_path = cached
            return Response(
                entry["url"], entry["status"], entry["body"], entry["fetched_at"], True, cache_path
            )

        last = ""
        rotates = len(service.mirrors) > 1
        for attempt in range(MAX_ATTEMPTS):
            base = service.mirrors[attempt % len(service.mirrors)]
            url = f"{base}{path}" + (f"?{query}" if query else "")

            # Skip to the next mirror when a mirrored service times out or fails server-side
            try:
                raw = self._send(url, service.gap, data)
            except HostUnresolvable:
                raise
            except NetError as error:
                if not (service.backoff and rotates):
                    raise
                last = f"{urlsplit(url).netloc}: {error}"
                self._sleep(BACKOFF_SECONDS * (attempt + 1))
                continue
            body = raw.body.decode("utf-8", errors="replace")
            overloaded = (
                raw.status in TRANSIENT_STATUSES
                or (rotates and raw.status >= 500)
                or (name == "overpass" and raw.status == 200 and _overpass_overloaded(body))
            )
            if not overloaded and 200 <= raw.status < 300:
                response = Response(url, raw.status, body, self._now(), False)
                return Response(
                    url,
                    raw.status,
                    body,
                    response.fetched_at,
                    False,
                    self.cache.put(kind, key, response),
                )
            last = f"{urlsplit(url).netloc} answered {raw.status}"
            if not overloaded:
                raise NetError(last)
            if not service.backoff:
                break
            self._sleep(BACKOFF_SECONDS * (attempt + 1))
        raise RateLimited(
            f"{name} is overloaded ({last}); wait and rerun, the cache keeps earlier results"
        )

    def fetch_bytes(self, url: str, kind: str = "photo") -> bytes:
        """Fetch a binary file such as a photo through the cache.

        Parameters
        ----------
        url : str
            File URL.
        kind : str, optional
            Cache kind; ``photo`` keeps files for 30 days.

        Returns
        -------
        bytes
            The file contents.

        Raises
        ------
        NetError
            If the server answers with a non-success status or a file over 15 MB.
        """
        key = f"bytes|{url}"
        lifetime = LIFETIMES.get(kind)
        path = self.cache.path(kind, key)
        if lifetime is not None and path.is_file():
            try:
                entry = json.loads(path.read_text(encoding="utf-8"))
                if self._now() - float(entry["fetched_at"]) <= lifetime:
                    return base64.b64decode(entry["body_b64"])
            except (OSError, ValueError, KeyError):
                pass
        raw = self._send(url, IMAGE_GAP_SECONDS, None)
        host = urlsplit(url).netloc
        if not 200 <= raw.status < 300:
            raise NetError(f"{host} answered {raw.status} for the file")
        if len(raw.body) > MAX_IMAGE_BYTES:
            raise NetError(f"{host} file is larger than {MAX_IMAGE_BYTES // 1_000_000} MB")
        entry = {
            "key": key,
            "url": url,
            "status": raw.status,
            "fetched_at": self._now(),
            "body_b64": base64.b64encode(raw.body).decode(),
        }
        atomic_write(path, json.dumps(entry))
        return raw.body

    def page(self, url: str, kind: str = "page") -> Response:
        """Fetch a booking or listing page, stopping on limits and challenges.

        Parameters
        ----------
        url : str
            Page URL.
        kind : str, optional
            Cache kind; ``page`` is never reused but is kept for evidence copies.

        Returns
        -------
        Response
            The page, written to the cache.

        Raises
        ------
        ChallengeDetected
            If the site answers with a challenge or access block; use the
            visible browser.
        RateLimited
            If the site answers 429.
        HostUnresolvable
            If the host does not resolve.
        """
        host = urlsplit(url).netloc
        raw = self._send(url, DEFAULT_GAP_SECONDS, None)
        body = raw.body.decode("utf-8", errors="replace")
        if raw.status == 429:
            raise RateLimited(f"{host} is rate limiting; stop and retry much later")
        if looks_like_challenge(raw.status, body):
            raise ChallengeDetected(
                f"{host} served a challenge or block page; use the visible browser"
            )
        response = Response(url, raw.status, body, self._now(), False)
        path = self.cache.put(kind, f"{url}|{response.fetched_at}", response)
        return Response(url, raw.status, body, response.fetched_at, False, path)


def copy_evidence(response: Response, folder: Path, name: str) -> Path:
    """Copy a cached page into a trip folder as evidence.

    Parameters
    ----------
    response : Response
        A response with a cache path.
    folder : path-like
        Destination folder, such as the trip's ``raw`` folder.
    name : str
        File stem to use.

    Returns
    -------
    Path
        The copied file, a JSON document with the URL, time, status, and body.

    Raises
    ------
    NetError
        If the response was not cached.
    """
    if response.cache_path is None:
        raise NetError("response has no cache file to copy")
    target = folder / f"{name}.json"
    atomic_write(target, response.cache_path.read_text(encoding="utf-8"))
    return target
