"""Rules kept per booking platform: which need the visible browser, and what they hide."""

from dataclasses import dataclass
from urllib.parse import urlsplit


@dataclass(frozen=True)
class Platform:
    """What the engine knows about one booking platform.

    ``browser`` means plain fetches are blocked, so a visible-browser pass is
    needed. ``photos`` is False when the platform's photo hosts refuse
    automated downloads. ``taxes_at_checkout`` means taxes appear only on the
    checkout page.
    """

    host: str
    browser: bool = False
    photos: bool = True
    taxes_at_checkout: bool = False


PLATFORMS = {
    platform.host: platform
    for platform in (
        Platform("vrbo.com", browser=True, photos=False),
        Platform("expedia.com", browser=True, photos=False),
        Platform("travelocity.com", browser=True, photos=False),
        Platform("airbnb.com", taxes_at_checkout=True),
        Platform("booking.com", browser=True),
    )
}


def platform_for(url: str) -> Platform | None:
    """Return the platform a URL belongs to, matching on host suffix.

    Parameters
    ----------
    url : str
        A listing or search URL.

    Returns
    -------
    Platform or None
        None when the host is not a known platform.
    """
    host = urlsplit(url).netloc.lower().split(":")[0]
    for known, platform in PLATFORMS.items():
        if host == known or host.endswith("." + known):
            return platform
    return None
