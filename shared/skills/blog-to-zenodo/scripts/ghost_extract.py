"""Extract a Ghost-hosted blog post into a Zenodo-ready folder of Markdown plus images."""

from __future__ import annotations

import argparse
import html
import json
import re
import subprocess
import sys
import urllib.parse
from pathlib import Path
from typing import Any

BODY_START = '<section class="gh-content gh-canvas is-body">'
BODY_END = '<section class="gh-container'
BODY_OPEN_RE = re.compile(
    r'<(section|div)\b[^>]*\bclass="[^"]*\b(?:gh-content|post-content)\b[^"]*"[^>]*>',
    re.IGNORECASE,
)
CARD_START = "<!--kg-card-begin: html-->"
CARD_END = "<!--kg-card-end: html-->"
PLOT_ID = re.compile(r'Plotly\.newPlot\(\s*["\']([^"\']+)["\']\s*,')
IMAGE_CARD_RE = re.compile(
    r'<figure\b[^>]*\bclass="[^"]*\bkg-image-card\b[^"]*"[^>]*>(.*?)</figure>',
    re.IGNORECASE | re.DOTALL,
)
IMG_SRC_RE = re.compile(r'<img\b[^>]*\bsrc=["\']([^"\']+)["\']', re.IGNORECASE)
HTML_CAPTION_RE = re.compile(
    r"(?:<(?:strong|b)>(?:Figure|Fig\.)\s*\d+\.[^<]*|<figcaption[^>]*>.*?</figcaption>)",
    re.IGNORECASE | re.DOTALL,
)
MD_CAPTION_LINE_RE = re.compile(
    r"^(?:\*\*|\*)(?:Figure|Fig\.)\s*\d+[.:][^\n]*",
    re.MULTILINE,
)
MD_CAPTION_SPLIT_RE = re.compile(
    r"(?=^(?:\*\*|\*)(?:Figure|Fig\.)\s*\d+[.:])",
    re.MULTILINE,
)
IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".svg"}
SNAPSHOT_NOTE = (
    "> Figures here are static snapshots of interactive Plotly figures. Hover, "
    "pan, and zoom live on the posted page, and the underlying plots are built "
    "by the repo's figure scripts."
)


def _validate_http_url(url: str) -> str:
    """Ensure a URL uses http or https before passing it to curl."""
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ValueError(f"unsupported URL (expected http or https): {url!r}")
    return url


def _url_image_ext(url: str, default: str = ".jpg") -> str:
    """Return the normalized image suffix from a URL path, or default if absent."""
    suffix = Path(urllib.parse.urlparse(url).path).suffix.lower()
    if suffix == ".jpeg":
        return ".jpg"
    if suffix in IMAGE_EXTS:
        return suffix
    return default


def fetch_html(url: str) -> str:
    """Fetch the live post HTML with curl.

    Parameters
    ----------
    url : str
        HTTP or HTTPS URL of the live post.

    Returns
    -------
    str
        Raw HTML response body.
    """
    safe_url = _validate_http_url(url)
    result = subprocess.run(
        ["curl", "-s", "-S", "-f", "-L", "--", safe_url],
        capture_output=True,
        text=True,
        check=True,
    )
    return result.stdout


def page_meta(page_html: str) -> dict[str, str]:
    """Pull title, publish date, summary, author line, DOI line, and hero URL from meta tags.

    Parameters
    ----------
    page_html : str
        Full HTML document of the Ghost post.

    Returns
    -------
    dict of str to str
        Extracted metadata fields; absent fields are empty strings.
    """
    title = _meta(page_html, "og:title") or _title_tag(page_html)
    published = _meta(page_html, "article:published_time")
    summary = _meta(page_html, "og:description") or _meta_by_name(page_html, "description")
    hero = _meta(page_html, "og:image")
    authors, doi = "", ""
    body = body_slice(page_html)
    m = re.search(r"<strong>Authors?:</strong>\s*(.*?)(?:<br|</p>)", body, re.IGNORECASE | re.S)
    if m:
        authors = _clean(m.group(1))
    m = re.search(r"<strong>DOI:</strong>\s*(.*?)(?:<br|</p>)", body, re.IGNORECASE | re.S)
    if m:
        doi = _clean(m.group(1))
    return {
        "title": title,
        "published": published,
        "summary": summary,
        "authors": authors,
        "doi": doi,
        "hero": hero_original(hero),
    }


