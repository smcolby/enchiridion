"""Apply arrival-day, minimum-stay, and date-availability rules to the trip dates."""

from dataclasses import dataclass

from lodging_finder.records import STRONG_METHODS, Listing
from lodging_finder.spec import Spec


@dataclass(frozen=True)
class AvailabilityCheck:
    """Whether a listing can host the trip dates.

    ``state`` is ``open`` when the dates were seen available by a strong method
    and no rule is broken, ``unverified`` when nothing rules the dates out but
    nothing confirms them, and ``closed`` when the dates or a rule fail.
    """

    state: str
    reasons: tuple[str, ...]
    month_minimum: bool = False

    @property
    def passes(self) -> bool:
        """Whether the listing stays in the running."""
        return self.state != "closed"


def check_availability(listing: Listing, spec: Spec) -> AvailabilityCheck:
    """Check a listing against the trip's dates and stay rules.

    Parameters
    ----------
    listing : Listing
        The listing, with patches applied.
    spec : Spec
        The trip spec.

    Returns
    -------
    AvailabilityCheck
        The state and every reason behind it.
    """
    trip = spec.trip
    closed: list[str] = []
    notes: list[str] = []
    month_minimum = False

    # Date availability as seen on the channel
    seen = listing.availability
    if seen is None:
        notes.append("no availability was recorded")
        state_from_seen = "unverified"
    elif seen.status == "unavailable":
        closed.append("the trip dates are unavailable")
        state_from_seen = "closed"
    elif seen.status == "partial":
        closed.append("only some of the trip nights are open")
        state_from_seen = "closed"
    elif seen.status == "unverified":
        notes.append("availability is unverified")
        state_from_seen = "unverified"
    elif seen.method in STRONG_METHODS:
        state_from_seen = "open"
    else:
        notes.append(f"availability comes from {seen.method.replace('_', ' ')} only")
        state_from_seen = "unverified"

    # Changeover days
    if trip.check_arrival_day:
        if listing.arrival_days and trip.arrival_weekday not in listing.arrival_days:
            allowed = ", ".join(listing.arrival_days)
            closed.append(f"arrivals only on {allowed}; the trip arrives on {trip.arrival_weekday}")
        departure_weekday = trip.departure_weekday
        if listing.departure_days and departure_weekday not in listing.departure_days:
            allowed = ", ".join(listing.departure_days)
            closed.append(f"departures only on {allowed}; the trip departs on {departure_weekday}")

    # Minimum and maximum stay
    if listing.min_stay_nights is not None and listing.min_stay_nights > trip.nights:
        if trip.month_booking_ok:
            month_minimum = True
            notes.append(
                f"minimum stay is {listing.min_stay_nights} nights, so the booking is longer "
                f"than the trip's {trip.nights}"
            )
        else:
            closed.append(
                f"minimum stay is {listing.min_stay_nights} nights; the trip is {trip.nights}"
            )
    if listing.max_stay_nights is not None and listing.max_stay_nights < trip.nights:
        closed.append(
            f"maximum stay is {listing.max_stay_nights} nights; the trip is {trip.nights}"
        )

    if closed or state_from_seen == "closed":
        return AvailabilityCheck("closed", tuple(closed), month_minimum)
    return AvailabilityCheck(state_from_seen, tuple(notes), month_minimum)
