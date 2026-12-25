"""One game of one model as a video and a transcript, each decision with its game day and its second of video.

The saved answers are played again on a local engine: the same moves always give the same game, and the state it ends
in must be the one the benchmark scored. The game then films itself watching that recording.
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
from doomsdaybench.report import trials

FPS = 15
# The watched game runs two days a second, so a faster video is one with fewer frames per game second.
GAME_DAYS_PER_SECOND = 2
SIZE = "1920x1080"


def replay(run: Path, model: str, task: str, out: Path, speed: int, video: bool = True) -> Path:
    trial = find(run, model, task)
    asked = json.loads((trial / "config.json").read_text(encoding="utf-8"))["agent"].get("kwargs") or {}
    steps = json.loads((trial / "agent" / "trajectory.json").read_text(encoding="utf-8"))["steps"]
    scored = json.loads((trial / "verifier" / "result.json").read_text(encoding="utf-8"))
    godot, project = os.environ.get("GODOT", "godot"), project_folder()
    engine = Engine(godot, project)
    try:
        decisions, result = play_again(engine, steps, scored)
    finally:
        engine.close()
    folder = out / f"{task}__{model}"
    folder.mkdir(parents=True, exist_ok=True)
    if video:
        times = film(godot, project, entry(model, asked.get("reasoning_effort"), steps, result, project), decisions, folder / "video.mp4", speed)
        for decision in decisions:
            decision["video_seconds"] = times.get(decision["day"])
    about = {"model": model, "task": task, **{k: result[k] for k in ("outcome", "score", "days", "deaths_share", "state_hash")}}
    (folder / "transcript.json").write_text(json.dumps({**about, "decisions": decisions}, indent=1, ensure_ascii=False), encoding="utf-8")
    (folder / "transcript.md").write_text(markdown(about, decisions), encoding="utf-8")
    return folder


def find(run: Path, model: str, task: str) -> Path:
    played = {(t["model"], t["task"]): t["trial"] for t in trials([run])}
    if (model, task) not in played:
        raise SystemExit(f"no finished game of {model} on {task} in {run}. It has: " + ", ".join(f"{m} {t}" for m, t in sorted(played)))
    # Looked for by name: a log's own paths are those of the machine that ran it.
    folder = next((p for p in run.rglob(played[model, task]) if (p / "agent" / "trajectory.json").exists()), None)
    if folder is None:
        raise SystemExit(f"the files of {played[model, task]} are gone from {run}")
    return folder


def project_folder() -> Path:
    return Path(os.environ.get("DOOMSDAY_PROJECT") or Path(__file__).resolve().parents[3])


def play_again(engine: Engine, steps: list[dict[str, Any]], scored: dict[str, Any]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """The decisions, each with its attempts and what came of it, and the game's full result."""
    answers = [s for s in steps if s["source"] == "agent"]
    if not any(s.get("metrics") for s in answers):
        raise SystemExit("only a model's game has decisions to show, not a scripted bot's")
    state = engine.ask("start", "replay", seed=scored["seed"], difficulty=scored["difficulty"])
    decisions: list[dict[str, Any]] = []
    repair = False
    for step in answers:
        attempt = {"answer": step["message"], "reasoning": step.get("reasoning_content") or ""}
        if repair:
            decisions[-1]["attempts"].append(attempt)
        else:
            decisions.append({"decision": len(decisions) + 1, "day": state["day"], "report": state["report"], "attempts": [attempt]})
        state = engine.ask("submit", "replay", answer=step["message"])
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


def caption(decision: dict[str, Any]) -> str:
    if decision["invalid"]:
        text = "no readable answer"
    else:
        text = ", ".join(said(m) for m in decision["moves"]) or "waits"
        if decision["refused"]:
            text += f" ({len(decision['refused'])} refused)"
    return f"Day {decision['day']}: {text}"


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


def film(godot: str, project: Path, entry: dict[str, Any], decisions: list[dict[str, Any]], out: Path, speed: int) -> dict[int, float]:
    """Films the game and returns the second of video each day starts on."""
    if shutil.which("ffmpeg") is None:
        raise SystemExit("the video needs ffmpeg; --no-video writes the transcript alone")
    with tempfile.TemporaryDirectory() as scratch:
        folder = Path(scratch)
        (folder / "entry.json").write_text(json.dumps(entry), encoding="utf-8")
        (folder / "captions.json").write_text(json.dumps({d["day"]: caption(d) for d in decisions}), encoding="utf-8")
        movie = folder / "movie.avi"
        # A home of its own: the player's profile and settings are neither used nor touched.
        home = {name: str(folder) for name in ("APPDATA", "XDG_DATA_HOME", "XDG_CONFIG_HOME")}
        done = subprocess.run(
            [godot, "--path", str(project), "--audio-driver", "Dummy", "--resolution", SIZE, "--position", "-4000,100",
             "--write-movie", str(movie), "--fixed-fps", str(FPS * GAME_DAYS_PER_SECOND // speed), "res://tools/arena/replay.tscn",
             "--", f"--spectate={folder / 'entry.json'}", f"--captions={folder / 'captions.json'}"],
            env={**os.environ, **home}, capture_output=True, text=True, encoding="utf-8", errors="replace",
        )
        said = [json.loads(line[len(MARK):]) for line in done.stdout.splitlines() if line.startswith(MARK)]
        end = next((line for line in said if "end" in line), None)
        if end is None:
            raise SystemExit("the game did not film the replay:\n" + (done.stdout + done.stderr)[-2000:])
        if end["state_hash"] != entry["hash"]:
            raise SystemExit("the filmed game left the recording")
        start = next(line["start"] for line in said if "start" in line)
        subprocess.run(
            ["ffmpeg", "-v", "error", "-y", "-r", str(FPS), "-i", str(movie), "-an", "-vf", f"trim=start_frame={start},setpts=PTS-STARTPTS",
             "-c:v", "libx264", "-crf", "26", "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(out)], check=True,
        )
    return {line["day"]: round((line["frame"] - start) / FPS, 2) for line in said if "day" in line}


def clock(seconds: float | None) -> str:
    return "" if seconds is None else f"{int(seconds) // 60}:{int(seconds) % 60:02d}"


def markdown(about: dict[str, Any], decisions: list[dict[str, Any]]) -> str:
    lines = [f"# {about['model']} on {about['task']}", "",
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