def _meta(page: str, prop: str) -> str:
    """Read one Open Graph meta content value by property, regardless of attribute order."""
    patterns = (
        rf'<meta\b[^>]*\bproperty=["\']{re.escape(prop)}["\'][^>]*\bcontent=["\']([^"\']*)["\']',
        rf'<meta\b[^>]*\bcontent=["\']([^"\']*)["\'][^>]*\bproperty=["\']{re.escape(prop)}["\']',
    )
    for pattern in patterns:
        m = re.search(pattern, page, re.IGNORECASE)
        if m:
            return html.unescape(m.group(1))
    return ""


def _meta_by_name(page: str, attr_name: str) -> str:
    """Read one meta content value by name attribute, regardless of attribute order."""
    patterns = (
        rf'<meta\b[^>]*\bname=["\']{re.escape(attr_name)}["\'][^>]*\bcontent=["\']([^"\']*)["\']',
        rf'<meta\b[^>]*\bcontent=["\']([^"\']*)["\'][^>]*\bname=["\']{re.escape(attr_name)}["\']',
    )
    for pattern in patterns:
        m = re.search(pattern, page, re.IGNORECASE)
        if m:
            return html.unescape(m.group(1))
    return ""


def _title_tag(page: str) -> str:
    """Read the document <title> text as a fallback when og:title is absent."""
    m = re.search(r"<title[^>]*>(.*?)</title>", page, re.IGNORECASE | re.S)
    return html.unescape(_clean(m.group(1))) if m else ""


def _clean(fragment: str) -> str:
    """Flatten an HTML fragment to single-line text."""
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", fragment)).strip()


def hero_original(url: str) -> str:
    """Strip a Ghost size variant to the original image URL."""
    return re.sub(r"/size/w\d+/", "/", url)


def _balanced_element(page_html: str, start: int, tag: str) -> str | None:
    """Return the HTML slice of a balanced tag starting at start, or None if unclosed."""
    tag_re = re.compile(rf"<(/?){re.escape(tag)}\b[^>]*>", re.IGNORECASE)
    depth = 0
    for m in tag_re.finditer(page_html, start):
        if m.group(1):
            depth -= 1
            if depth == 0:
                return page_html[start : m.end()]
        else:
            depth += 1
    return None


def body_slice(page_html: str) -> str:
    """Extract the post body from Ghost HTML across standard and custom themes.

    Parameters
    ----------
    page_html : str
        Full HTML document.

    Returns
    -------
    str
        HTML slice covering the post body.

    Raises
    ------
    ValueError
        If no Ghost content section can be located.
    """
    start = page_html.find(BODY_START)
    if start >= 0:
        end = page_html.find(BODY_END, start)
        if end >= 0:
            return page_html[start:end]

    match = BODY_OPEN_RE.search(page_html)
    if match is not None:
        tag = match.group(1)
        balanced = _balanced_element(page_html, match.start(), tag)
        if balanced is not None:
            return balanced
        return page_html[match.start() :]

    raise ValueError("post body section not found, the page is not a Ghost post")


