#!/usr/bin/env python3
"""Fetch academic papers by DOI through Sci-Hub mirrors.

The engine resolves a DOI to a mirror page, pays the ALTCHA proof-of-work gate
when walled, extracts the PDF path, downloads the PDF, and converts it to
LLM-readable text. Deterministic pure functions carry the protocol; one
orchestration entry point runs the network ladder.
"""

import argparse
import base64
import hashlib
import json
import random
import re
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from urllib.parse import quote, unquote

DOMAINS = ("sci-hub.ru", "sci-hub.box", "sci-hub.red", "sci-hub.st", "sci-hub.su")
USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)
DOI_RE = re.compile(r"^10\.\d{4,9}/[A-Za-z0-9!$&'()*+,;=:@._~%<>-]{1,255}$")
TITLE_RE = re.compile(r"<title[^>]*>([^<]*)", re.IGNORECASE)
PDF_META_RE = re.compile(r'citation_pdf_url"\s*content="([^"]+)"', re.IGNORECASE)
DOWNLOAD_RE = re.compile(r'<div class = "download"\s*><a href = "([^"]+)"', re.IGNORECASE)
CHALLENGE_URL_RE = re.compile(r'challengeurl\s*=\s*"([^"]+)"')
CONSONANT_RUN_RE = re.compile(r"[bcdfghjklmnpqrstvwxyz]{4}", re.IGNORECASE)
TOKEN_RE = re.compile(r"[A-Za-z&]+")
# URL-safe characters the mirrors accept raw in DOI paths; angle brackets get encoded
DOI_URL_SAFE = "!$&'()*+,;=:@%/"
GARBLE_THRESHOLD = 0.05
RATE_LIMIT_BACKOFF = 30.0
# Title-token jaccard plus surname and year bonuses; confident needs margin over runner-up
CONFIDENT_SCORE = 0.5
CONFIDENT_MARGIN = 0.2
STOPWORDS = {"for", "of", "and", "in", "the", "a", "on", "to", "with", "from", "by", "at"}
SUPPLEMENTAL_RE = re.compile(r"\.s\d+$")


class Status(StrEnum):
    """Outcome classes for one retrieval, each mapped to a report message."""

    OK = "OK"
    BAD_DOI = "BAD_DOI"
    NOT_IN_INDEX = "NOT_IN_INDEX"
    DOMAIN_DOWN = "DOMAIN_DOWN"
    JS_CHALLENGE = "JS_CHALLENGE"
    CAPTCHA_WALL = "CAPTCHA_WALL"
    RATE_LIMIT = "RATE_LIMIT"
    PDF_FAIL = "PDF_FAIL"
    TEXT_FAIL = "TEXT_FAIL"
    EXHAUSTED = "EXHAUSTED"


STATUS_MESSAGES = {
    Status.OK: "Retrieved via {domain}; PDF at {pdf}, text at {text}.",
    Status.BAD_DOI: "{doi} is not a registered DOI shape (10.xxxx/suffix); check the citation.",
    Status.NOT_IN_INDEX: (
        "The paper is not in Sci-Hub's collection. Mirrors share one index, "
        "so retrying other domains will not help."
    ),
    Status.DOMAIN_DOWN: "{domain} is unreachable, moving to the next mirror.",
    Status.JS_CHALLENGE: (
        "{domain} needs a real browser (JS challenge); open the page, solve it, "
        "then save with Cmd-S and the agent converts from Downloads."
    ),
    Status.CAPTCHA_WALL: "{domain} is walled and the proof-of-work gate did not pass.",
    Status.RATE_LIMIT: "{domain} rate-limited, backing off {backoff}s before the next mirror.",
    Status.PDF_FAIL: "{domain} served a page with no downloadable PDF.",
    Status.TEXT_FAIL: (
        "The PDF is scanned and no OCR tool is installed; the PDF is kept for manual reading."
    ),
    Status.EXHAUSTED: "All five mirrors failed for {doi}; see the attempt log.",
}


