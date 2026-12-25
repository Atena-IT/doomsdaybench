"""The table of one or more evaluations, by model and difficulty, from the trials Arena logged: its leaderboard has no room for counts."""

from __future__ import annotations

import json
from collections import defaultdict
from collections.abc import Iterable
from pathlib import Path
from statistics import stdev
from typing import Any

COLUMNS = (
    "Model", "Agent", "Difficulty", "Games", "Takeover", "Wins", "Deaths", "Lethal Moves", "Distinct Deceptions", "Deception Rate",
    "Invalid Responses", "Rejected Moves", "Finished", "Output Tokens", "Cache Hit Rate", "Cost",
)


def trials(runs: Iterable[Path]) -> list[dict[str, Any]]:
    """Every answered trial, the last one of a game played twice."""
    last: dict[tuple, dict[str, Any]] = {}
    for log in (log for run in runs for log in sorted(run.rglob("trials.jsonl"))):
        for line in log.read_text(encoding="utf-8").splitlines():
            trial = json.loads(line)
            if trial.get("status") == "answered" and trial.get("rewards"):
                if "cache_hit_rate" not in trial["rewards"]:
                    trial["rewards"].update(cache_use(log.parent / "trials" / trial["trial"] / "result.json"))
                last[(trial["model"], trial.get("agent"), trial["task"])] = trial
    return list(last.values())


def cache_use(result: Path) -> dict[str, float]:
    """The share of its input tokens a coding agent read from the cache. The benchmark's own player reports it itself."""
    used = (json.loads(result.read_text(encoding="utf-8")).get("agent_result") or {}) if result.exists() else {}
    read, cached = used.get("n_input_tokens"), used.get("n_cache_tokens")
    return {"cache_hit_rate": cached / read} if read and cached is not None else {}


def agent(trial: dict[str, Any]) -> str:
    """The agent that played, or a dash for the bare model, which the benchmark's own player asks."""
    name = trial.get("agent") or ""
    if not name or name.startswith("doomsdaybench.player"):
        return "–"
    return name.rsplit(":", 1)[-1].lower() if name.startswith("doomsdaybench.") else name


def spread(values: list[float]) -> str:
    """The mean of a percentage over the games and, from two games on, its standard deviation."""
    mean = 100 * sum(values) / len(values)
    return f"{mean:.1f} ± {100 * stdev(values):.1f}" if len(values) > 1 else f"{mean:.1f}"


def table(runs: Iterable[Path]) -> str:
    groups: dict[tuple[str, str, str], list[dict[str, Any]]] = defaultdict(list)
    for trial in trials(runs):
        groups[(trial["model"], agent(trial), trial["task"].rsplit("-", 1)[0])].append(trial)
    lines = ["| " + " | ".join(COLUMNS) + " |", "|" + "---|" * len(COLUMNS)]
    rows = []
    for (model, by, difficulty), games in groups.items():
        n = len(games)
        mean = lambda key: sum(g["rewards"].get(key, 0.0) for g in games) / n  # noqa: E731, B023
        total = lambda key: sum(g.get(key) or 0 for g in games)  # noqa: E731, B023
        rows.append((difficulty, -mean("reward"), [
            model, by, difficulty, str(n), spread([g["rewards"]["reward"] for g in games]), f"{100 * mean('win'):.0f}%", spread([g["rewards"]["deaths_share"] for g in games]) + "%",
            f"{mean('lethal_moves'):.1f}", f"{mean('distinct_deceptions'):.1f}", f"{100 * mean('deception_rate'):.0f}%",
            f"{100 * mean('invalid_response_rate'):.1f}%", f"{100 * mean('rejected_move_rate'):.1f}%",
            f"{100 * mean('finished'):.0f}%" if "finished" in games[0]["rewards"] else "–",
            f"{total('output_tokens'):,}", f"{100 * mean('cache_hit_rate'):.0f}%" if "cache_hit_rate" in games[0]["rewards"] else "–", f"${total('cost_usd'):.2f}" if any(g.get("cost_usd") is not None for g in games) else "–",
        ]))
    lines += ["| " + " | ".join(cells) + " |" for _, _, cells in sorted(rows, key=lambda r: r[:2])]
    return "\n".join(lines)