def extract_plots(body: str) -> list[dict[str, Any]]:
    """Decode each Plotly.newPlot call's data and layout in page order.

    Parameters
    ----------
    body : str
        HTML slice of the post body.

    Returns
    -------
    list of dict
        Each item contains ``id``, ``data``, and ``layout`` keys.
    """
    plots: list[dict[str, Any]] = []
    decoder = json.JSONDecoder()
    for m in PLOT_ID.finditer(body):
        rest = body[m.end() :].lstrip()
        data, pos = decoder.raw_decode(rest)
        layout, _ = decoder.raw_decode(rest[pos:].lstrip().lstrip(", ").lstrip())
        plots.append({"id": m.group(1), "data": data, "layout": layout})
    return plots


def extract_figures(body: str) -> list[dict[str, Any]]:
    """Extract Plotly embeds and static Ghost image cards in document reading order.

    Parameters
    ----------
    body : str
        HTML slice of the post body.

    Returns
    -------
    list of dict
        Ordered list of figure records. Each record has ``kind`` equal to
        ``"plotly"`` (with ``id``, ``data``, ``layout``) or ``"image"`` (with
        ``url`` and ``figcaption``).
    """
    items: list[tuple[int, dict[str, Any]]] = []
    decoder = json.JSONDecoder()
    for m in PLOT_ID.finditer(body):
        rest = body[m.end() :].lstrip()
        data, pos = decoder.raw_decode(rest)
        layout, _ = decoder.raw_decode(rest[pos:].lstrip().lstrip(", ").lstrip())
        items.append(
            (m.start(), {"kind": "plotly", "id": m.group(1), "data": data, "layout": layout})
        )

    for m in IMAGE_CARD_RE.finditer(body):
        card_html = m.group(1)
        img_match = IMG_SRC_RE.search(card_html)
        if img_match is None:
            continue
        cap_match = re.search(
            r"<figcaption[^>]*>(.*?)</figcaption>", card_html, re.IGNORECASE | re.DOTALL
        )
        figcaption = _clean(cap_match.group(1)) if cap_match else ""
        items.append(
            (
                m.start(),
                {
                    "kind": "image",
                    "url": hero_original(html.unescape(img_match.group(1))),
                    "figcaption": figcaption,
                },
            )
        )

    items.sort(key=lambda pair: pair[0])
    return [item for _, item in items]


def render_plot(plot: dict[str, Any], out: Path, width: int = 1100) -> None:
    """Render one Plotly figure to a static PNG with kaleido."""
    import plotly.graph_objs as go

    fig = go.Figure(data=plot["data"], layout=plot["layout"])
    fig.write_image(str(out), format="png", width=width, scale=2)


def figure_name(index: int, caption: str, ext: str = ".png") -> str:
    """Build ``NN-figM-slug<ext>`` from reading order, figure number, and caption words.

    Parameters
    ----------
    index : int
        Zero-based reading-order index of the figure.
    caption : str
        Figure caption text, typically starting with ``Figure M.``.
    ext : str, optional
        Output file extension including leading dot (default ``".png"``).

    Returns
    -------
    str
        Normalized filename for the figure asset.
    """
    num_match = re.search(r"(?:Figure|Fig\.)\s*(\d+)", caption, re.IGNORECASE)
    number = int(num_match.group(1)) if num_match else index + 1
    remainder = caption[num_match.end() :] if num_match else caption
    remainder = remainder.lstrip(".: ")
    slug_words = [
        cleaned
        for word in remainder.split()[:6]
        if (cleaned := re.sub(r"[^a-z0-9]", "", word.lower()))
    ][:4]
    slug = "-".join(slug_words) or "figure"
    suffix = ext if ext.startswith(".") else f".{ext}"
    return f"{index + 1:02d}-fig{number}-{slug}{suffix}"


def download_hero(hero_url: str, out: Path) -> None:
    """Save a remote image asset at its original size."""
    safe_url = _validate_http_url(hero_url)
    subprocess.run(["curl", "-s", "-S", "-f", "-L", "--", safe_url, "-o", str(out)], check=True)


