"""Extract a Ghost-hosted blog post into a Zenodo-ready folder of Markdown plus images."""

import argparse
import html
import json
import re
import subprocess
import sys
from pathlib import Path

BODY_START = '<section class="gh-content gh-canvas is-body">'
BODY_END = '<section class="gh-container'
CARD_START = "<!--kg-card-begin: html-->"
CARD_END = "<!--kg-card-end: html-->"
PLOT_ID = re.compile(r'Plotly\.newPlot\(\s*"([0-9a-f-]{36})",')
CAPTION = re.compile(r"^\*\*Figure (\d+)\.", re.MULTILINE)
SNAPSHOT_NOTE = (
    "> Figures here are static snapshots of interactive Plotly figures. Hover, "
    "pan, and zoom live on the posted page, and the underlying plots are built "
    "by the repo's figure scripts."
)


def fetch_html(url: str) -> str:
    """Fetch the live post HTML with curl."""
    result = subprocess.run(["curl", "-s", "-L", url], capture_output=True, text=True, check=True)
    return result.stdout


def page_meta(html: str) -> dict:
    """Pull title, publish date, summary, author line, DOI line, and hero URL from meta tags."""
    title = _meta(html, "og:title")
    published = _meta(html, "article:published_time")
    summary = _meta(html, "og:description")
    hero = _meta(html, "og:image")
    authors, doi = "", ""
    body = body_slice(html)
    m = re.search(r"<strong>Authors:</strong>\s*(.*?)<br", body, re.S)
    if m:
        authors = _clean(m.group(1))
    m = re.search(r"<strong>DOI:</strong>\s*(.*?)(<br|</p>)", body, re.S)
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


def _meta(page: str, name: str) -> str:
    """Read one meta content value by property name, unescaped."""
    m = re.search(rf'<meta property="{name}" content="([^"]*)"', page)
    return html.unescape(m.group(1)) if m else ""


def _clean(fragment: str) -> str:
    """Flatten an HTML fragment to single-line text."""
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", fragment)).strip()


def hero_original(url: str) -> str:
    """Strip a Ghost size variant to the original image URL."""
    return re.sub(r"/size/w\d+/", "/", url)


def body_slice(html: str) -> str:
    """Take the post body between the content section and the footer container."""
    start = html.find(BODY_START)
    end = html.find(BODY_END, start)
    if start < 0 or end < 0:
        raise ValueError("post body section not found, the page is not a Ghost post")
    return html[start:end]


def extract_plots(body: str) -> list[dict]:
    """Decode each Plotly.newPlot call's data and layout in page order."""
    plots = []
    decoder = json.JSONDecoder()
    for m in PLOT_ID.finditer(body):
        rest = body[m.end() :].lstrip()
        data, pos = decoder.raw_decode(rest)
        layout, pos = decoder.raw_decode(rest[pos:].lstrip().lstrip(", ").lstrip())
        plots.append({"id": m.group(1), "data": data, "layout": layout})
    return plots


def render_plot(plot: dict, out: Path, width: int = 1100) -> None:
    """Render one plot to a static PNG with kaleido."""
    import plotly.graph_objs as go

    fig = go.Figure(data=plot["data"], layout=plot["layout"])
    fig.write_image(str(out), format="png", width=width, scale=2)


def figure_name(index: int, caption: str) -> str:
    """Build NN-figM-slug.png from reading order, figure number, and caption words."""
    number = int(caption.split("Figure ")[1].split(".")[0])
    slug = "-".join(re.sub(r"[^a-z0-9]", "", w.lower()) for w in caption.split()[2:6])
    return f"{index + 1:02d}-fig{number}-{slug}.png"


def download_hero(hero_url: str, out: Path) -> None:
    """Save the featured image at its original size."""
    subprocess.run(["curl", "-s", "-L", hero_url, "-o", str(out)], check=True)