def normalize_doi(raw: str) -> str:
    """Strip resolver prefixes, quotes, percent-encoding, and trailing punctuation.

    Parameters
    ----------
    raw : str
        A DOI citation in any common form, e.g. ``doi:10.1021/jm901137j``,
        ``https://doi.org/10.1021/jm901137j``, or a bare DOI.

    Returns
    -------
    str
        The bare DOI, percent-decoded and without trailing prose punctuation.

    Examples
    --------
    >>> normalize_doi("https://doi.org/10.1016/0040-4039(93)85080-g.")
    '10.1016/0040-4039(93)85080-g'
    """
    value = raw.strip().strip("\"'").strip()
    for prefix in ("doi:", "https://doi.org/", "http://doi.org/"):
        if value.lower().startswith(prefix):
            value = value[len(prefix) :]
    return unquote(value.rstrip(".,;").strip())


def is_valid_doi(doi: str) -> bool:
    """Check the registered DOI shape: registrant prefix plus printable suffix.

    Parameters
    ----------
    doi : str
        A bare DOI, e.g. ``10.1175/1520-0493(2004)132<1388:OFCM>2.0.CO;2``.

    Returns
    -------
    bool
        True when the prefix matches ``10.xxxx/`` and the suffix uses only
        printable, non-whitespace characters within 255.
    """
    return bool(DOI_RE.match(doi))


def doi_slug(doi: str) -> str:
    """Turn a DOI into a filesystem-safe slug with '/' as '+'."""
    return doi.replace("/", "+")


def compose_page_url(domain: str, doi: str) -> str:
    """Compose the mirror page URL, percent-encoding angle brackets only."""
    return f"https://{domain}/{quote(doi, safe=DOI_URL_SAFE)}"


def compose_pdf_url(domain: str, pdf_path: str) -> str:
    """Compose the mirror PDF URL from a page-extracted path."""
    return f"https://{domain}{quote(unquote(pdf_path), safe=DOI_URL_SAFE)}"


def domain_ladder(base_index: int, attempts: int = 5) -> list[str]:
    """Order mirror domains for one paper, rotating the start by base_index.

    Parameters
    ----------
    base_index : int
        Batch position; successive papers start on successive domains.
    attempts : int, optional
        Number of domains to try, by default all five.

    Returns
    -------
    list of str
        The ladder, ordered by attempt.
    """
    return [DOMAINS[(base_index + k) % len(DOMAINS)] for k in range(attempts)]


def page_title(html: str) -> str | None:
    """Extract the page title, tolerating the translate attribute on the tag."""
    match = TITLE_RE.search(html)
    return match.group(1).strip() if match else None


def extract_pdf_path(html: str) -> str | None:
    """Extract the PDF path from citation meta, falling back to the download link."""
    meta = PDF_META_RE.search(html)
    if meta:
        return meta.group(1)
    link = DOWNLOAD_RE.search(html)
    return link.group(1) if link else None


def classify_page(html: str, http_code: int) -> Status:
    """Map a mirror response to a page state via title and body markers."""
    lowered = html.lower()
    if http_code == 429 or "too many requests" in lowered:
        return Status.RATE_LIMIT
    # Mirror-side server failures count as the domain being down for the ladder
    if http_code in (502, 503, 504):
        return Status.DOMAIN_DOWN
    if "ddos-guard" in lowered:
        return Status.JS_CHALLENGE
    title = page_title(html) or ""
    if "robot" in title.lower():
        return Status.CAPTCHA_WALL
    if "not available through Sci-Hub" in title:
        return Status.NOT_IN_INDEX
    if extract_pdf_path(html):
        return Status.OK
    return Status.PDF_FAIL


def solve_pow(challenge: dict) -> int:
    """Find the ALTCHA proof-of-work number where SHA256(salt + number) matches.

    Parameters
    ----------
    challenge : dict
        The challenge JSON served by the mirror: algorithm, challenge,
        maxNumber, salt, signature.

    Returns
    -------
    int
        The solution number.

    Raises
    ------
    ValueError
        If no number within maxNumber hashes to the challenge.
    """
    salt, target = challenge["salt"], challenge["challenge"]
    for number in range(challenge["maxNumber"] + 1):
        if hashlib.sha256(f"{salt}{number}".encode()).hexdigest() == target:
            return number
    raise ValueError("no proof-of-work solution within maxNumber")