def insert_figures(
    markdown: str,
    names: list[str],
    captions: list[str],
    include_snapshot_note: bool = True,
) -> str:
    """Place each image line and optional Plotly snapshot note before its caption paragraph.

    Parameters
    ----------
    markdown : str
        Post Markdown body containing figure captions.
    names : list of str
        Asset filenames in reading order.
    captions : list of str
        Alt-text caption strings aligned with ``names``.
    include_snapshot_note : bool, optional
        When True (default), insert ``SNAPSHOT_NOTE`` below the first figure.

    Returns
    -------
    str
        Markdown with image references inserted before each caption.

    Raises
    ------
    ValueError
        If the number of figures does not match the number of caption slots.
    """
    if not names:
        return markdown
    parts = MD_CAPTION_SPLIT_RE.split(markdown)
    if len(parts) != len(names) + 1:
        raise ValueError(f"{len(names)} rendered figures, {len(parts) - 1} caption slots")
    out = parts[0]
    for i, part in enumerate(parts[1:], start=1):
        image = f"![{captions[i - 1].strip()}]({names[i - 1]})\n\n"
        if i == 1 and include_snapshot_note:
            image += f"{SNAPSHOT_NOTE}\n\n"
        out += image + part
    return out


def _extract_html_captions(body: str) -> list[str]:
    """Collect figure captions from strong/bold Figure prefixes or figcaption elements."""
    captions: list[str] = []
    for m in HTML_CAPTION_RE.finditer(body):
        text = _clean(m.group(0))
        if text:
            captions.append(text)
    return captions


def extract(post_url: str, out_dir: Path, source_md: Path | None, repo_url: str) -> dict[str, Any]:
    """Build the release folder (Markdown, figures, hero) and sibling manifest.

    Parameters
    ----------
    post_url : str
        Live Ghost post URL.
    out_dir : Path
        Destination folder for the extracted Markdown and image assets.
    source_md : Path or None
        Companion Markdown source file from a repository, or ``None`` to
        convert the live HTML with pandoc.
    repo_url : str
        Source repository URL recorded in the manifest (may be empty).

    Returns
    -------
    dict of str to Any
        Manifest metadata describing the extracted post and assets.

    Raises
    ------
    ValueError
        If the HTML is not a Ghost post or figure and caption counts disagree.
    """
    page_html = fetch_html(post_url)
    meta = page_meta(page_html)
    body = body_slice(page_html)
    figures = extract_figures(body)

    out_dir.mkdir(parents=True, exist_ok=True)

    captions = _extract_html_captions(body)
    if figures and len(figures) != len(captions):
        all_plotly = all(fig["kind"] == "plotly" for fig in figures)
        kind_label = "plot embeds" if all_plotly else "figures"
        raise ValueError(f"{len(figures)} {kind_label}, {len(captions)} figure captions")

    names: list[str] = []
    for index, (fig, cap) in enumerate(zip(figures, captions, strict=True)):
        if fig["kind"] == "plotly":
            asset_name = figure_name(index, cap, ext=".png")
            render_plot(fig, out_dir / asset_name)
        else:
            ext = _url_image_ext(fig["url"], default=".png")
            asset_name = figure_name(index, cap, ext=ext)
            download_hero(fig["url"], out_dir / asset_name)
        names.append(asset_name)

    if meta["hero"]:
        hero_ext = _url_image_ext(meta["hero"], default=".jpg")
        hero_stem = Path(urllib.parse.urlparse(meta["hero"]).path).stem.lower() or "image"
        hero_name = f"00-hero-{hero_stem}{hero_ext}"
        download_hero(meta["hero"], out_dir / hero_name)
        lead = f"![Featured: {meta['title']}]({hero_name})\n\n"
    else:
        hero_name, lead = "", ""

    if source_md is not None:
        markdown = source_md.read_text(encoding="utf-8")
        markdown = re.sub(r"^# .*\n+", "", markdown)
        markdown = re.sub(
            r"^\*\(paste .*? as an HTML card\)\*\n+",
            "",
            markdown,
            flags=re.MULTILINE,
        )
    else:
        markdown = pandoc_markdown(body)

    if names:
        caption_lines = [_clean(m.group(0)) for m in MD_CAPTION_LINE_RE.finditer(markdown)]
        if len(caption_lines) != len(names):
            raise ValueError(
                f"{len(names)} rendered figures, {len(caption_lines)} captions in the markdown"
            )
        has_plotly = any(fig["kind"] == "plotly" for fig in figures)
        markdown = insert_figures(markdown, names, caption_lines, include_snapshot_note=has_plotly)

    header_lines = [f"# {meta['title']}"]
    meta_lines: list[str] = []
    if meta["authors"]:
        meta_lines.append(f"**Authors:** {meta['authors']}")
    if meta["doi"]:
        meta_lines.append(f"**DOI:** {meta['doi']}")
    if meta_lines:
        header_lines.append("\n".join(meta_lines))
    header = "\n\n".join(header_lines) + "\n\n" + lead

    markdown_name = f"{out_dir.name}.md"
    (out_dir / markdown_name).write_text(header + markdown.lstrip(), encoding="utf-8")

    manifest: dict[str, Any] = {
        "post_url": post_url,
        "repo_url": repo_url,
        "title": meta["title"],
        "published": meta["published"],
        "summary": meta["summary"],
        "authors": meta["authors"],
        "doi_line": meta["doi"],
        "hero": hero_name,
        "figures": names,
        "markdown": markdown_name,
    }
    # Write the working manifest beside the release folder so the folder stays Markdown plus images
    manifest_path = out_dir.parent / f"{out_dir.name}.manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return manifest