def insert_figures(markdown: str, names: list[str], captions: list[str]) -> str:
    """Place each image line and the snapshot note before its caption paragraph."""
    parts = re.split(r"(?=^\*\*Figure \d+\.)", markdown, flags=re.MULTILINE)
    if len(parts) != len(names) + 1:
        raise ValueError(f"{len(names)} rendered figures, {len(parts) - 1} caption slots")
    out = parts[0]
    for i, part in enumerate(parts[1:], start=1):
        image = f"![{captions[i - 1].strip()}]({names[i - 1]})\n\n"
        if i == 1:
            image += f"{SNAPSHOT_NOTE}\n\n"
        out += image + part
    return out


def extract(post_url: str, out_dir: Path, source_md: Path | None, repo_url: str) -> dict:
    """Build the folder: markdown, figure PNGs, hero, and manifest."""
    html = fetch_html(post_url)
    meta = page_meta(html)
    body = body_slice(html)
    plots = extract_plots(body)

    out_dir.mkdir(parents=True, exist_ok=True)
    out_dir.chmod(0o700)

    captions = [_clean(m.group(0)) for m in re.finditer(r"<strong>Figure \d+\.[^<]*", body)]
    if len(plots) != len(captions):
        raise ValueError(f"{len(plots)} plot embeds, {len(captions)} figure captions")

    names = [figure_name(i, c) for i, c in enumerate(captions)]
    for plot, name in zip(plots, names, strict=True):
        render_plot(plot, out_dir / name)

    if meta["hero"]:
        hero_name = f"00-hero-{Path(meta['hero']).stem.lower()}.jpg"
        download_hero(meta["hero"], out_dir / hero_name)
        lead = f"![Featured: {meta['title']}]({hero_name})\n\n"
    else:
        hero_name, lead = "", ""

    if source_md is not None:
        markdown = source_md.read_text()
        markdown = re.sub(r"^# .*\n+", "", markdown)
        markdown = re.sub(
            r"^\*\(paste .*? as an HTML card\)\*\n+",
            "",
            markdown,
            flags=re.MULTILINE,
        )
    else:
        markdown = pandoc_markdown(body)

    caption_lines = [_clean(m.group(0)) for m in re.finditer(r"\*\*Figure \d+\.[^\n]*", markdown)]
    if len(caption_lines) != len(names):
        raise ValueError(
            f"{len(names)} rendered figures, {len(caption_lines)} captions in the markdown"
        )
    markdown = insert_figures(markdown, names, caption_lines)

    header = (
        f"# {meta['title']}\n\n**Authors:** {meta['authors']}\n**DOI:** {meta['doi']}\n\n{lead}"
    )
    markdown_name = f"{out_dir.name}.md"
    (out_dir / markdown_name).write_text(header + markdown.lstrip())

    manifest = {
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
    # The manifest is the working record, the release folder is Markdown plus
    # images, published team records carry no manifest
    manifest_path = out_dir.parent / f"{out_dir.name}.manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n")
    return manifest


def pandoc_markdown(body: str) -> str:
    """Convert the raw body section to Markdown as the fallback path."""
    stripped = re.sub(r"<script[^>]*>.*?</script>", "", body, flags=re.S)
    stripped = re.sub(
        r"<!--kg-card-begin: html-->.*?<!--kg-card-end: html-->",
        "",
        stripped,
        flags=re.S,
    )
    result = subprocess.run(
        ["pandoc", "-f", "html", "-t", "gfm-raw_html"],
        input=stripped,
        capture_output=True,
        text=True,
        check=True,
    )
    return result.stdout


def main() -> None:
    """Extract a Ghost post into a Zenodo-ready folder."""
    parser = argparse.ArgumentParser(description="Ghost post to Markdown plus images folder")
    parser.add_argument("post_url", help="live Ghost post URL")
    parser.add_argument("--out", required=True, help="destination folder, e.g. BLOG_Zenodo/<slug>")
    parser.add_argument(
        "--source-md", help="repo post markdown, e.g. blogpost.md, when the repo carries it"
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


if __name__ == "__main__":
    sys.exit(main())
