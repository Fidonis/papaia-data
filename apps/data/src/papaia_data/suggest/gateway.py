"""Data's client of the platform's model gateway (architecture M-01 to M-03, W-19; DAT-26).

One route, one alias, one key:

- `POST <address>/chat/completions` only, with the alias `papaia-structured`
  (declared under `models.needs` of the manifest entry `data.console`); never a
  model or provider name, no library of a provider. Which model answers is the
  gateway's configuration: moving the alias needs no change of Data (DAT-26-A1).
- `Authorization: Bearer <module key>`: the key the core makes for Data and
  hands over as a file (`DATA_MODEL_KEY_FILE`); never the gateway's main key,
  never a person's token, no person reference in the request (M-03, PLT-67).
- Request fields: `model`, `messages` (`system` and `user`, text only),
  `temperature`, `max_tokens` and `response_format` of type `json_schema`. A
  gateway that answers a request with `response_format` with 400 or 502 is
  asked once more without it, within the same time limit; 502 is how a gateway
  passes on that the provider refused the format. The answer is checked locally
  either way (M-03, DAT-26-A2).
- At most `MAX_CONCURRENT` requests at the same time, for the whole service
  (DAT-26-A5). `ask` is a coroutine: a request waits for a slot in the event
  loop, without a thread; only the two requests that hold a slot run on
  threads of their own limiter, never on the worker threads the source calls,
  Studio's fetch and the archive share. Waiting for a slot, the request and its
  one repeat together end at `TIMEOUT` seconds, however slowly the gateway
  sends (DAT-26-A3).

Answers are read strictly: status 200 and a JSON body with a text in
`choices[0].message.content`, at most `MAX_RESPONSE` bytes, no redirect, no
proxy (`http.client`, which follows neither). Everything else raises
`OSError` with a fixed text; the caller falls back to the choice by hand.
Neither the key nor any content is logged.
"""

from __future__ import annotations

import http.client
import json
import logging
import re
import socket
import ssl
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any, Final, Protocol
from urllib.parse import urlsplit

import anyio
import anyio.to_thread

__all__ = [
    "ALIAS",
    "MAX_CONCURRENT",
    "TIMEOUT",
    "ModelGateway",
    "ModelTransport",
    "load",
]

log = logging.getLogger("papaia_data.suggest")

# The platform alias for structured output (architecture M-01); the manifest
# declares it with the features this client uses.
ALIAS: Final = "papaia-structured"
MAX_CONCURRENT: Final = 2
TIMEOUT: Final = 20.0
MAX_TOKENS: Final = 200
MAX_RESPONSE: Final = 64 * 1024
MAX_KEY: Final = 512
_KEY: Final = re.compile(r"[\x21-\x7e]+")
# The answers of a gateway whose provider may have refused `response_format`.
_FORMAT_REFUSED: Final = frozenset({400, 502})


class ModelTransport(Protocol):
    def post_json(
        self, url: str, body: bytes, headers: Mapping[str, str], timeout: float
    ) -> tuple[int, bytes]: ...


class _HttpTransport:
    """POST of a JSON body within `timeout` seconds in total; no redirect, no proxy.

    The socket timeout bounds each step; a timer shuts the connection down when
    the whole time is up, so a gateway that sends slowly cannot hold the request.
    """

    def post_json(
        self, url: str, body: bytes, headers: Mapping[str, str], timeout: float
    ) -> tuple[int, bytes]:
        deadline = time.monotonic() + timeout
        parts = urlsplit(url)
        host = parts.hostname or ""
        connection: http.client.HTTPConnection
        if parts.scheme == "https":
            tls = ssl.create_default_context()
            connection = http.client.HTTPSConnection(host, parts.port, timeout=timeout, context=tls)
        else:
            connection = http.client.HTTPConnection(host, parts.port, timeout=timeout)
        expired = threading.Event()
        try:
            connection.connect()
            # The connection hands its socket to the response; keep it for the timer.
            watchdog = threading.Timer(
                max(deadline - time.monotonic(), 0.0), _cut, (connection.sock, expired)
            )
            watchdog.daemon = True
            watchdog.start()
            try:
                connection.request("POST", parts.path or "/", body=body, headers=dict(headers))
                with connection.getresponse() as response:
                    status, answer = int(response.status), _read(response)
            except (http.client.HTTPException, ValueError, OSError):
                if expired.is_set():
                    raise TimeoutError("model gateway did not answer in time") from None
                raise
            finally:
                watchdog.cancel()
            if expired.is_set():
                # The timer cut the answer short: what was read is not the answer.
                raise TimeoutError("model gateway did not answer in time")
            return status, answer
        except (http.client.HTTPException, ValueError):
            raise OSError("malformed answer of the model gateway") from None
        finally:
            connection.close()