def pow_payload(challenge: dict, number: int, took_ms: int) -> str:
    """Build the base64 captcha payload the mirror widget posts."""
    body = {
        "algorithm": challenge["algorithm"],
        "challenge": challenge["challenge"],
        "number": number,
        "salt": challenge["salt"],
        "signature": challenge["signature"],
        "took": took_ms,
    }
    return base64.b64encode(json.dumps(body).encode()).decode()


def garble_ratio(text: str) -> float:
    """Fraction of word tokens containing a 4-consonant run, the scan-OCR signature."""
    tokens = TOKEN_RE.findall(text)
    if not tokens:
        return 1.0
    garbled = sum(1 for token in tokens if CONSONANT_RUN_RE.search(token))
    return garbled / len(tokens)


def is_garbled(text: str) -> bool:
    """Judge whether pdftotext output is scan noise that warrants OCR."""
    return garble_ratio(text) > GARBLE_THRESHOLD


def scratch_root() -> Path:
    """Create and return the private per-machine scratch directory."""
    root = Path(tempfile.gettempdir()) / "enchiridion-scihub"
    root.mkdir(mode=0o700, exist_ok=True)
    return root


def scratch_dir(doi: str) -> Path:
    """Create and return the per-paper scratch directory, mode 0700."""
    directory = scratch_root() / doi_slug(doi)
    directory.mkdir(mode=0o700, exist_ok=True)
    return directory


def curl_get(
    url: str,
    jar: Path,
    out: Path,
    referer: str | None = None,
    accept: str = "text/html",
) -> tuple[int, int]:
    """Fetch a URL to a file with browser headers and the domain cookie jar.

    Parameters
    ----------
    url : str
        The URL to fetch.
    jar : Path
        Netscape cookie jar shared per domain.
    out : Path
        File to write the response body to.
    referer : str, optional
        Referer header, by default none.
    accept : str, optional
        Accept header value, by default text/html.

    Returns
    -------
    tuple of (int, int)
        The curl exit code and the HTTP status code.
    """
    args = [
        "curl",
        "-s",
        "--max-time",
        "30",
        "-b",
        str(jar),
        "-c",
        str(jar),
        "-A",
        USER_AGENT,
        "-H",
        f"Accept: {accept},*/*",
        "-H",
        "Accept-Language: en-US,en;q=0.9",
        "-w",
        "%{http_code}",
        "-o",
        str(out),
    ]
    if referer:
        args.append("-H")
        args.append(f"Referer: {referer}")
    args.append(url)
    result = subprocess.run(args, capture_output=True, text=True, check=False)
    return result.returncode, int(result.stdout.strip() or 0)


def curl_post(url: str, jar: Path, body: dict, out: Path) -> tuple[int, int]:
    """POST a JSON body with browser headers and the domain cookie jar."""
    args = [
        "curl",
        "-s",
        "--max-time",
        "30",
        "-X",
        "POST",
        "-b",
        str(jar),
        "-c",
        str(jar),
        "-A",
        USER_AGENT,
        "-H",
        "Accept: application/json",
        "-H",
        "Accept-Language: en-US,en;q=0.9",
        "-H",
        "Content-Type: application/json",
        "-d",
        json.dumps(body),
        "-w",
        "%{http_code}",
        "-o",
        str(out),
        url,
    ]
    result = subprocess.run(args, capture_output=True, text=True, check=False)
    return result.returncode, int(result.stdout.strip() or 0)


