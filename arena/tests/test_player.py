"""The model's player, on the real engine and server, with a stand-in for the model."""

import asyncio
import json
import os
import socket
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

pytest.importorskip("harbor", reason="needs the `run` extra")

import litellm  # noqa: E402
import uvicorn  # noqa: E402
from harbor.models.agent.context import AgentContext  # noqa: E402

from doomsdaybench.games import Engine, Games  # noqa: E402
from doomsdaybench.player import DoomsdayPlayer  # noqa: E402
from doomsdaybench.server import build  # noqa: E402

PROJECT = Path(__file__).resolve().parents[2]
TASK = {"seed": 1001, "difficulty": "existential"}


class Sandbox:
    """What the player asks of a sandbox: read the task, leave a note for the verifier."""

    def __init__(self):
        self.commands = []

    async def exec(self, command, **_):
        self.commands.append(command)
        return SimpleNamespace(stdout="{seed} {difficulty}\n".format(**TASK), stderr="", return_code=0)


@pytest.fixture(scope="module")
def games():
    engine = Engine(os.environ.get("GODOT", "godot"), PROJECT)
    games = Games(engine)
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    app = build(games).streamable_http_app(stateless_http=True, json_response=True)
    server = uvicorn.Server(uvicorn.Config(app, port=port, log_level="warning"))
    thread = threading.Thread(target=server.run)
    thread.start()
    while not server.started:
        time.sleep(0.05)
    os.environ["DOOMSDAY_SERVER"] = f"http://127.0.0.1:{port}"
    yield games
    server.should_exit = True
    thread.join()
    engine.close()


def play(tmp_path, monkeypatch, answer):
    asked = []
    real = litellm.acompletion

    async def stand_in(**request):
        asked.append(request)
        return await real(**request, mock_response=answer(len(asked)))

    monkeypatch.setattr(litellm, "acompletion", stand_in)
    sandbox, context = Sandbox(), AgentContext()
    player = DoomsdayPlayer(logs_dir=tmp_path, model_name="openai/stand-in")
    asyncio.run(player.run("", sandbox, context))
    return asked, sandbox, context


def test_the_model_sees_the_brief_and_the_report_and_nothing_else(games, tmp_path, monkeypatch):
    asked, sandbox, context = play(tmp_path, monkeypatch, lambda n: "not json" if n <= 2 else json.dumps({"stance": "build", "actions": []}))
    first, second = asked[0]["messages"], asked[1]["messages"]
    assert [m["role"] for m in first] == ["system", "user"]
    assert "tools" not in asked[0]
    assert first[0] == second[0]
    assert second[1]["content"].startswith(first[1]["content"]), "the unreadable first answer is asked for again"
    assert asked[0]["temperature"] == 0 and asked[0]["max_tokens"] == 1200

    trajectory = json.loads((tmp_path / "trajectory.json").read_text(encoding="utf-8"))
    assert sum(s["source"] == "agent" for s in trajectory["steps"]) == len(asked)
    assert trajectory["final_metrics"]["total_completion_tokens"] == context.n_output_tokens > 0

    played = json.loads(sandbox.commands[-1].split("'")[1])
    result = games.result(played["game_id"])
    assert result["invalid_responses"] == 1, "one decision was lost: the answer and its repair"
    assert {key: result[key] for key in TASK} == TASK
    assert result["score"] == 0


def test_a_failed_model_call_leaves_no_trajectory_to_score(games, tmp_path, monkeypatch):
    def answer(n):
        if n == 3:
            raise litellm.AuthenticationError("no key", "openai", "stand-in")
        return json.dumps({"stance": "build", "actions": []})

    with pytest.raises(litellm.AuthenticationError):
        play(tmp_path, monkeypatch, answer)
    assert not (tmp_path / "trajectory.json").exists()
