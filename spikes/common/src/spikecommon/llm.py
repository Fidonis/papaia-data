"""Minimal client for the language model gateway of the M0 spikes.

Talks to a chat-completions compatible endpoint (the platform's model gateway)
with the standard library only. Configuration from the environment:
DATA_LLM_BASE_URL, DATA_LLM_API_KEY, DATA_LLM_MODELS (comma separated).
Without a base URL the spikes report "prepared, not measured".
"""

from __future__ import annotations

import json
import os
import time
import urllib.request
from dataclasses import dataclass


@dataclass(frozen=True)
class Gateway:
    base_url: str
    api_key: str
    models: tuple[str, ...]

    @staticmethod
    def from_env() -> Gateway | None:
        base = os.environ.get("DATA_LLM_BASE_URL", "").rstrip("/")
        if not base:
            return None
        models = tuple(m.strip() for m in os.environ.get("DATA_LLM_MODELS", "").split(",") if m.strip())
        return Gateway(base, os.environ.get("DATA_LLM_API_KEY", ""), models)

    def chat(self, model: str, messages: list[dict[str, str]], temperature: float = 0.0, timeout: float = 300) -> tuple[str, float]:
        body = json.dumps({"model": model, "messages": messages, "temperature": temperature}).encode()
        req = urllib.request.Request(
            f"{self.base_url}/v1/chat/completions",
            data=body,
            headers={"Content-Type": "application/json", "Authorization": f"Bearer {self.api_key}"},
        )
        t0 = time.perf_counter()
        with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 - configured gateway only
            data = json.load(resp)
        return data["choices"][0]["message"]["content"], time.perf_counter() - t0


NOT_MEASURED = {
    "status": "vorbereitet, nicht gemessen",
    "reason": "kein Sprachmodell-Endpunkt konfiguriert (DATA_LLM_BASE_URL leer)",
}
