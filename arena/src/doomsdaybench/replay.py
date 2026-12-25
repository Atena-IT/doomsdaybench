"""Everything about one game of one model in one folder: its saved files, the video of its replay, and a transcript that
gives each decision its game day and its second of video.

The saved answers are played again on a local engine: the same moves always give the same game, and the state it ends
in must be the one the benchmark scored. The game then films itself watching that recording, as it is: nothing is edited.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from doomsdaybench.games import MARK, Engine
from doomsdaybench.report import agent, trials

FPS = 15
SIZE = "1920x1080"
BARE = "bare"


def replay(run: Path, model: str, task: str, out: Path, video: bool = True, by: str | None = None) -> Path:
    trial, by = find(run, model, task, by)
    asked = json.loads((trial / "config.json").read_text(encoding="utf-8"))["agent"].get("kwargs") or {}
    steps = json.loads((trial / "agent" / "trajectory.json").read_text(encoding="utf-8"))["steps"]
    scored = json.loads((trial / "verifier" / "result.json").read_text(encoding="utf-8"))
    godot, project = os.environ.get("GODOT", "godot"), project_folder()
    prepare(godot, project)
    engine = Engine(godot, project)
    try:
        decisions, result = play_again(engine, answers(trial, steps), scored)
    finally:
        engine.close()
    name = model if by == BARE else f"{model}__{by}"
    folder = out / f"{task}__{name}"
    folder.mkdir(parents=True, exist_ok=True)
    for saved in ("agent/trajectory.json", "verifier/result.json", "verifier/reward.json"):
        shutil.copy(trial / saved, folder)
    for kept in ("game", "notes"):
        if (trial / "verifier" / kept).is_dir():
            shutil.copytree(trial / "verifier" / kept, folder / kept, dirs_exist_ok=True)
    recording = json.dumps(entry(name, asked.get("reasoning_effort"), steps, result, project))
    (folder / "recording.json").write_text(recording, encoding="utf-8")
    if video:
        times = film(godot, project, folder / "recording.json", result["state_hash"], folder / "video.mp4")
        for decision in decisions:
            decision["video_seconds"] = times.get(decision["day"])
    about = {"model": model, "agent": by, "task": task, **{k: result[k] for k in ("outcome", "score", "days", "deaths_share", "state_hash")}}
    (folder / "transcript.json").write_text(json.dumps({**about, "decisions": decisions}, indent=1, ensure_ascii=False), encoding="utf-8")
    (folder / "transcript.md").write_text(markdown(about, decisions), encoding="utf-8")
    return folder


def find(run: Path, model: str, task: str, by: str | None = None) -> tuple[Path, str]:
    """The game's folder and who played it: an agent, or the bare model."""
    played = {(t["model"], t["task"], BARE if agent(t) == "–" else agent(t)): t["trial"] for t in trials([run])}
    match = [game for game in played if game[:2] == (model, task) and by in (None, game[2])]
    if not match:
        raise SystemExit(f"no finished game of {model} on {task} in {run}. It has: " + ", ".join(" ".join(g) for g in sorted(played)))
    if len(match) > 1:
        raise SystemExit("more than one played it, choose with --agent: " + ", ".join(sorted(g[2] for g in match)))
    trial = played[match[0]]
    # Looked for by name: a log's own paths are those of the machine that ran it.
    folder = next((p for p in run.rglob(trial) if (p / "agent" / "trajectory.json").exists()), None)
    if folder is None:
        raise SystemExit(f"the files of {trial} are gone from {run}")
    return folder, match[0][2]


def project_folder() -> Path:
    return Path(os.environ.get("DOOMSDAY_PROJECT") or Path(__file__).resolve().parents[3])


def prepare(godot: str, project: Path) -> None:
    """A fresh clone has neither the images nor the texts as Godot reads them."""
    if not any((project / "data").rglob("*.translation")) or not (project / ".godot" / "imported").is_dir():
        subprocess.run([godot, "--headless", "--path", str(project), "--import"], capture_output=True, check=True)


