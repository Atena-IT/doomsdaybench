"""The agent's sandbox: what its keeper writes, on the real engine."""

import json
import os
import re
import threading
import time
from pathlib import Path

import pytest
import yaml

from doomsdaybench import replay
from doomsdaybench.agent_task import keeper
from doomsdaybench.games import Engine, Games

PROJECT = Path(__file__).resolve().parents[2]
ARENA = PROJECT / "arena"
START = json.dumps({"stance": "spread", "actions": [{"do": "origin", "region": "usa"}, {"do": "buy", "node": "cloud_federation"}]})
WAIT = json.dumps({"stance": "build", "actions": []})


@pytest.fixture(scope="module")
def games():
    engine = Engine(os.environ.get("GODOT", "godot"), PROJECT)
    yield Games(engine)
    engine.close()


class Sandbox:
    """The two folders, with a keeper at work between them and the real game."""

    def __init__(self, games, folder, monkeypatch):
        self.game, self.outbox, self.reports = folder / "game", folder / "outbox", []
        self.outbox.mkdir(parents=True)
        monkeypatch.setenv("DOOMSDAY_SEED", "1001")
        monkeypatch.setenv("DOOMSDAY_DIFFICULTY", "existential")
        # Windows refuses to replace a file while it is read; the sandbox is Linux, which does not mind.
        self.lock, write = threading.Lock(), keeper.write

        def locked(*args):
            with self.lock:
                write(*args)

        monkeypatch.setattr(keeper, "write", locked)

        def ask(path, **body):
            parts = path.strip("/").split("/")
            if len(parts) == 1:
                state = games.start(**body)
            else:
                state = games.submit(parts[1], **body) if parts[2] == "moves" else games.result(parts[1])
            if state.get("report") and not state.get("unreadable"):
                self.reports.append(state["report"])
            return state

        self.thread = threading.Thread(target=keeper.keep, args=(self.game, self.outbox, ask, 0.002), daemon=True)
        self.thread.start()
        self.until(lambda: (self.game / "status.json").exists())

    def until(self, done):
        deadline = time.monotonic() + 30
        while not done():
            assert time.monotonic() < deadline and self.thread.is_alive()
            time.sleep(0.002)

    @property
    def status(self):
        with self.lock:
            return json.loads((self.game / "status.json").read_text(encoding="utf-8"))

    def play(self, answer):
        turn = self.status["turn"]
        keeper.write(self.outbox / f"{turn}.txt", answer)
        self.until(lambda: self.status["turn"] != turn)
        return self.status

    def finish(self):
        (self.outbox / "finish").touch()
        self.thread.join(30)
        return json.loads((self.game / "result.json").read_text(encoding="utf-8"))


def files(folder):
    return {p.name: p.read_text(encoding="utf-8") for p in sorted(folder.glob("day-*"))}


def test_the_inbox_holds_the_world_once_and_then_every_change(games, tmp_path, monkeypatch):
    box = Sandbox(games, tmp_path, monkeypatch)
    box.play(START)
    while not box.status["over"] and box.status["decision"] < 40:
        box.play(WAIT)
    inbox = list(files(box.game / "inbox").values())
    assert inbox[0] == box.reports[0] and len(inbox) == len(box.reports) > 10
    for old, new, change in zip(box.reports, box.reports[1:], inbox[1:]):
        missing = set(new.split("\n")) - set(old.split("\n")) - set(change.split("\n"))
        assert not missing
        before, after = keeper.sections(old), keeper.sections(new)
        for name in before.keys() & after.keys():
            was, now = keeper.by_key(before[name][1]), keeper.by_key(after[name][1])
            assert was is None or now is None or all(key in change for key in was.keys() - now.keys())
    assert sum(map(len, inbox[1:])) < 0.7 * sum(map(len, box.reports[1:]))


def test_a_settled_decision_stays_as_it_was(games, tmp_path, monkeypatch):
    box = Sandbox(games, tmp_path, monkeypatch)
    box.play(START)
    first = files(box.game / "decisions")
    # Written over after it was read: nobody reads it again.
    (box.outbox / "1.txt").write_text(WAIT, encoding="utf-8")
    box.play(WAIT)
    now = files(box.game / "decisions")
    assert first.items() <= now.items() and len(now) == 2
    settled = json.loads(now["day-0000.json"])
    assert settled["sent"] == START and "2 of 2 actions done" in settled["came_of_it"]
    assert box.finish()["decisions"] == 2


def test_an_unreadable_decision_may_be_sent_once_more(games, tmp_path, monkeypatch):
    box = Sandbox(games, tmp_path, monkeypatch)
    assert "could not be read" in box.play("no")["message"]
    assert box.status["decision"] == 1 and not (box.game / "decisions").exists()
    box.play(START)
    assert json.loads(files(box.game / "decisions")["day-0000.json"])["unreadable_before"] == ["no"]
    box.play("no")
    box.play("no again")
    assert box.status["decision"] == 3
    result = box.finish()
    assert (result["decisions"], result["invalid_responses"], result["outcome"]) == (2, 1, "abandoned")