def _cut(sock: socket.socket, expired: threading.Event) -> None:
    """End the connection at the deadline; a blocked read returns at once."""
    expired.set()
    try:
        sock.shutdown(socket.SHUT_RDWR)
    except OSError:
        return


def _read(response: Any) -> bytes:
    body = response.read(MAX_RESPONSE + 1)
    if not isinstance(body, bytes) or len(body) > MAX_RESPONSE:
        raise OSError("answer of the model gateway too large")
    return body


def _address(url: str) -> str:
    try:
        parts = urlsplit(url)
    except ValueError:
        raise ValueError("model gateway address is not a URL") from None
    if parts.scheme not in ("http", "https") or not parts.hostname or "@" in parts.netloc:
        raise ValueError("model gateway address must be http(s)://host[:port]/path")
    if parts.query or parts.fragment:
        raise ValueError("model gateway address must not carry a query or a fragment")
    return url.rstrip("/") + "/chat/completions"


class ModelGateway:
    """Asks the alias for one answer; `ask` raises `OSError` when there is none."""

    def __init__(
        self,
        url: str,
        key: str,
        *,
        transport: ModelTransport | None = None,
        timeout: float = TIMEOUT,
        concurrent: int = MAX_CONCURRENT,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if not key or len(key) > MAX_KEY or not _KEY.fullmatch(key):
            raise ValueError("model key must be 1 to 512 printable characters without spaces")
        self._url = _address(url)
        self._key = key
        self._transport = transport or _HttpTransport()
        self._timeout = timeout
        # Own threads for the requests that hold a slot; waiting costs no thread.
        self._slots = anyio.CapacityLimiter(concurrent)
        self._clock = clock

    def __repr__(self) -> str:
        return f"ModelGateway(url={self._url!r})"

    async def ask(
        self, messages: Sequence[Mapping[str, str]], schema: Mapping[str, Any] | None = None
    ) -> str:
        """The message content of the alias' answer; with `schema`, asked as structured output."""
        deadline = self._clock() + self._timeout
        with anyio.move_on_after(self._timeout):
            return await anyio.to_thread.run_sync(
                self._ask, messages, schema, deadline, limiter=self._slots
            )
        raise OSError("model gateway busy or did not answer in time")

    def _ask(
        self,
        messages: Sequence[Mapping[str, str]],
        schema: Mapping[str, Any] | None,
        deadline: float,
    ) -> str:
        request: dict[str, Any] = {
            "model": ALIAS,
            "messages": [dict(m) for m in messages],
            "temperature": 0,
            "max_tokens": MAX_TOKENS,
        }
        if schema is not None:
            request["response_format"] = {
                "type": "json_schema",
                "json_schema": {
                    "name": schema["name"],
                    "schema": schema["schema"],
                    "strict": True,
                },
            }
        status, answer = self._post(request, deadline)
        if status in _FORMAT_REFUSED and "response_format" in request:
            # The gateway or its provider may not take the format: once without it.
            del request["response_format"]
            status, answer = self._post(request, deadline)
        if status != 200:  # noqa: PLR2004 - HTTP status
            raise OSError(f"model gateway answered {status}")
        return _content(answer)

    def _post(self, request: Mapping[str, Any], deadline: float) -> tuple[int, bytes]:
        left = deadline - self._clock()
        if left <= 0:
            raise OSError("model gateway did not answer in time")
        headers = {
            "Authorization": f"Bearer {self._key}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        }
        body = json.dumps(request, ensure_ascii=False, separators=(",", ":")).encode()
        try:
            return self._transport.post_json(self._url, body, headers, left)
        except TimeoutError:
            raise OSError("model gateway did not answer in time") from None


def _content(answer: bytes) -> str:
    try:
        document = json.loads(answer)
        content = document["choices"][0]["message"]["content"]
    except (ValueError, UnicodeDecodeError, KeyError, IndexError, TypeError):
        raise OSError("answer of the model gateway is not a chat completion") from None
    if not isinstance(content, str):
        raise OSError("answer of the model gateway has no text")
    return content


def load(url: str | None, key_file: Path) -> ModelGateway | None:
    """The client from the settings; None (choice by hand only) without address or usable key.

    A missing or unusable key is not a reason to stop: every function without a
    model keeps working (PLT-41-A6). The log names the file, never its content.
    """
    if url is None:
        log.info("model gateway: no address set; suggestions are off")
        return None
    try:
        key = key_file.read_text(encoding="ascii").strip()
    except (OSError, UnicodeDecodeError):
        log.warning("model gateway: key file %s not readable; suggestions are off", key_file)
        return None
    try:
        return ModelGateway(url, key)
    except ValueError as exc:
        log.warning("model gateway: %s (file %s); suggestions are off", exc, key_file)
        return None
