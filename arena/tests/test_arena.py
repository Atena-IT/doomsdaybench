"""The server's promises, on the real engine: `GODOT` names it."""

import json
import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from mcp import Client

from doomsdaybench import replay
from doomsdaybench.games import Engine, GameError, Games
from doomsdaybench.server import build
from doomsdaybench.tasks import write_tasks

PROJECT = Path(__file__).resolve().parents[2]
WAIT = json.dumps({"stance": "build", "actions": []})


@pytest.fixture(scope="module")
def engine():
    engine = Engine(os.environ.get("GODOT", "godot"), PROJECT)
    yield engine
    engine.close()


def play(games: Games, seed: int, decisions: int) -> dict:
    game = games.start(seed, "standard")
    for _ in range(decisions):
        assert games.submit(game["game_id"], WAIT)["unreadable"] == ""
    return games.result(game["game_id"])


def test_games_played_at_once_end_like_games_played_alone(engine):
    games = Games(engine)
    alone = [play(games, seed, 15)["state_hash"] for seed in (1, 2, 3, 4)]
    with ThreadPoolExecutor(4) as pool:
        together = list(pool.map(lambda seed: play(games, seed, 15)["state_hash"], (1, 2, 3, 4)))
    assert together == alone
    assert len(set(alone)) == 4


def test_a_game_is_reached_by_its_id_alone(engine):
    games = Games(engine)
    mine, other = games.start(1, "standard"), games.start(1, "standard")
    assert mine["game_id"] != other["game_id"]
    for guess in ("", "1", mine["game_id"][:-1], mine["game_id"].upper()):
        with pytest.raises(GameError):
            games.submit(guess, WAIT)
        with pytest.raises(GameError):
            games.result(guess)
    games.submit(mine["game_id"], WAIT)
    assert games.result(other["game_id"])["end_day"] == 0


def test_a_result_ends_the_game_and_stays_the_same(engine, tmp_path):
    games = Games(engine, tmp_path)
    game_id = games.start(1, "standard")["game_id"]
    first = games.result(game_id)
    assert (first["outcome"], first["score"]) == ("abandoned", 0)
    with pytest.raises(GameError):
        games.submit(game_id, WAIT)
    assert games.result(game_id) == first
    (record,) = tmp_path.iterdir()
    assert game_id not in record.name
    assert "commands" in json.loads(record.read_text())


def test_a_full_server_refuses_and_an_idle_game_makes_room(engine):
    games = Games(engine, max_games=1, idle_seconds=60)
    game_id = games.start(1, "standard")["game_id"]
    with pytest.raises(GameError, match="full"):
        games.start(2, "standard")
    games._games[game_id].used -= 61
    games.start(2, "standard")
    with pytest.raises(GameError):
        games.submit(game_id, WAIT)


def test_a_finished_game_makes_room(engine):
    games = Games(engine, max_games=1)
    first = games.start(1, "standard")["game_id"]
    result = games.result(first)
    games.start(2, "standard")
    assert games.result(first) == result


def test_an_unknown_difficulty_or_bot_is_refused(engine):
    games = Games(engine)
    with pytest.raises(GameError):
        games.start(1, "impossible")
    with pytest.raises(GameError):
        games.start(1, "standard", "nobody")


def test_the_tools_play_a_game_and_none_of_them_ends_it(engine):
    import asyncio

    async def through_mcp():
        async with Client(build(Games(engine))) as client:
            tools = {tool.name for tool in (await client.list_tools()).tools}
            state = (await client.call_tool("start_game", {"seed": 1, "difficulty": "standard"})).structured_content
            repair = (await client.call_tool("submit_moves", {"game_id": state["game_id"], "answer": "no"})).structured_content
            following = (await client.call_tool("submit_moves", {"game_id": state["game_id"], "answer": WAIT})).structured_content
            lost = await client.call_tool("submit_moves", {"game_id": "guess", "answer": WAIT})
            return tools, state, repair, following, lost

    tools, state, repair, following, lost = asyncio.run(through_mcp())
    assert tools == {"start_game", "submit_moves"}
    assert "Play to win" in state["brief"]
    assert repair["unreadable"] and repair["report"].startswith(state["report"]) and repair["report"] != state["report"]
    assert following["day"] > 0 and not following["over"]
    assert lost.is_error


def test_the_committed_tasks_are_the_generated_ones(tmp_path):
    written = {p.relative_to(tmp_path): p.read_text(encoding="utf-8") for t in write_tasks(tmp_path / "tasks") for p in t.rglob("*") if p.is_file()}
    arena = PROJECT / "arena"
    committed = {p.relative_to(arena): p.read_text(encoding="utf-8") for f in ("tasks", "tasks-agent") for p in (arena / f).rglob("*") if p.is_file()}
    assert written == committed


def test_every_task_asks_for_its_own_game():
    import tomllib

    for task in (PROJECT / "arena" / "tasks").iterdir():
        env = tomllib.loads((task / "task.toml").read_text(encoding="utf-8"))["environment"]["env"]
        assert f"{env['DOOMSDAY_DIFFICULTY']}-{env['DOOMSDAY_SEED']}" == task.name


def saved_game(engine, answers: list[str]) -> tuple[list[dict], dict]:
    """A finished game as Arena leaves it: the player's steps, and what the verifier wrote."""
    games = Games(engine)
    game_id = games.start(1, "standard")["game_id"]
    for answer in answers:
        games.submit(game_id, answer)
    steps = [{"source": "agent", "message": a, "reasoning_content": f"thought {n}", "metrics": {"cost_usd": 0.1}} for n, a in enumerate(answers)]
    return steps, games.result(game_id)


def test_a_saved_game_is_played_again_decision_by_decision(engine):
    start = json.dumps({"stance": "build", "actions": [{"do": "origin", "region": "usa"}, {"do": "buy", "node": "nonsense"}]})
    steps, scored = saved_game(engine, [start, "not an answer", WAIT, WAIT])
    decisions, result = replay.play_again(engine, replay.answers(Path(), steps), scored)
    assert [len(d["attempts"]) for d in decisions] == [1, 2, 1]
    assert [d["day"] for d in decisions] == sorted({d["day"] for d in decisions})
    assert decisions[0]["done"] == 1 and len(decisions[0]["refused"]) == 1
    assert [replay.said(m) for m in decisions[0]["moves"]] == ["origin usa", "buy nonsense"]
    assert result["state_hash"] == scored["state_hash"]
    text = replay.markdown({"model": "m", "task": "t", **result}, decisions)
    assert "thought 1" in text and "Reasoning, attempt 2" in text


def test_a_replay_that_ends_elsewhere_is_refused(engine):
    steps, scored = saved_game(engine, [WAIT, WAIT])
    with pytest.raises(SystemExit, match="another state"):
        replay.play_again(engine, replay.answers(Path(), steps[:1]), scored)
