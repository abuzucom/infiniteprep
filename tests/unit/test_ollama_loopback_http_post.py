"""The default Ollama POST against a real loopback server: body, headers, and HTTP errors."""

from __future__ import annotations

import json
import threading
import urllib.error
from collections.abc import Iterator
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import pytest

from infiniteprep.adapters.llm.ollama_openai import OllamaOpenAIReasoningAdapter

LOOPBACK = "127.0.0.1"
# A structurally fake key. Only the loopback server in this module receives it.
STUB_KEY = "synthetic-key"
CHAT_PATH = "/v1/chat/completions"
OK_STATUS = 200
SERVER_ERROR_STATUS = 500
JOIN_TIMEOUT_SEC = 5.0
# shutdown() waits for the next poll. The default 0.5 s poll would add that wait.
SERVER_POLL_SEC = 0.01
JSON_CONTENT_TYPE = "application/json"
CANDIDATE_ID = "cand-1"
CANDIDATE_VALUE = "Deep Dish"
MODEL_RATIONALE = "Matches the fingerprint candidate."
# Code point of LATIN SMALL LETTER E WITH ACUTE. The body encoding must carry it intact.
E_ACUTE_CODE_POINT = 0xE9
NON_ASCII_TEXT = "Caf" + chr(E_ACUTE_CODE_POINT)
EVIDENCE_PACKET: dict[str, Any] = {
    "field_name": "artist",
    "allowed_candidates": [{"id": CANDIDATE_ID, "value": CANDIDATE_VALUE}],
}
CHAT_REPLY: dict[str, Any] = {
    "choices": [
        {
            "message": {
                "content": json.dumps(
                    {
                        "selected_candidate_id": CANDIDATE_ID,
                        "proposed_value": CANDIDATE_VALUE,
                        "rationale": MODEL_RATIONALE,
                    }
                )
            }
        }
    ]
}


@dataclass
class RecordedRequest:
    """One request as the loopback server received it."""

    method: str
    path: str
    headers: dict[str, str]
    body: bytes


@dataclass
class LoopbackServerState:
    """The reply the server sends and the requests it received."""

    status: int = OK_STATUS
    reply: dict[str, Any] = field(default_factory=lambda: dict(CHAT_REPLY))
    requests: list[RecordedRequest] = field(default_factory=list)


class _ChatHandler(BaseHTTPRequestHandler):
    """Record each POST and answer with the configured status and JSON reply."""

    state: LoopbackServerState

    def do_POST(self) -> None:
        """Record the request and send the configured reply."""
        length = int(self.headers.get("Content-Length", "0"))
        body = self.rfile.read(length)
        self.state.requests.append(
            RecordedRequest(
                method=self.command,
                path=self.path,
                headers=dict(self.headers.items()),
                body=body,
            )
        )
        payload = json.dumps(self.state.reply).encode("utf-8")
        self.send_response(self.state.status)
        self.send_header("Content-Type", JSON_CONTENT_TYPE)
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, *_args: Any) -> None:
        """Keep test output quiet."""


@pytest.fixture
def chat_server(
    monkeypatch: pytest.MonkeyPatch,
) -> Iterator[tuple[str, LoopbackServerState]]:
    """Run a loopback chat server and yield its base URL and recorded state.

    An environment proxy would route the loopback request away from the server. The
    opener checks the bypass list at request time. The loopback host goes on that list.
    """
    monkeypatch.setenv("NO_PROXY", f"{LOOPBACK},localhost")
    monkeypatch.setenv("no_proxy", f"{LOOPBACK},localhost")
    state = LoopbackServerState()
    handler = type("Handler", (_ChatHandler,), {"state": state})
    server = ThreadingHTTPServer((LOOPBACK, 0), handler)
    thread = threading.Thread(
        target=server.serve_forever, kwargs={"poll_interval": SERVER_POLL_SEC}, daemon=True
    )
    thread.start()
    try:
        yield f"http://{LOOPBACK}:{server.server_address[1]}/v1", state
    finally:
        server.shutdown()
        server.server_close()
        thread.join(JOIN_TIMEOUT_SEC)


def _adapter(base_url: str) -> OllamaOpenAIReasoningAdapter:
    """Return an adapter that sends through its own default POST function."""
    return OllamaOpenAIReasoningAdapter(base_url=base_url, api_key=STUB_KEY)


def test_default_post_sends_json_body(chat_server: tuple[str, LoopbackServerState]) -> None:
    """The POST body is the UTF-8 JSON encoding of the request body."""
    base_url, state = chat_server
    body = {"model": "qwen2.5:3b", "messages": [{"role": "user", "content": NON_ASCII_TEXT}]}

    reply = _adapter(base_url)._default_http_post_json(f"{base_url}/chat/completions", body)

    assert reply == CHAT_REPLY
    [request] = state.requests
    assert request.method == "POST"
    assert request.path == CHAT_PATH
    assert json.loads(request.body.decode("utf-8")) == body


def test_default_post_sends_bearer_header(chat_server: tuple[str, LoopbackServerState]) -> None:
    """The request carries the JSON content type and the Bearer key."""
    base_url, state = chat_server

    _adapter(base_url)._default_http_post_json(f"{base_url}/chat/completions", {"model": "m"})

    [request] = state.requests
    headers = {name.lower(): value for name, value in request.headers.items()}
    assert headers["content-type"] == JSON_CONTENT_TYPE
    assert headers["authorization"] == f"Bearer {STUB_KEY}"


def test_default_post_omits_missing_key(chat_server: tuple[str, LoopbackServerState]) -> None:
    """An adapter without a key sends no Authorization header."""
    base_url, state = chat_server
    adapter = OllamaOpenAIReasoningAdapter(base_url=base_url)

    adapter._default_http_post_json(f"{base_url}/chat/completions", {"model": "m"})

    [request] = state.requests
    assert "authorization" not in {name.lower() for name in request.headers}


def test_default_post_raises_http_error(chat_server: tuple[str, LoopbackServerState]) -> None:
    """A server error status raises HTTPError with that status."""
    base_url, state = chat_server
    state.status = SERVER_ERROR_STATUS

    with pytest.raises(urllib.error.HTTPError) as raised:
        _adapter(base_url)._default_http_post_json(f"{base_url}/chat/completions", {})

    assert raised.value.code == SERVER_ERROR_STATUS


def test_arbitrate_through_loopback_validates(
    chat_server: tuple[str, LoopbackServerState],
) -> None:
    """Arbitration over the default POST returns the validated candidate."""
    base_url, state = chat_server

    result = _adapter(base_url).arbitrate(EVIDENCE_PACKET)

    assert result == {
        "selected_candidate_id": CANDIDATE_ID,
        "proposed_value": CANDIDATE_VALUE,
        "rationale": MODEL_RATIONALE,
    }
    [request] = state.requests
    sent = json.loads(request.body.decode("utf-8"))
    assert sent["model"] == _adapter(base_url).model
    assert json.loads(sent["messages"][1]["content"]) == EVIDENCE_PACKET


def test_arbitrate_http_error_falls_back(chat_server: tuple[str, LoopbackServerState]) -> None:
    """A server error status becomes the adapter fallback result with no selection."""
    base_url, state = chat_server
    state.status = SERVER_ERROR_STATUS

    result = _adapter(base_url).arbitrate(EVIDENCE_PACKET)

    assert result["selected_candidate_id"] is None
    assert result["proposed_value"] is None
    assert "HTTPError" in result["rationale"]
    assert len(state.requests) == 1