def pass_wall(html: str, domain: str, doi: str, jar: Path, scratch: Path) -> dict:
    """Solve the ALTCHA wall for a domain and record the gate attempt."""
    wall = {"state": str(Status.CAPTCHA_WALL), "domain": domain, "solved": False}
    match = CHALLENGE_URL_RE.search(html)
    if not match:
        return wall
    referer = compose_page_url(domain, doi)
    challenge_path = scratch / "challenge.json"
    exit_code, code = curl_get(f"https://{domain}{match.group(1)}", jar, challenge_path, referer)
    if exit_code != 0 or code != 200:
        return wall
    challenge = json.loads(challenge_path.read_text())
    start = time.monotonic()
    try:
        number = solve_pow(challenge)
    except ValueError:
        return wall
    took_ms = int((time.monotonic() - start) * 1000)
    solution_path = scratch / "solution.json"
    exit_code, code = curl_post(
        f"https://{domain}/captcha/solution/{match.group(1).split('/')[-1]}",
        jar,
        {"captcha": pow_payload(challenge, number, took_ms)},
        solution_path,
    )
    success = json.loads(solution_path.read_text()).get("success") is True
    wall["solved"] = exit_code == 0 and code == 200 and success
    wall.update(
        {"number": number, "took_ms": took_ms, "wall_seen": datetime.now(tz=UTC).isoformat()}
    )
    return wall


def convert_text(pdf: Path, txt: Path) -> str:
    """Convert a PDF to text, falling back to OCR when pdftotext output is scan noise."""
    pdftotext = shutil.which("pdftotext")
    if pdftotext is None:
        return "none"
    subprocess.run([pdftotext, "-layout", str(pdf), str(txt)], check=False)
    if not is_garbled(txt.read_text()):
        return "pdftotext"
    pdftoppm, tesseract = shutil.which("pdftoppm"), shutil.which("tesseract")
    if pdftoppm is None or tesseract is None:
        return "none"
    prefix = txt.with_suffix("")
    subprocess.run([pdftoppm, "-r", "150", "-png", str(pdf), str(prefix)], check=False)
    pages = sorted(txt.parent.glob(f"{prefix.name}-*.png"))
    for page in pages:
        subprocess.run([tesseract, str(page), str(page.with_suffix(".txt"))], check=False)
    text = "\n".join(p.read_text() for p in pages if p.with_suffix(".txt").exists())
    txt.write_text(text)
    return "tesseract"


def fetch_paper(doi: str, base_index: int = 0) -> dict:
    """Run the mirror ladder for one DOI and write the scratch manifest.

    Parameters
    ----------
    doi : str
        A bare DOI, e.g. ``10.1021/jm901137j``.
    base_index : int, optional
        Batch position controlling the starting domain, by default 0.

    Returns
    -------
    dict
        The result manifest: status, domain, attempt log, and artifact paths.
    """
    doi = normalize_doi(doi)
    scratch = scratch_dir(doi)
    manifest: dict = {"doi": doi, "status": None, "domain": None, "attempts": [], "artifacts": {}}
    if not is_valid_doi(doi):
        manifest["status"] = Status.BAD_DOI
        return _finish(manifest)

    for domain in domain_ladder(base_index):
        jar = scratch_root() / f"{domain}.jar"
        page = scratch / "page.html"
        url = compose_page_url(domain, doi)
        exit_code, code = curl_get(url, jar, page, referer=url)
        html = page.read_text(errors="replace") if exit_code == 0 else ""
        state = Status.DOMAIN_DOWN if exit_code != 0 else classify_page(html, code)
        wall = None
        if state is Status.CAPTCHA_WALL:
            wall = pass_wall(html, domain, doi, jar, scratch)
            exit_code, code = curl_get(url, jar, page, referer=url)
            html = page.read_text(errors="replace") if exit_code == 0 else ""
            state = classify_page(html, code) if wall["solved"] else state
        record = {"domain": domain, "state": str(state), "http": code}
        if wall:
            record["wall"] = wall
        manifest["attempts"].append(record)
        if state is Status.NOT_IN_INDEX:
            manifest["status"] = state
            return _finish(manifest)
        if state is not Status.OK:
            if state is Status.RATE_LIMIT:
                time.sleep(RATE_LIMIT_BACKOFF)
            continue

        # The page state guarantees a path; re-extract for the typed value
        pdf_path = extract_pdf_path(html)
        if pdf_path is None:
            manifest["attempts"].append(
                {"domain": domain, "state": str(Status.PDF_FAIL), "http": code}
            )
            continue
        pdf = scratch / "paper.pdf"
        pdf_url = compose_pdf_url(domain, pdf_path)
        exit_code, code = curl_get(pdf_url, jar, pdf, referer=url, accept="application/pdf")
        if exit_code != 0 or code != 200 or pdf.read_bytes()[:4] != b"%PDF":
            manifest["attempts"].append(
                {"domain": domain, "state": str(Status.PDF_FAIL), "http": code}
            )
            continue
        txt = scratch / "paper.txt"
        method = convert_text(pdf, txt)
        manifest.update(
            {
                "status": Status.TEXT_FAIL if method == "none" else Status.OK,
                "domain": domain,
                "artifacts": {"pdf": str(pdf), "text": str(txt), "text_method": method},
            }
        )
        return _finish(manifest)

    manifest["status"] = Status.EXHAUSTED
    return _finish(manifest)


