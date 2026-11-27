"""Find listing photos and resize them for the report.

Photo URLs come from a page's ``og:image`` and ``twitter:image`` tags, then its
gallery images. A photo shared by several listings is a site or destination
image and is dropped. Resizing uses Pillow, and a strip of photos is fitted into
a size budget so the report stays one self-contained file.
"""

import base64
import html
import importlib.util
import io
import re
from collections.abc import Mapping, Sequence

META = re.compile(
    r'<meta[^>]+(?:property|name)=["\'](?:og:image(?::secure_url)?|twitter:image)["\']'
    r'[^>]*content=["\']([^"\']+)["\']'
    r'|<meta[^>]+content=["\']([^"\']+)["\'][^>]*(?:property|name)=["\'](?:og:image|twitter:image)["\']',
    re.IGNORECASE,
)
GALLERY = re.compile(
    r'<img[^>]+src=["\'](https://[^"\']+?\.(?:jpe?g|webp)(?:\?[^"\']*)?)["\']', re.IGNORECASE
)
SRCSET = re.compile(r'<img[^>]+srcset=["\']\s*(https://[^\s"\',]+)', re.IGNORECASE)
SKIP = re.compile(
    r"logo|icon|sprite|placeholder|avatar|badge|og-preview|/place/|\.svg", re.IGNORECASE
)
SHARED_BY = 2

# Size and quality steps tried in order until a strip fits its budget
STEPS = ((720, 55), (640, 50), (560, 45), (480, 40), (400, 35), (320, 30))


class PillowMissing(RuntimeError):
    """Pillow is not installed; photos are shown at their source URLs instead."""


def pillow_available() -> bool:
    """Return whether Pillow can be imported."""
    return importlib.util.find_spec("PIL") is not None


def photo_urls(page: str) -> list[str]:
    """Return a page's candidate photo URLs, best first.

    Parameters
    ----------
    page : str
        Page HTML.

    Returns
    -------
    list of str
        Social-card images first, then gallery images, without duplicates and
        without logos, icons, and placeholders.
    """
    found: list[str] = []

    def add(url: str) -> None:
        cleaned = html.unescape(url)
        if cleaned.startswith("http") and not SKIP.search(cleaned) and cleaned not in found:
            found.append(cleaned)

    for match in META.finditer(page):
        add(match.group(1) or match.group(2) or "")
    for pattern in (GALLERY, SRCSET):
        for url in pattern.findall(page):
            add(url)
    return found


def drop_shared(
    urls_by_slug: Mapping[str, Sequence[str]], threshold: int = SHARED_BY
) -> dict[str, list[str]]:
    """Remove photos that several listings share.

    Parameters
    ----------
    urls_by_slug : mapping
        Listing slug to its photo URLs.
    threshold : int, optional
        Number of listings that makes a URL shared. Defaults to 2.

    Returns
    -------
    dict
        The same mapping without URLs used by ``threshold`` or more listings.
    """
    counts: dict[str, int] = {}
    for urls in urls_by_slug.values():
        for url in set(urls):
            counts[url] = counts.get(url, 0) + 1
    return {
        slug: [url for url in urls if counts[url] < threshold]
        for slug, urls in urls_by_slug.items()
    }


def resize_jpeg(data: bytes, max_side: int = 720, quality: int = 55) -> bytes:
    """Resize an image so its longer side is at most ``max_side`` and save it as JPEG.

    Parameters
    ----------
    data : bytes
        Source image in any format Pillow reads.
    max_side : int, optional
        Longest side in pixels. Defaults to 720.
    quality : int, optional
        JPEG quality. Defaults to 55.

    Returns
    -------
    bytes
        JPEG bytes. Images already smaller are not enlarged.

    Raises
    ------
    PillowMissing
        If Pillow is not installed.
    """
    try:
        from PIL import Image
    except ImportError as err:
        raise PillowMissing("Pillow is not installed; install the lodging extra") from err
    image = Image.open(io.BytesIO(data)).convert("RGB")
    image.thumbnail((max_side, max_side))
    buffer = io.BytesIO()
    image.save(buffer, format="JPEG", quality=quality, optimize=True)
    return buffer.getvalue()


def fit_strip(images: Sequence[bytes], count: int, budget_bytes: int) -> list[bytes]:
    """Resize up to ``count`` photos so together they fit a byte budget.

    Parameters
    ----------
    images : sequence of bytes
        Source images, best first.
    count : int
        Photos wanted.
    budget_bytes : int
        Largest total size in bytes.

    Returns
    -------
    list of bytes
        JPEGs at the largest size step whose total fits the budget; the smallest
        step when none does.
    """
    chosen = list(images[:count])
    result: list[bytes] = []
    for max_side, quality in STEPS:
        result = [resize_jpeg(data, max_side, quality) for data in chosen]
        if sum(len(item) for item in result) <= budget_bytes:
            break
    return result


def data_uri(jpeg: bytes) -> str:
    """Return a JPEG as a ``data:`` URI for embedding in the report."""
    return "data:image/jpeg;base64," + base64.b64encode(jpeg).decode()
