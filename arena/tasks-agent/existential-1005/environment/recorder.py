"""Stands between an agent and OpenRouter, and writes down what each model call really used and cost. It passes every call
through as it is, holds the key, which the agent never sees, and runs in its own container on the standard library alone."""

from __future__ import annotations

import http.client
import json
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

CALLS = Path("/calls.jsonl")
# About one connection, or changed on the way: not passed on.
SKIPPED = {"host", "connection", "keep-alive", "transfer-encoding", "content-length", "accept-encoding", "authorization", "x-api-key"}
LOCK = threading.Lock()


def line(status: int, asked: bytes, answered: bytes, seconds: float) -> dict[str, Any]:
    """One call as the provider reported it. What it did not say is null, never 0."""
    found: dict[str, Any] = {}
    # An answer in one piece, or a stream of `data:` lines, whose last ones have the usage.
    chunks = [answered] if answered.lstrip().startswith(b"{") else [p[5:] for p in answered.split(b"\n") if p.startswith(b"data:")]
    for chunk in chunks:
        try:
            said = json.loads(chunk)
        except ValueError:
            continue
        if isinstance(said, dict):
            found.update({key: said[key] for key in ("id", "model", "provider", "usage") if said.get(key)})
    try:
        wanted = json.loads(asked).get("model")
    except (ValueError, AttributeError):
        wanted = None
    usage = found.get("usage") or {}
    read, written = usage.get("prompt_tokens_details") or {}, usage.get("completion_tokens_details") or {}
    return {
        "id": found.get("id"), "model": wanted, "served": found.get("model"), "provider": found.get("provider"), "status": status,
        "input_tokens": usage.get("prompt_tokens"), "cached_tokens": read.get("cached_tokens"),
        "output_tokens": usage.get("completion_tokens"), "reasoning_tokens": written.get("reasoning_tokens"),
        "cost_usd": usage.get("cost"), "seconds": round(seconds, 3),
    }


def totals(calls: list[dict[str, Any]]) -> dict[str, Any]:
    """What the calls add up to, as Harbor names it. One answered call without a cost leaves the sum unknown: a part is not a total."""
    answered = [c for c in calls if c["status"] == 200]
    add = lambda key: sum(c[key] or 0 for c in answered)  # noqa: E731
    return {
        "n_input_tokens": add("input_tokens"), "n_cache_tokens": add("cached_tokens"), "n_output_tokens": add("output_tokens"),
        "cost_usd": add("cost_usd") if answered and all(c["cost_usd"] is not None for c in answered) else None,
    }


class Recorder(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    calls = CALLS

    # Nothing but POST: what else the key opens, such as the account's own pages, is not the agent's business.
    def do_POST(self) -> None:
        began, asked = time.monotonic(), self.rfile.read(int(self.headers.get("Content-Length") or 0))
        upstream = urlsplit(os.environ.get("UPSTREAM") or "https://openrouter.ai")
        connect = http.client.HTTPSConnection if upstream.scheme == "https" else http.client.HTTPConnection
        headers = {k: v for k, v in self.headers.items() if k.lower() not in SKIPPED}
        headers["Authorization"] = f"Bearer {os.environ.get('OPENROUTER_API_KEY', '')}"
        link, answered, status = connect(upstream.netloc, timeout=900), [], 502
        self.close_connection = True
        try:
            link.request("POST", self.path, asked or None, headers)
            reply = link.getresponse()
            status = reply.status
            self.send_response_only(status)
            for key, value in reply.getheaders():
                if key.lower() not in SKIPPED:
                    self.send_header(key, value)
            self.send_header("Connection", "close")
            self.end_headers()
            while chunk := reply.read1(65536):
                answered.append(chunk)
                self.wfile.write(chunk)
                self.wfile.flush()
        except (OSError, http.client.HTTPException) as error:
            if not answered and status == 502:
                self.send_error(502, f"the recorder could not reach the provider: {type(error).__name__}")
        finally:
            link.close()
            self.record(line(status, asked, b"".join(answered), time.monotonic() - began))

    def record(self, call: dict[str, Any]) -> None:
        with LOCK, self.calls.open("a", encoding="utf-8") as log:
            log.write(json.dumps(call) + "\n")

    def log_message(self, *args: Any) -> None:
        pass


if __name__ == "__main__":
    CALLS.touch()
    ThreadingHTTPServer(("0.0.0.0", 80), Recorder).serve_forever()