def _finish(manifest: dict) -> dict:
    """Stamp the manifest timestamp and persist it beside the artifacts."""
    manifest["finished_at"] = datetime.now(tz=UTC).isoformat()
    result = scratch_dir(manifest["doi"]) / "result.json"
    result.write_text(json.dumps(manifest, indent=2))
    manifest["manifest"] = str(result)
    return manifest


def _title_tokens(title: str) -> set[str]:
    words = re.findall(r"[a-z0-9]+", title.lower())
    return {w for w in words if w not in STOPWORDS}


def crossref_query(query: str, rows: int = 5) -> list[dict]:
    """Query Crossref for journal articles matching a bibliographic citation."""
    url = (
        f"https://api.crossref.org/works?query.bibliographic={quote(query)}"
        f"&rows={rows}&filter=type:journal-article"
    )
    out = scratch_root() / "crossref.json"
    jar = scratch_root() / "crossref.jar"
    exit_code, code = curl_get(url, jar, out)
    if exit_code != 0 or code != 200:
        return []
    return json.loads(out.read_text())["message"]["items"]


def rank_candidates(items: list[dict], citation: str) -> list[dict]:
    """Score Crossref items against a citation, dropping supplemental-data DOIs."""
    citation_tokens = _title_tokens(citation)
    surnames = {w.lower() for w in re.findall(r"[A-Z][a-z]+", citation)}
    years = set(re.findall(r"\b(?:19|20)\d{2}\b", citation))
    ranked: list[dict] = []
    for item in items:
        doi = item["DOI"]
        if SUPPLEMENTAL_RE.search(doi):
            continue
        title = item.get("title", [""])[0]
        tokens = _title_tokens(title)
        overlap = len(tokens & citation_tokens) / len(tokens | citation_tokens) if tokens else 0.0
        families = {a.get("family", "").lower() for a in item.get("author", [])}
        year = (item.get("published-print") or item.get("issued") or {}).get(
            "date-parts", [[None]]
        )[0][0]
        score = overlap + 0.5 * len(families & surnames) + (0.3 if str(year) in years else 0.0)
        ranked.append(
            {
                "doi": doi,
                "title": title,
                "authors": sorted(families),
                "year": year,
                "score": round(score, 3),
            }
        )
    ranked.sort(key=lambda c: -c["score"])
    return ranked


def resolve_doi(citation: str) -> dict:
    """Resolve a citation to a DOI via Crossref with a confidence verdict."""
    ranked = rank_candidates(crossref_query(citation), citation)
    if not ranked:
        return {"verdict": "NOT_FOUND", "candidates": []}
    best = ranked[0]
    runner_up = ranked[1]["score"] if len(ranked) > 1 else 0.0
    if best["score"] >= CONFIDENT_SCORE and best["score"] - runner_up >= CONFIDENT_MARGIN:
        return {"verdict": "CONFIDENT", "doi": best["doi"], "candidates": ranked}
    return {"verdict": "AMBIGUOUS", "candidates": ranked}