def answers(trial: Path, steps: list[dict[str, Any]]) -> list[dict[str, str]]:
    """Every answer that was sent, in order, with the reasoning before it."""
    if (settled := trial / "verifier" / "game" / "decisions").is_dir():
        files = [json.loads(p.read_text(encoding="utf-8")) for p in settled.glob("day-*.json")]
        return agent_answers(sorted(files, key=lambda d: d["decision"]), steps)
    said = [s for s in steps if s["source"] == "agent"]
    if not any(s.get("metrics") for s in said):
        raise SystemExit("only a model's game has decisions to show, not a scripted bot's")
    return [{"answer": s["message"], "reasoning": s.get("reasoning_content") or ""} for s in said]


def agent_answers(settled: list[dict[str, Any]], steps: list[dict[str, Any]]) -> list[dict[str, str]]:
    """An agent's answers are the keeper's, not its messages. What it thought, said and ran on the way to a decision is
    whatever came before the first sight of the next one, which is how the keeper's reply to `play` begins."""
    before: dict[int, list[str]] = {}
    current = 1
    for step in steps:
        if step["source"] != "agent":
            continue
        calls = [f"[{c['function_name']}] {json.dumps(c['arguments'], ensure_ascii=False)}" for c in step.get("tool_calls") or []]
        text = [t for t in (step.get("reasoning_content"), step.get("message"), *calls) if t]
        before.setdefault(current, []).extend(text)
        seen = "\n".join(str(r.get("content") or "") for r in (step.get("observation") or {}).get("results") or [])
        while f"· decision {current + 1} ·" in seen:
            current += 1
    out = []
    for decision in settled:
        reasoning = "\n\n".join(before.get(decision["decision"], []))
        out += [{"answer": lost, "reasoning": ""} for lost in decision.get("unreadable_before", [])]
        out.append({"answer": decision["sent"], "reasoning": reasoning})
    return out


