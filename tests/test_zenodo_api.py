"""End-to-end tests for scripts/zenodo_api.sh against a local HTTP stub server."""

from __future__ import annotations

import http.server
import json
import os
import secrets
import subprocess
import threading
import urllib.parse
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

REPO = Path(__file__).parents[1]
SCRIPT = REPO / "shared/skills/blog-to-zenodo/scripts/zenodo_api.sh"


class _ZenodoStubState:
    def __init__(self, expected_auth: str) -> None:
        self.expected_auth = expected_auth
        self.uploads: list[tuple[str, str | None, bytes]] = []
        self.metadata_put: dict[str, Any] | None = None
        self.deleted: list[tuple[str, str]] = []
        self.published: list[str] = []


def _make_handler(state: _ZenodoStubState, base_url_holder: list[str]):
    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            return

        def _send_json(self, status: int, payload: Any) -> None:
            body = json.dumps(payload).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _check_token(self) -> bool:
            query = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            if query.get("access_token") != [state.expected_auth]:
                self._send_json(401, {"message": "unauthorized"})
                return False
            return True

        def do_GET(self) -> None:
            if not self._check_token():
                return
            path = urllib.parse.urlparse(self.path).path
            if path == "/api/deposit/depositions":
                self._send_json(200, [])
                return
            if path == "/api/deposit/depositions/123/files":
                self._send_json(200, [{"id": "file-1", "filename": "post.md"}])
                return
            self._send_json(404, {"message": "not found"})

        def do_POST(self) -> None:
            if not self._check_token():
                return
            length = int(self.headers.get("Content-Length", "0"))
            if length:
                self.rfile.read(length)
            path = urllib.parse.urlparse(self.path).path
            base = base_url_holder[0]
            if path == "/api/deposit/depositions":
                self._send_json(
                    201,
                    {
                        "id": 123,
                        "links": {
                            "bucket": f"{base}/api/files/bucket-1",
                            "html": "https://sandbox.zenodo.org/deposit/123",
                        },
                    },
                )
                return
            if path == "/api/deposit/depositions/123/actions/newversion":
                self._send_json(
                    201,
                    {
                        "id": 124,
                        "links": {
                            "bucket": f"{base}/api/files/bucket-2",
                            "html": "https://sandbox.zenodo.org/deposit/124",
                        },
                    },
                )
                return
            if path == "/api/deposit/depositions/123/actions/publish":
                state.published.append("123")
                self._send_json(
                    202,
                    {
                        "doi": "10.5281/zenodo.123",
                        "conceptdoi": "10.5281/zenodo.100",
                        "links": {"record_html": "https://sandbox.zenodo.org/records/123"},
                    },
                )
                return
            self._send_json(404, {"message": "not found"})

        def do_PUT(self) -> None:
            if not self._check_token():
                return
            length = int(self.headers.get("Content-Length", "0"))
            body = self.rfile.read(length)
            path = urllib.parse.urlparse(self.path).path
            if path.startswith("/api/files/bucket-1/"):
                raw_name = path.removeprefix("/api/files/bucket-1/")
                state.uploads.append((raw_name, self.headers.get("Content-Type"), body))
                self._send_json(201, {"key": urllib.parse.unquote(raw_name)})
                return
            if path == "/api/deposit/depositions/123":
                state.metadata_put = json.loads(body.decode("utf-8"))
                self._send_json(
                    200,
                    {
                        "metadata": {"prereserve_doi": {"doi": "10.5281/zenodo.123"}},
                        "links": {"html": "https://sandbox.zenodo.org/deposit/123"},
                    },
                )
                return
            self._send_json(404, {"message": "not found"})

        def do_DELETE(self) -> None:
            if not self._check_token():
                return
            path = urllib.parse.urlparse(self.path).path
            if path == "/api/deposit/depositions/123/files/file-1":
                state.deleted.append(("123", "file-1"))
                self.send_response(204)
                self.end_headers()
                return
            self._send_json(404, {"message": "not found"})

    return Handler


