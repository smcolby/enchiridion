"""The interface for dated quotes: ``quote(url, dates, guests)``.

Booking-engine adapters (agency systems with their own rate pages and quote
APIs) are added when a trip needs them. An adapter is a function registered for
a host suffix. With no adapter, a quote comes from the page itself through the
visible browser pass, entering only the trip dates and guest counts.
"""

import datetime as dt
from collections.abc import Callable
from dataclasses import dataclass
from urllib.parse import urlsplit

from lodging_finder.records import Quote

QuoteFunction = Callable[["QuoteRequest"], Quote | None]


@dataclass(frozen=True)
class QuoteRequest:
    """What an adapter needs to price a listing."""

    url: str
    arrival: dt.date
    departure: dt.date
    adults: int
    children: int = 0
    infants: int = 0


_ADAPTERS: dict[str, QuoteFunction] = {}


def register_adapter(host_suffix: str, adapter: QuoteFunction) -> None:
    """Register a quote adapter for a host and its subdomains.

    Parameters
    ----------
    host_suffix : str
        Host such as ``bookings.example.com``.
    adapter : callable
        Takes a `QuoteRequest` and returns a `Quote`, or None when it cannot
        price the listing.
    """
    _ADAPTERS[host_suffix.lower()] = adapter


def clear_adapters() -> None:
    """Remove every registered adapter."""
    _ADAPTERS.clear()


def adapter_for(url: str) -> QuoteFunction | None:
    """Return the adapter registered for a URL's host, or None."""
    host = (urlsplit(url).hostname or "").lower()
    for suffix, adapter in _ADAPTERS.items():
        if host == suffix or host.endswith("." + suffix):
            return adapter
    return None


def quote(
    url: str,
    arrival: dt.date,
    departure: dt.date,
    adults: int,
    children: int = 0,
    infants: int = 0,
) -> Quote | None:
    """Ask the registered adapter for a dated quote.

    Parameters
    ----------
    url : str
        Listing URL.
    arrival, departure : date
        Trip dates.
    adults, children, infants : int
        Guest counts.

    Returns
    -------
    Quote or None
        None when no adapter covers the host or the adapter could not price it;
        read the page through the browser pass instead.
    """
    adapter = adapter_for(url)
    if adapter is None:
        return None
    return adapter(QuoteRequest(url, arrival, departure, adults, children, infants))
