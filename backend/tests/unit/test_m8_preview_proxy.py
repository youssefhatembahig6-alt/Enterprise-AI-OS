"""M8 preview proxy: the admin console's PATCH requests reach the API unchanged.

``ml/colab-m8-chat/preview_proxy.py`` serves the preview UI and forwards ``/api/*`` on one
loopback origin. These tests run its real handler against an HTTP upstream that records
each request, so they need neither Colab nor the backend.
"""

from __future__ import annotations

import http.client
import importlib.util
import json
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from email.message import Message
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

PROXY = Path(__file__).resolve().parents[3] / "ml" / "colab-m8-chat" / "preview_proxy.py"
USER_PATH = "/api/v1/admin/users/6f1c2a52-7c53-4a54-9d0e-0d6f3b8a1c11"
SOURCE_PATH = "/api/v1/admin/sources/b0b7f3de-2f0e-4f0f-8a55-5d1f3c9e7a22"


@dataclass
class Received:
    method: str
    path: str
    headers: Message
    body: bytes


@dataclass
class Preview:
    port: int
    status: int = 200  # what the upstream API answers next
    received: list[Received] = field(default_factory=list)

    def patch(self, path: str, body: bytes) -> tuple[int, Message, bytes]:
        """A PATCH as the preview page sends it: same origin, with Colab's cookie."""

        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        try:
            conn.request(
                "PATCH",
                path,
                body=body,
                headers={
                    "Origin": f"http://127.0.0.1:{self.port}",
                    "Authorization": "Bearer preview-test-token",
                    "Content-Type": "application/json",
                    "Cookie": "colab-session=not-for-the-api",
                },
            )
            response = conn.getresponse()
            return response.status, response.headers, response.read()
        finally:
            conn.close()


@contextmanager
def serving(handler: type[BaseHTTPRequestHandler]) -> Iterator[int]:
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server.server_address[1]
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=10)


@pytest.fixture
def preview(tmp_path: Path) -> Iterator[Preview]:
    spec = importlib.util.spec_from_file_location("preview_proxy", PROXY)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    (tmp_path / "index.html").write_text("<title>preview shell</title>")
    state = Preview(port=0)

    class Upstream(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:
            return

        def do_PATCH(self) -> None:
            body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
            state.received.append(Received(self.command, self.path, self.headers, body))
            answer = json.dumps({"upstream_status": state.status}).encode()
            self.send_response(state.status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(answer)))
            self.send_header("X-Request-ID", "upstream-request")
            self.end_headers()
            self.wfile.write(answer)

    with (
        serving(Upstream) as api_port,
        serving(module.make_handler(tmp_path, "127.0.0.1", api_port)) as port,
    ):
        state.port = port
        yield state


@pytest.mark.parametrize("status", [200, 403])
@pytest.mark.parametrize(
    ("path", "payload"),
    [(USER_PATH, {"status": "inactive"}), (SOURCE_PATH, {"status": "paused"})],
    ids=["user", "source"],
)
def test_admin_patch_is_forwarded_unchanged(
    preview: Preview, path: str, payload: dict[str, str], status: int
) -> None:
    preview.status = status
    body = json.dumps(payload).encode()
    got_status, headers, answer = preview.patch(path, body)

    (request,) = preview.received
    assert (request.method, request.path, request.body) == ("PATCH", path, body)
    assert request.headers["Authorization"] == "Bearer preview-test-token"
    assert request.headers["Content-Type"] == "application/json"
    assert request.headers["Content-Length"] == str(len(body))
    assert request.headers["Cookie"] is None  # Colab's cookie never reaches the API
    # The API's own verdict comes back, including a refusal.
    assert got_status == status
    assert json.loads(answer) == {"upstream_status": status}
    assert headers["Content-Type"] == "application/json"
    assert headers["X-Request-ID"] == "upstream-request"


def test_patch_outside_the_api_is_refused_locally(preview: Preview) -> None:
    status, _, _ = preview.patch("/admin/users", b"{}")
    assert status == 405
    assert preview.received == []