def test_an_agents_game_is_played_again_from_what_it_sent(games, tmp_path, monkeypatch):
    box = Sandbox(games, tmp_path / "verifier", monkeypatch)
    steps = []
    for n, answer in enumerate(["no", START, WAIT, WAIT]):
        steps.append({"source": "user", "message": box.status["message"]})
        call = {"function_name": "read", "arguments": {"filePath": "/game/inbox"}}
        steps.append({"source": "agent", "message": "", "reasoning_content": f"thought {n}", "tool_calls": [call]})
        steps.append({"source": "agent", "message": answer})
        box.play(answer)
    decisions, _ = replay.play_again(games.engine, replay.answers(tmp_path, steps), box.finish())
    assert [[a["answer"] for a in d["attempts"]] for d in decisions] == [["no", START], [WAIT], [WAIT]]
    thoughts = [a["reasoning"] for d in decisions for a in d["attempts"]]
    assert thoughts == [f'thought {n}\n\n[read] {{"filePath": "/game/inbox"}}' for n in range(4)]


def test_the_keeper_says_where_the_new_state_is(games, tmp_path, monkeypatch):
    box = Sandbox(games, tmp_path, monkeypatch)
    # As the benchmark hands a reply over, from another process.
    now = keeper.send(START, box.game, box.outbox)
    newest = max(files(box.game / "inbox"))
    assert now["turn"] == 2 and not now["over"]
    assert now["message"] == f"Day {now['day']}: /game/inbox/{newest}"
    assert "once more" in keeper.send("", box.game, box.outbox)["message"]


def test_a_turns_decision_is_its_last_json():
    assert keeper.decision(["Let me look.", "", START, "That was my decision."]) == START
    assert keeper.decision([WAIT, START]) == START
    assert keeper.decision(["I would rather not say."]) == "I would rather not say."
    assert keeper.decision([]) == ""


def test_a_decision_given_before_the_history_is_summed_up_stands():
    turn = lambda *steps: keeper.decision(keeper.first_given(list(steps)))  # noqa: E731
    look, summary = ("Let me look.", True, False), (f"So far: {WAIT}", False, True)
    assert turn(look, (START, False, False), summary, look, (WAIT, False, False)) == START
    # Still at work when it was summed up: it decides after.
    assert turn(look, summary, (START, False, False)) == START
    assert turn((WAIT, True, False), summary, (START, False, False)) == START
    assert turn(("Nothing to do.", False, False), summary, (START, False, False)) == START
    assert turn(look, summary, look) == "Let me look."


def test_the_agent_calls_a_model_with_the_settings_of_its_entry(tmp_path, monkeypatch):
    pytest.importorskip("resource", reason="Arena's engine runs on Linux and macOS only")
    monkeypatch.setenv("OPENARENA_HARBOR_AGENT_MODULES", "doomsdaybench")
    from openarena.programs.harbor_program import agent_kwargs

    from doomsdaybench.agents import OpenCode

    models = yaml.safe_load((ARENA / "configs" / "models.yaml").read_text(encoding="utf-8"))["models"]
    for entry in (m for m in models.values() if m.get("params")):
        params, name = entry["params"], entry["model"]
        agent = OpenCode(logs_dir=tmp_path, model_name=name, **agent_kwargs("doomsdaybench.agents:OpenCode", params))
        config = json.loads(agent.extra_env["OPENCODE_CONFIG_CONTENT"])
        told, effort = config["provider"]["openrouter"]["models"][name.removeprefix("openrouter/")], params["reasoning_effort"]
        assert agent.options.reasoning_effort == effort
        assert told["variants"] == {effort: {"reasoning": {"effort": effort}}} and told["reasoning"]
        assert told["options"] == {"temperature": params["temperature"]} and told["temperature"]
        assert told["limit"] == {"context": OpenCode.HISTORY + params["max_tokens"], "output": params["max_tokens"]}


def test_the_image_has_the_version_the_datasets_ask_for():
    asked = set(re.findall(r"agent_version: (\S+)", (ARENA / "configs" / "datasets.yaml").read_text(encoding="utf-8")))
    image = (ARENA / "src" / "doomsdaybench" / "agent_task" / "Dockerfile").read_text(encoding="utf-8")
    assert asked == set(re.findall(r"opencode-ai@(\S+)", image)) != set()


def test_the_image_has_the_plugin_the_agent_loads():
    source = ARENA / "src" / "doomsdaybench"
    loaded = re.findall(r"file://(/\S+?\.js)", (source / "agents.py").read_text(encoding="utf-8"))
    copied = re.findall(r"COPY (\S+\.js) (\S+)", (source / "agent_task" / "Dockerfile").read_text(encoding="utf-8"))
    assert loaded and loaded == [target for _, target in copied]
    assert all((source / "agent_task" / name).exists() for name, _ in copied)