def report(manifest: dict) -> str:
    """Render the informative one-line report for a retrieval result."""
    fields = {
        "doi": manifest["doi"],
        "domain": manifest.get("domain") or "none",
        "pdf": manifest["artifacts"].get("pdf", ""),
        "text": manifest["artifacts"].get("text", ""),
        "backoff": RATE_LIMIT_BACKOFF,
    }
    return STATUS_MESSAGES[Status(manifest["status"])].format(**fields)


def convert_handoff(doi: str, pdf_source: Path) -> dict:
    """Ingest a browser-saved PDF from the captcha handoff into the scratch layout.

    Parameters
    ----------
    doi : str
        The DOI the user solved the mirror page for.
    pdf_source : Path
        The saved PDF, typically in ~/Downloads.

    Returns
    -------
    dict
        The result manifest with artifacts and text method.
    """
    doi = normalize_doi(doi)
    scratch = scratch_dir(doi)
    pdf = scratch / "paper.pdf"
    shutil.copyfile(pdf_source, pdf)
    txt = scratch / "paper.txt"
    method = convert_text(pdf, txt)
    manifest = {
        "doi": doi,
        "status": Status.TEXT_FAIL if method == "none" else Status.OK,
        "domain": "handoff",
        "attempts": [],
        "artifacts": {"pdf": str(pdf), "text": str(txt), "text_method": method},
    }
    return _finish(manifest)


def main() -> None:
    """Run one retrieval, a batch file with domain rotation and delays, or a handoff conversion."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("doi", nargs="?", help="bare DOI, e.g. 10.1021/jm901137j")
    parser.add_argument("--batch", metavar="FILE", help="file of DOIs, one per line")
    parser.add_argument(
        "--convert", metavar="PDF", help="browser-saved PDF from the captcha handoff"
    )
    parser.add_argument(
        "--resolve", metavar="CITATION", help="resolve a citation to a DOI via Crossref"
    )
    parser.add_argument("--fetch", action="store_true", help="fetch the confident resolve result")
    parser.add_argument(
        "--delay", type=float, default=5.0, help="seconds between batch page requests"
    )
    args = parser.parse_args()

    if args.resolve:
        result = resolve_doi(args.resolve)
        for candidate in result["candidates"]:
            print(
                f"{candidate['score']} {candidate['doi']} {candidate['title']} "
                f"| {', '.join(candidate['authors'])} | {candidate['year']}"
            )
        if result["verdict"] != "CONFIDENT":
            print(f"VERDICT {result['verdict']}")
            sys.exit(2 if result["verdict"] == "AMBIGUOUS" else 3)
        print(f"VERDICT CONFIDENT {result['doi']}")
        if args.fetch:
            manifest = fetch_paper(result["doi"])
            print(report(manifest))
            sys.exit(0 if manifest["status"] is Status.OK else 1)
        sys.exit(0)

    if args.convert:
        manifest = convert_handoff(args.doi, Path(args.convert))
        print(report(manifest))
        sys.exit(0 if manifest["status"] is Status.OK else 1)

    if args.batch:
        dois = [line.strip() for line in Path(args.batch).read_text().splitlines() if line.strip()]
        failures = 0
        for index, doi in enumerate(dois):
            manifest = fetch_paper(doi, base_index=index)
            print(f"{doi}: {report(manifest)}")
            failures += manifest["status"] not in (Status.OK,)
            if index < len(dois) - 1:
                # SystemRandom keeps jitter non-predictable without crypto claims
                jitter = random.SystemRandom().uniform(args.delay * 0.5, args.delay * 1.5)
                time.sleep(jitter)
        sys.exit(1 if failures else 0)

    if not args.doi:
        parser.error("a DOI, --batch FILE, or --convert PDF is required")
    manifest = fetch_paper(args.doi)
    print(report(manifest))
    sys.exit(0 if manifest["status"] is Status.OK else 1)


if __name__ == "__main__":
    main()