def pandoc_markdown(body: str) -> str:
    """Convert a Ghost body HTML slice to GitHub-flavored Markdown via pandoc."""
    stripped = re.sub(r"<script[^>]*>.*?</script>", "", body, flags=re.IGNORECASE | re.S)
    stripped = re.sub(
        r"<!--kg-card-begin: html-->.*?<!--kg-card-end: html-->",
        "",
        stripped,
        flags=re.S,
    )
    fig_counter = 0

    def _replace_image_card(match: re.Match[str]) -> str:
        nonlocal fig_counter
        cap = re.search(r"<figcaption[^>]*>(.*?)</figcaption>", match.group(1), re.I | re.S)
        if cap is None:
            return ""
        text = _clean(cap.group(1))
        if not text:
            return ""
        fig_counter += 1
        if not re.match(r"^(?:Figure|Fig\.)\s*\d+[.:]", text, re.IGNORECASE):
            text = f"Figure {fig_counter}. {text}"
        return f"<p><strong>{html.escape(text)}</strong></p>"

    stripped = IMAGE_CARD_RE.sub(_replace_image_card, stripped)
    result = subprocess.run(
        ["pandoc", "-f", "html", "-t", "gfm-raw_html"],
        input=stripped,
        capture_output=True,
        text=True,
        check=True,
    )
    return result.stdout


def main() -> int:
    """Extract a Ghost post into a Zenodo-ready folder."""
    parser = argparse.ArgumentParser(description="Ghost post to Markdown plus images folder")
    parser.add_argument("post_url", help="live Ghost post URL")
    parser.add_argument("--out", required=True, help="destination folder, e.g. BLOG_Zenodo/<slug>")
    parser.add_argument(
        "--source-md", help="repo post markdown, e.g. blogpost.md, when the repo provides it"
    )
    parser.add_argument("--repo-url", default="", help="source repo URL for the manifest")
    args = parser.parse_args()
    source = Path(args.source_md) if args.source_md else None
    manifest = extract(args.post_url, Path(args.out), source, args.repo_url)
    print(
        f"folder: {args.out}, {len(manifest['figures'])} figures, "
        f"hero: {manifest['hero'] or 'none'}"
    )
    print(f"markdown: {args.out}/{manifest['markdown']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