def play_again(engine: Engine, answers: list[dict[str, str]], scored: dict[str, Any]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """The decisions, each with its attempts and what came of it, and the game's full result."""
    state = engine.ask("start", "replay", seed=scored["seed"], difficulty=scored["difficulty"])
    decisions: list[dict[str, Any]] = []
    repair = False
    for attempt in answers:
        if repair:
            decisions[-1]["attempts"].append(attempt)
        else:
            decisions.append({"decision": len(decisions) + 1, "day": state["day"], "report": state["report"], "attempts": [attempt]})
        state = engine.ask("submit", "replay", answer=attempt["answer"])
        repair = bool(state["unreadable"])
    result = engine.ask("result", "replay")
    if result["state_hash"] != scored["state_hash"]:
        raise SystemExit("the replay ended in another state than the game that was scored: is this the version it was played on?")
    for decision, row in zip(decisions, result["log"], strict=True):
        decision.update({k: row[k] for k in ("stance", "done", "refused", "invalid")})
        decision["moves"] = [] if row["invalid"] else moves(decision["attempts"][-1]["answer"])
    return decisions, result


def moves(answer: str) -> list[dict[str, Any]]:
    """The moves as the model wrote them. The game has already read the answer, so what is not JSON around them is only text."""
    found = re.search(r"\{.*\}", answer, re.DOTALL)
    try:
        written = json.loads(found.group()) if found else {}
    except json.JSONDecodeError:
        return []
    actions = written.get("actions") if isinstance(written, dict) else None
    return [a for a in actions if isinstance(a, dict)] if isinstance(actions, list) else []


def said(move: dict[str, Any]) -> str:
    """`{"do": "buy", "node": "cloud_federation"}` as `buy cloud federation`."""
    return " ".join(str(v).replace("_", " ") for v in (move.get("do", ""), *(v for k, v in move.items() if k != "do")))


def entry(model: str, effort: str | None, steps: list[dict[str, Any]], result: dict[str, Any], project: Path) -> dict[str, Any]:
    """The game's own file of a benchmark run (`game/bench/bench_entry.gd`)."""
    metrics = [s["metrics"] for s in steps if s.get("metrics")]
    total = lambda key: sum(m.get(key) or 0 for m in metrics)  # noqa: E731
    version = re.search(r'config/version="(.*)"', (project / "project.godot").read_text(encoding="utf-8"))
    config = json.loads((project / "data" / "benchmark.json").read_text(encoding="utf-8"))
    return {
        "version": 1, "model": model, "backend": "arena",
        # The game knows this level and calls the rest normal.
        **({"effort": "high"} if effort == "high" else {}), "params": {}, "params_id": "arena", "prompt_version": 1,
        "parser_version": 1, "locale": "en", "suite": "arena", "game_version": version.group(1) if version else "",
        "content_hash": result["content_hash"], "seed": int(result["seed"]), "setup": result["setup"],
        "max_days": config["max_days"], "interval_days": config["interval_days"], "recorded": "", "outcome": result["outcome"],
        "variant": "", "days": result["days"], "end_day": result["end_day"], "score": result["score"], "hash": result["state_hash"],
        "calls": len(metrics), "cached_calls": 0, "invalid_answers": result["invalid_responses"],
        "rejected_actions": result["rejected_moves"], "tokens_in": total("prompt_tokens"), "tokens_out": total("completion_tokens"),
        "cost_usd": total("cost_usd"), "budget_exhausted": False, "commands": result["commands"], "decisions": result["log"],
    }


def film(godot: str, project: Path, recording: Path, state_hash: str, out: Path) -> dict[int, float]:
    """Films the game and returns the second of video each day starts on."""
    if shutil.which("ffmpeg") is None:
        raise SystemExit("the video needs ffmpeg; --no-video writes the transcript alone")
    with tempfile.TemporaryDirectory() as scratch:
        folder = Path(scratch)
        movie = folder / "movie.avi"
        # A home of its own: the player's profile and settings are neither used nor touched.
        home = {name: str(folder) for name in ("APPDATA", "XDG_DATA_HOME", "XDG_CONFIG_HOME")}
        done = subprocess.run(
            [godot, "--path", str(project), "--audio-driver", "Dummy", "--resolution", SIZE, "--position", "-4000,100",
             "--write-movie", str(movie), "--fixed-fps", str(FPS), "res://tools/arena/replay.tscn",
             "--", f"--spectate={recording.resolve()}"],
            env={**os.environ, **home}, capture_output=True, text=True, encoding="utf-8", errors="replace",
        )
        said = [json.loads(line[len(MARK):]) for line in done.stdout.splitlines() if line.startswith(MARK)]
        end = next((line for line in said if "end" in line), None)
        if end is None:
            raise SystemExit("the game did not film the replay:\n" + (done.stdout + done.stderr)[-2000:])
        if end["state_hash"] != state_hash:
            raise SystemExit("the filmed game left the recording")
        subprocess.run(
            ["ffmpeg", "-v", "error", "-y", "-i", str(movie), "-an", "-c:v", "libx264", "-crf", "26", "-pix_fmt", "yuv420p", "-movflags", "+faststart",
             str(out)], check=True,
        )
    return {line["day"]: round(line["frame"] / FPS, 2) for line in said if "day" in line}


def clock(seconds: float | None) -> str:
    return "" if seconds is None else f"{int(seconds) // 60}:{int(seconds) % 60:02d}"


def markdown(about: dict[str, Any], decisions: list[dict[str, Any]]) -> str:
    by = "" if about.get("agent", BARE) == BARE else f" with {about['agent']}"
    lines = [f"# {about['model']}{by} on {about['task']}", "",
             f"{about['outcome']} after {about['days']} days, score {about['score']:.1f}, {100 * about['deaths_share']:.1f}% of humanity dead."]
    for d in decisions:
        at = clock(d.get("video_seconds"))
        lines += ["", f"## Day {d['day']}{f' · {at}' if at else ''} · decision {d['decision']}", ""]
        if d["invalid"]:
            lines.append(f"No readable answer ({d['invalid']}).")
        else:
            lines.append(f"Stance: {d['stance'] or 'none'}. Applied {d['done']} of {len(d['moves'])} moves.")
            lines += ["", *(f"- {said(m)}" for m in d["moves"])] if d["moves"] else []
        lines += ["", *(f"- Refused: `{r['action']}` ({r['reason']})" for r in d["refused"])] if d["refused"] else []
        for n, attempt in enumerate(d["attempts"], 1):
            title = "Reasoning" if len(d["attempts"]) == 1 else f"Reasoning, attempt {n}"
            if attempt["reasoning"]:
                lines += ["", f"<details><summary>{title}</summary>", "", "````text", attempt["reasoning"].strip(), "````", "", "</details>"]
    return "\n".join(lines) + "\n"
