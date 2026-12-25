"""The recorder between an agent and OpenRouter: it passes calls through untouched and writes down what they cost."""

import json
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from doomsdaybench.agent_task.recorder import Recorder, totals

USAGE = {
    "prompt_tokens": 100, "completion_tokens": 30, "cost": 0.002,
    "prompt_tokens_details": {"cached_tokens": 80}, "completion_tokens_details": {"reasoning_tokens": 20},
}
WHOLE = json.dumps({"id": "gen-1", "model": "maker/model-0612", "provider": "Maker", "usage": USAGE}).encode()
STREAM = (
    b': OPENROUTER PROCESSING\n\ndata: {"id": "gen-2", "model": "maker/model-0612", "choices": [{"delta": {"content": "h\xc3\xa9"}}], "usage": null}\n\n'
    b"data: " + json.dumps({"id": "gen-2", "choices": [], "usage": USAGE}).encode() + b"\n\ndata: [DONE]\n\n"
)


class Provider(BaseHTTPRequestHandler):
    seen: list = []

    def do_POST(self):
        asked = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.seen.append((self.path, self.headers["Authorization"], asked))
        status, body = {"stream": (200, STREAM), "limit": (429, b'{"error": {"code": 429}}')}.get(asked["say"], (200, WHOLE))
        self.send_response(status)
        self.send_header("X-Test", "kept")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


def serve(handler):
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f"http://127.0.0.1:{server.server_port}"


@pytest.fixture
def recorder(tmp_path, monkeypatch):
    provider, upstream = serve(Provider)
    monkeypatch.setenv("UPSTREAM", upstream)
    monkeypatch.setenv("OPENROUTER_API_KEY", "real")
    monkeypatch.setattr(Recorder, "calls", tmp_path / "calls.jsonl")
    monkeypatch.setattr(Provider, "seen", [])
    server, address = serve(Recorder)

    def ask(say, model="maker/model"):
        body = json.dumps({"model": model, "say": say}).encode()
        request = urllib.request.Request(f"{address}/api/v1/chat/completions", body, {"Authorization": "Bearer placeholder"})
        try:
            with urllib.request.urlopen(request, timeout=10) as reply:
                return reply.status, reply.headers["X-Test"], reply.read()
        except urllib.error.HTTPError as error:
            return error.code, error.headers["X-Test"], error.read()

    def calls(count):
        # A line is written once its reply is out, so the last one may take a moment.
        log, deadline = tmp_path / "calls.jsonl", time.monotonic() + 10
        while not log.exists() or len(lines := log.read_text(encoding="utf-8").splitlines()) < count:
            assert time.monotonic() < deadline
            time.sleep(0.01)
        return [json.loads(line) for line in lines]

    ask.calls = calls
    ask.provider, ask.address = provider, address
    yield ask
    for each in (server, provider):
        each.shutdown()
        each.server_close()


def test_calls_pass_through_and_are_written_down(recorder):
    assert recorder("whole") == (200, "kept", WHOLE)
    assert recorder("stream") == (200, "kept", STREAM)
    assert Provider.seen[0] == ("/api/v1/chat/completions", "Bearer real", {"model": "maker/model", "say": "whole"})
    for call in recorder.calls(2):
        assert (call["model"], call["served"], call["status"]) == ("maker/model", "maker/model-0612", 200)
        assert (call["input_tokens"], call["cached_tokens"], call["output_tokens"], call["reasoning_tokens"]) == (100, 80, 30, 20)
        assert call["cost_usd"] == 0.002


def test_the_key_opens_nothing_else(recorder):
    with pytest.raises(urllib.error.HTTPError, match="501"):
        urllib.request.urlopen(f"{recorder.address}/api/v1/key", timeout=10)
    assert not Provider.seen


def test_a_refused_call_costs_nothing_and_hides_nothing(recorder):
    assert recorder("limit")[0] == 429
    recorder("whole")
    refused, answered = recorder.calls(2)
    assert (refused["status"], refused["cost_usd"]) == (429, None)
    assert totals([refused, answered]) == {"n_input_tokens": 100, "n_cache_tokens": 80, "n_output_tokens": 30, "cost_usd": 0.002}


def test_a_cost_nobody_told_is_unknown_and_not_zero(recorder):
    recorder("whole")
    (call,) = recorder.calls(1)
    assert totals([call, {**call, "cost_usd": None}])["cost_usd"] is None
    assert totals([])["cost_usd"] is None


def test_a_provider_out_of_reach_is_an_error_the_agent_sees(recorder):
    recorder.provider.shutdown()
    recorder.provider.server_close()
    assert recorder("whole")[0] == 502
    assert recorder.calls(1)[0]["status"] == 502
