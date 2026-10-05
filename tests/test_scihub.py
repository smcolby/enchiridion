"""Tests for the Sci-Hub retrieval engine shipped with the scihub skill."""

import base64
import hashlib
import importlib.util
import json
import subprocess
import tempfile
import types
from pathlib import Path
from unittest.mock import create_autospec
from urllib.parse import quote

import pytest
from hypothesis import given
from hypothesis import strategies as st

REPO = Path(__file__).parents[1]
FIXTURES = Path(__file__).parent / "fixtures/scihub"
DOI = "10.1021/jm901137j"
DOMAIN = "sci-hub.ru"
PDF_PATH = "/storage/zero/7306/d243324b68b20b1b1e20e91730f9f85e/baell2010.pdf"
PAINS_QUERY = (
    "New Substructure Filters for Removal of Pan Assay Interference Compounds "
    "PAINS from Screening Libraries"
)


def _load_engine() -> types.ModuleType:
    spec = importlib.util.spec_from_file_location(
        "scihub_fetch", REPO / "shared/skills/scihub/scihub_fetch.py"
    )
    if spec is None or spec.loader is None:
        raise ImportError("scihub engine module not found")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


engine = _load_engine()


@pytest.fixture
def private_scratch(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    monkeypatch.setattr(tempfile, "gettempdir", lambda: str(tmp_path))
    return tmp_path


def _fake_runner(responses: dict[str, list[tuple[bytes, int]]]):
    """Return an autospec'd subprocess.run serving recorded mirror responses."""

    def fake(cmd: list[str], *args, **kwargs) -> subprocess.CompletedProcess[str]:
        # Tool calls are dispatched by executable name, shutil.which yields full paths
        if Path(cmd[0]).name == "pdftotext":
            Path(cmd[3]).write_text((FIXTURES / "clean_text.txt").read_text())
            return subprocess.CompletedProcess(cmd, 0, "", "")
        body, code = responses[cmd[-1]].pop(0)
        out = Path(cmd[cmd.index("-o") + 1])
        out.write_bytes(body)
        return subprocess.CompletedProcess(cmd, 0, str(code), "")

    return create_autospec(subprocess.run, side_effect=fake)


def _ok_responses() -> dict[str, list[tuple[bytes, int]]]:
    return {
        f"https://{DOMAIN}/{DOI}": [((FIXTURES / "success_page.html").read_bytes(), 200)],
        f"https://{DOMAIN}{PDF_PATH}": [(b"%PDF-1.5 recorded bytes", 200)],
    }


def test_strips_resolver_prefixes() -> None:
    for raw in ("doi:10.1021/jm901137j", "https://doi.org/10.1021/jm901137j"):
        assert engine.normalize_doi(raw) == DOI


def test_strips_trailing_prose_punctuation() -> None:
    assert engine.normalize_doi("10.1016/0040-4039(93)85080-g.") == "10.1016/0040-4039(93)85080-g"


@pytest.mark.parametrize(
    "doi",
    [
        "10.1021/jm301297f",
        "10.1016/0040-4039(93)85080-g",
        "10.1002/(SPE)0959-4628",
        "10.1103/PhysRevLett.70.1589",
        "10.1175/1520-0493(2004)132<1388:OFCM>2.0.CO;2",
        "10.1159/000005354",
    ],
    ids=["acs", "elsevier-legacy", "wiley", "aps-case", "ams-angle", "leading-zeros"],
)
def test_accepts_registered_doi_shapes(doi: str) -> None:
    assert engine.is_valid_doi(doi)


@pytest.mark.parametrize(
    "doi",
    ["10.1021/jm 901137j", "10.1234567890/x", "jm901137j", "", "10.1021/" + "x" * 256],
    ids=["space", "bad-prefix", "no-prefix", "empty", "oversized"],
)
def test_rejects_malformed_dois(doi: str) -> None:
    assert not engine.is_valid_doi(doi)


def test_slug_replaces_slash() -> None:
    assert engine.doi_slug(DOI) == "10.1021+jm901137j"


def test_page_url_encodes_angle_brackets() -> None:
    ams = "10.1175/1520-0493(2004)132<1388:OFCM>2.0.CO;2"
    url = engine.compose_page_url(DOMAIN, ams)
    assert url == f"https://{DOMAIN}/10.1175/1520-0493(2004)132%3C1388:OFCM%3E2.0.CO;2"


def test_pdf_url_resolves_relative_path() -> None:
    assert engine.compose_pdf_url(DOMAIN, PDF_PATH) == f"https://{DOMAIN}{PDF_PATH}"


@pytest.mark.parametrize(("base", "expected"), [(0, 0), (2, 2), (5, 0), (9, 4)])
def test_ladder_rotates_start_by_batch_position(base: int, expected: int) -> None:
    ladder = engine.domain_ladder(base)
    assert ladder[0] == engine.DOMAINS[expected]
    assert sorted(ladder) == sorted(engine.DOMAINS)


def test_ladder_caps_attempts() -> None:
    assert engine.domain_ladder(0, attempts=2) == list(engine.DOMAINS[:2])


def test_title_tolerates_translate_attribute() -> None:
    html = '<title translate = "en:title">Sci-Hub: are you are robot?</title>'
    assert engine.page_title(html) == "Sci-Hub: are you are robot?"


def test_pdf_path_from_citation_meta() -> None:
    html = (FIXTURES / "success_page.html").read_text()
    assert engine.extract_pdf_path(html) == PDF_PATH


def test_pdf_path_falls_back_to_download_link() -> None:
    html = '<div class = "download"><a href = "/storage/x/paper.pdf">'
    assert engine.extract_pdf_path(html) == "/storage/x/paper.pdf"


@pytest.mark.parametrize(
    ("fixture", "code", "expected"),
    [
        ("success_page.html", 200, engine.Status.OK),
        ("wall_ru.html", 200, engine.Status.CAPTCHA_WALL),
        ("not_available.html", 200, engine.Status.NOT_IN_INDEX),
        ("ddg_challenge.html", 403, engine.Status.JS_CHALLENGE),
        ("nginx_502.html", 502, engine.Status.DOMAIN_DOWN),
    ],
    ids=["success", "wall", "not-available", "ddos-guard", "server-down"],
)
def test_classifies_recorded_mirror_states(fixture: str, code: int, expected: object) -> None:
    html = (FIXTURES / fixture).read_text()
    assert engine.classify_page(html, code) is expected


def test_classifies_rate_limit_from_body() -> None:
    assert engine.classify_page("Too many requests, slow down.", 429) is engine.Status.RATE_LIMIT


def test_solves_recorded_challenge() -> None:
    challenge = json.loads((FIXTURES / "challenge.json").read_text())
    assert engine.solve_pow(challenge) == 140779


@given(salt=st.text(alphabet="0123456789abcdef", min_size=16), number=st.integers(0, 200))
def test_solves_generated_challenges(salt: str, number: int) -> None:
    digest = hashlib.sha256(f"{salt}{number}".encode()).hexdigest()
    challenge = {"salt": salt, "challenge": digest, "maxNumber": 200}
    assert engine.solve_pow(challenge) == number


def test_raises_when_challenge_unsolvable() -> None:
    unsolvable = {"salt": "a", "challenge": hashlib.sha256(b"a201").hexdigest(), "maxNumber": 200}
    with pytest.raises(ValueError, match="no proof-of-work solution"):
        engine.solve_pow(unsolvable)


def test_payload_is_flat_base64() -> None:
    challenge = json.loads((FIXTURES / "challenge.json").read_text())
    payload = engine.pow_payload(challenge, 140779, 47)
    body = json.loads(base64.b64decode(payload))
    assert body["number"] == 140779
    assert body["took"] == 47
    assert sorted(body) == sorted(["algorithm", "challenge", "number", "salt", "signature", "took"])


def test_flags_scan_text_as_garbled() -> None:
    assert engine.is_garbled((FIXTURES / "scan_text.txt").read_text())


def test_accepts_clean_text() -> None:
    assert not engine.is_garbled((FIXTURES / "clean_text.txt").read_text())


def test_scratch_directory_is_private(private_scratch: Path) -> None:
    directory = engine.scratch_dir(DOI)
    assert directory.parent == private_scratch / "enchiridion-scihub"
    assert directory.stat().st_mode & 0o777 == 0o700


def test_fetch_writes_ok_manifest(private_scratch: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(engine.subprocess, "run", _fake_runner(_ok_responses()))
    manifest = engine.fetch_paper(DOI)
    assert manifest["status"] is engine.Status.OK
    assert manifest["domain"] == DOMAIN
    assert manifest["artifacts"]["text_method"] == "pdftotext"
    assert (Path(manifest["artifacts"]["pdf"]).read_bytes())[:4] == b"%PDF"
    assert manifest["manifest"].endswith("result.json")


def test_not_in_index_is_terminal(private_scratch: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    url = f"https://{DOMAIN}/10.14232/phd.4129"
    responses = {url: [((FIXTURES / "not_available.html").read_bytes(), 200)]}
    monkeypatch.setattr(engine.subprocess, "run", _fake_runner(responses))
    manifest = engine.fetch_paper("10.14232/phd.4129")
    assert manifest["status"] is engine.Status.NOT_IN_INDEX
    assert len(manifest["attempts"]) == 1


def test_wall_is_solved_before_pdf(private_scratch: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    page = f"https://{DOMAIN}/{DOI}"
    responses = {
        page: [
            ((FIXTURES / "wall_ru.html").read_bytes(), 200),
            ((FIXTURES / "success_page.html").read_bytes(), 200),
        ],
        f"https://{DOMAIN}/captcha/challenge/25322609": [
            ((FIXTURES / "challenge.json").read_bytes(), 200)
        ],
        f"https://{DOMAIN}/captcha/solution/25322609": [(b'{"success": true}', 200)],
        f"https://{DOMAIN}{PDF_PATH}": [(b"%PDF-1.5 recorded bytes", 200)],
    }
    monkeypatch.setattr(engine.subprocess, "run", _fake_runner(responses))
    manifest = engine.fetch_paper(DOI)
    assert manifest["status"] is engine.Status.OK
    wall = manifest["attempts"][0]["wall"]
    assert wall["solved"] is True
    assert wall["number"] == 140779


def test_ranking_prefers_recorded_target() -> None:
    items = json.loads((FIXTURES / "crossref_pains.json").read_text())["message"]["items"]
    citation = PAINS_QUERY
    ranked = engine.rank_candidates(items, citation)
    assert ranked[0]["doi"] == DOI
    assert ranked[0]["authors"] == ["baell", "holloway"]


def test_ranking_drops_supplemental_dois() -> None:
    supplemental = {
        "DOI": "10.1021/acs.jmedchem.5b00361.s001",
        "title": ["Pan Assay Interference Compounds PAINS"],
        "author": [{"family": "Pouliot"}],
        "published-print": {"date-parts": [[2016]]},
    }
    target = {
        "DOI": DOI,
        "title": [PAINS_QUERY],
        "author": [{"family": "Baell"}],
        "published-print": {"date-parts": [[2010]]},
    }
    citation = "Pan Assay Interference Compounds PAINS from Screening Libraries Baell"
    ranked = engine.rank_candidates([supplemental, target], citation)
    assert [c["doi"] for c in ranked] == [DOI]


def test_resolve_confident_on_recorded_response(
    private_scratch: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    citation = PAINS_QUERY
    url = (
        f"https://api.crossref.org/works?query.bibliographic={quote(citation)}"
        "&rows=5&filter=type:journal-article"
    )
    responses = {url: [((FIXTURES / "crossref_pains.json").read_bytes(), 200)]}
    monkeypatch.setattr(engine.subprocess, "run", _fake_runner(responses))
    result = engine.resolve_doi(citation)
    assert result["verdict"] == "CONFIDENT"
    assert result["doi"] == DOI


def test_resolve_ambiguous_on_close_scores(
    private_scratch: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    citation = "Pan Assay Interference Compounds PAINS"
    items = [
        {
            "DOI": "10.1000/a",
            "title": ["Pan Assay Interference Compounds PAINS A"],
            "author": [{"family": "X"}],
            "published-print": {"date-parts": [[2016]]},
        },
        {
            "DOI": "10.1000/b",
            "title": ["Pan Assay Interference Compounds PAINS B"],
            "author": [{"family": "Y"}],
            "published-print": {"date-parts": [[2016]]},
        },
    ]
    monkeypatch.setattr(engine, "crossref_query", lambda query, rows=5: items)
    result = engine.resolve_doi(citation)
    assert result["verdict"] == "AMBIGUOUS"
    assert len(result["candidates"]) == 2


def test_resolve_not_found_on_empty_items(
    private_scratch: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(engine, "crossref_query", lambda query, rows=5: [])
    result = engine.resolve_doi("a citation nobody published")
    assert result["verdict"] == "NOT_FOUND"


def test_handoff_pdf_converts_to_text(
    private_scratch: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = private_scratch / "saved.pdf"
    source.write_bytes(b"%PDF-1.5 browser-saved bytes")
    monkeypatch.setattr(engine.subprocess, "run", _fake_runner({}))
    manifest = engine.convert_handoff(DOI, source)
    assert manifest["status"] is engine.Status.OK
    assert manifest["artifacts"]["text_method"] == "pdftotext"
    assert manifest["domain"] == "handoff"


def test_domain_down_advances_the_ladder(
    private_scratch: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def failing(cmd: list[str], *args, **kwargs) -> subprocess.CompletedProcess[str]:
        out = Path(cmd[cmd.index("-o") + 1])
        out.write_bytes(b"")
        return subprocess.CompletedProcess(cmd, 6, "0", "")

    monkeypatch.setattr(
        engine.subprocess, "run", create_autospec(subprocess.run, side_effect=failing)
    )
    manifest = engine.fetch_paper(DOI)
    assert manifest["status"] is engine.Status.EXHAUSTED
    assert [a["domain"] for a in manifest["attempts"]] == list(engine.DOMAINS)
