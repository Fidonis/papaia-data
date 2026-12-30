"""Scripted test model behind the model gateway's interface (d&a 4 "Prüfmodell", KE-23).

A local HTTP server on 127.0.0.1 that speaks `POST /v1/chat/completions` and
`GET /v1/models`, answers from a script instead of a model and records every
request in the recording format of the kit's test model (one object per
request: `seq`, `at`, `method`, `path`, `key_id`, `headers`, `body`, `mode`,
`status`), so the kit's model suite can check the recording. The presented key
is never recorded, only the first 16 hex digits of its SHA-256.

Script: rules `(pattern, reply)` matched against the last user message, first
match answers; `default` otherwise. Replies:

- `Text(content)`: a chat completion with this message content
- `Status(code)`: an error answer with this HTTP status
- `NoResponseFormat(then, code)`: `code` (400) for a request with `response_format`, else `then`
- `NoPattern(then)`: 502 for a request whose schema has a `pattern`, as a gateway answers
  when its provider refuses the schema, else `then`
- `Slow(seconds, then)`: `then` after a delay
- `Drip(interval, then)`: `then`, its body sent in small pieces, one per interval

The server counts the requests in flight, so a test can check the most it saw
at the same time. Synthetic data only; never part of the image.
"""

from __future__ import annotations

import hashlib
import json
import re
import threading
import time
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

_SECRET_HEADER = re.compile(r"auth|key|token|secret|cookie|session|password", re.IGNORECASE)


@dataclass(frozen=True)
class Text:
    content: str


@dataclass(frozen=True)
class Status:
    code: int


@dataclass(frozen=True)
class NoResponseFormat:
    then: Reply
    code: int = 400


@dataclass(frozen=True)
class NoPattern:
    then: Reply


@dataclass(frozen=True)
class Slow:
    seconds: float
    then: Reply


@dataclass(frozen=True)
class Drip:
    interval: float
    then: Reply


type Reply = Text | Status | NoResponseFormat | NoPattern | Slow | Drip

_DRIP_PIECE = 16


def proposal(metric: str | None, dimension: str | None, *, abstain: bool = False) -> Text:
    """A well-formed suggestion document as message content."""
    document = {"kennzahl": metric, "dimension": dimension, "enthaltung": abstain}
    return Text(json.dumps(document))


def key_id(authorization: str | None) -> str | None:
    if not authorization or not authorization.startswith("Bearer "):
        return None
    digest = hashlib.sha256(authorization.removeprefix("Bearer ").encode()).hexdigest()
    return f"sha256:{digest[:16]}"


def _completion(content: str) -> dict[str, Any]:
    return {
        "id": "chatcmpl-test",
        "object": "chat.completion",
        "created": 0,
        "model": "pruefmodell-a",
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": content},
                "finish_reason": "stop",
            }
        ],
        "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
    }


@dataclass
class ScriptModel:
    rules: list[tuple[str, Reply]] = field(default_factory=list)
    default: Reply = field(default_factory=lambda: proposal(None, None, abstain=True))
    models: Sequence[str] = ("papaia-structured",)
    recording: list[dict[str, Any]] = field(default_factory=list)
    in_flight: int = 0
    most_in_flight: int = 0
    url: str = ""
    _lock: threading.Lock = field(default_factory=threading.Lock)

    def reply_for(self, body: dict[str, Any]) -> Reply:
        users = [m for m in body.get("messages", []) if m.get("role") == "user"]
        last = str(users[-1].get("content", "")) if users else ""
        for pattern, reply in self.rules:
            if re.search(pattern, last):
                return reply
        return self.default

    def chats(self) -> list[dict[str, Any]]:
        return [row for row in self.recording if row["path"] == "/v1/chat/completions"]

    def ndjson(self) -> bytes:
        return "".join(json.dumps(row) + "\n" for row in self.recording).encode()

    def _record(self, row: dict[str, Any]) -> None:
        with self._lock:
            row["seq"] = len(self.recording) + 1
            self.recording.append(row)

    def _enter(self) -> None:
        with self._lock:
            self.in_flight += 1
            self.most_in_flight = max(self.most_in_flight, self.in_flight)

    def _leave(self) -> None:
        with self._lock:
            self.in_flight -= 1

    def answer(self, reply: Reply, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        while True:
            if isinstance(reply, Slow):
                time.sleep(reply.seconds)
                reply = reply.then
            elif isinstance(reply, NoResponseFormat):
                if "response_format" in body:
                    error = {"message": "response_format not supported", "type": "bad_request"}
                    return reply.code, {"error": error}
                reply = reply.then
            elif isinstance(reply, NoPattern):
                if '"pattern"' in json.dumps(body.get("response_format")):
                    return 502, {"error": {"message": "upstream error", "type": "server_error"}}
                reply = reply.then
            elif isinstance(reply, Drip):
                reply = reply.then
            elif isinstance(reply, Status):
                return reply.code, {"error": {"message": "scripted", "type": "server_error"}}
            else:
                return 200, _completion(reply.content)


def _handler(model: ScriptModel) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:  # noqa: A002
            return

        def _send(self, status: int, document: object, interval: float = 0.0) -> None:
            data = json.dumps(document).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            if not interval:
                self.wfile.write(data)
                return
            for start in range(0, len(data), _DRIP_PIECE):
                self.wfile.write(data[start : start + _DRIP_PIECE])
                self.wfile.flush()
                time.sleep(interval)

        def _row(self, body: object, status: int) -> dict[str, Any]:
            headers = {
                name.lower(): value[:256]
                for name, value in self.headers.items()
                if not _SECRET_HEADER.search(name)
                and name.lower() in ("content-type", "accept", "x-papaia-correlation-id")
            }
            moment = datetime.now(UTC)
            return {
                "at": moment.strftime("%Y-%m-%dT%H:%M:%S.") + f"{moment.microsecond // 1000:03d}Z",
                "method": self.command,
                "path": self.path,
                "key_id": key_id(self.headers.get("Authorization")),
                "headers": headers,
                "body": body,
                "mode": "normal",
                "status": status,
            }

        def do_GET(self) -> None:  # noqa: N802 - name of the base class
            if self.path != "/v1/models":
                self._record_and_send(None, 404, {"error": {"type": "not_found"}})
                return
            listed = {
                "object": "list",
                "data": [{"id": m, "object": "model"} for m in model.models],
            }
            self._record_and_send(None, 200, listed)

        def do_POST(self) -> None:  # noqa: N802 - name of the base class
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length)
            try:
                body = json.loads(raw)
            except ValueError:
                body = None
            if self.path != "/v1/chat/completions" or not isinstance(body, dict):
                self._record_and_send(body, 400, {"error": {"type": "bad_request"}})
                return
            reply, interval = model.reply_for(body), 0.0
            if isinstance(reply, Drip):
                reply, interval = reply.then, reply.interval
            model._enter()
            try:
                status, answer = model.answer(reply, body)
            finally:
                model._leave()
            self._record_and_send(body, status, answer, interval)

        def _record_and_send(
            self, body: object, status: int, answer: object, interval: float = 0.0
        ) -> None:
            model._record(self._row(body, status))
            try:
                self._send(status, answer, interval)
            except (BrokenPipeError, ConnectionResetError):
                return

    return Handler


@contextmanager
def running(model: ScriptModel) -> Iterator[ScriptModel]:
    """The test model served on 127.0.0.1 (a free port) while the block runs."""
    server = ThreadingHTTPServer(("127.0.0.1", 0), _handler(model))
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    model.url = f"http://127.0.0.1:{server.server_address[1]}/v1"
    try:
        yield model
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