@pytest.fixture
def zenodo_stub() -> Iterator[tuple[str, _ZenodoStubState]]:
    state = _ZenodoStubState(expected_auth=secrets.token_hex(12))
    base_url_holder: list[str] = [""]
    server = http.server.ThreadingHTTPServer(
        ("127.0.0.1", 0), _make_handler(state, base_url_holder)
    )
    port = server.server_address[1]
    base_url_holder[0] = f"http://127.0.0.1:{port}"
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"{base_url_holder[0]}/api", state
    finally:
        server.shutdown()
        server.server_close()


def _run_api(
    api_base: str, state: _ZenodoStubState, *args: str
) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    env["ZENODO_API_BASE"] = api_base
    env["ZENODO_TOKEN"] = state.expected_auth
    return subprocess.run(
        [str(SCRIPT), *args], env=env, capture_output=True, text=True, check=False
    )


def test_verify_succeeds_with_valid_token(zenodo_stub: tuple[str, _ZenodoStubState]) -> None:
    api_base, state = zenodo_stub

    proc = _run_api(api_base, state, "verify")

    assert proc.returncode == 0
    assert f"OK: token is valid for {api_base}" in proc.stdout


def test_full_uploads_markdown_first_url_encodes_and_stops_before_publish(
    zenodo_stub: tuple[str, _ZenodoStubState], tmp_path: Path
) -> None:
    api_base, state = zenodo_stub
    release_dir = tmp_path / "post"
    release_dir.mkdir()
    (release_dir / "00-hero.png").write_bytes(b"PNG")
    (release_dir / "01-fig1 my chart#1.png").write_bytes(b"CHART")
    (release_dir / "my post.md").write_text("# Post\n", encoding="utf-8")
    meta = tmp_path / "metadata.json"
    meta.write_text('{"metadata": {"title": "Post"}}', encoding="utf-8")

    proc = _run_api(api_base, state, "full", str(release_dir), str(meta))

    assert proc.returncode == 0
    assert state.published == []
    assert [name for name, _, _ in state.uploads] == [
        "my%20post.md",
        "00-hero.png",
        "01-fig1%20my%20chart%231.png",
    ]
    assert all(ct != "application/json" for _, ct, _ in state.uploads)
    assert state.metadata_put == {"metadata": {"title": "Post"}}
    assert "prereserved_doi=10.5281/zenodo.123" in proc.stdout


def test_publish_reports_version_and_concept_doi(zenodo_stub: tuple[str, _ZenodoStubState]) -> None:
    api_base, state = zenodo_stub

    proc = _run_api(api_base, state, "publish", "123")

    assert proc.returncode == 0
    assert state.published == ["123"]
    assert "doi=10.5281/zenodo.123" in proc.stdout
    assert "concept_doi=10.5281/zenodo.100" in proc.stdout
    assert "record_url=https://sandbox.zenodo.org/records/123" in proc.stdout


def test_newversion_files_and_delete_subcommands(zenodo_stub: tuple[str, _ZenodoStubState]) -> None:
    api_base, state = zenodo_stub

    newver = _run_api(api_base, state, "newversion", "123")
    listed = _run_api(api_base, state, "files", "123")
    deleted = _run_api(api_base, state, "delete", "123", "file-1")

    assert newver.returncode == 0
    assert "id=124" in newver.stdout
    assert listed.returncode == 0
    assert listed.stdout.strip() == "file-1 post.md"
    assert deleted.returncode == 0
    assert state.deleted == [("123", "file-1")]


def test_missing_arguments_return_usage_error(zenodo_stub: tuple[str, _ZenodoStubState]) -> None:
    api_base, state = zenodo_stub

    proc = _run_api(api_base, state, "upload")

    assert proc.returncode == 1
    assert "usage:" in proc.stderr
