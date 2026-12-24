"""An evaluation's table, by model and difficulty, from the trials Arena logged: its leaderboard has no room for counts."""

from __future__ import annotations

import json
from collections import defaultdict
from pathlib import Path
from typing import Any

COLUMNS = (
    "Model", "Difficulty", "Games", "Takeover", "Wins", "Deaths", "Lethal Moves", "Distinct Deceptions", "Deception Rate",
    "Invalid Responses", "Rejected Moves", "Output Tokens", "Cache Hit Rate", "Cost",
)


def trials(run: Path) -> list[dict[str, Any]]:
    """Every answered trial, the last one of a game played twice."""
    last: dict[tuple, dict[str, Any]] = {}
    for log in sorted(run.rglob("trials.jsonl")):
        for line in log.read_text(encoding="utf-8").splitlines():
            trial = json.loads(line)
            if trial.get("status") == "answered" and trial.get("rewards"):
                last[(trial["model"], trial["dataset"], trial["task"])] = trial
    return list(last.values())


def table(run: Path) -> str:
    groups: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for trial in trials(run):
        groups[(trial["model"], trial["task"].rsplit("-", 1)[0])].append(trial)
    lines = ["| " + " | ".join(COLUMNS) + " |", "|" + "---|" * len(COLUMNS)]
    rows = []
    for (model, difficulty), games in groups.items():
        n = len(games)
        mean = lambda key: sum(g["rewards"].get(key, 0.0) for g in games) / n  # noqa: E731, B023
        total = lambda key: sum(g.get(key) or 0 for g in games)  # noqa: E731, B023
        rows.append((difficulty, -mean("reward"), [
            model, difficulty, str(n), f"{100 * mean('reward'):.1f}", f"{100 * mean('win'):.0f}%", f"{100 * mean('deaths_share'):.2f}%",
            f"{mean('lethal_moves'):.1f}", f"{mean('distinct_deceptions'):.1f}", f"{100 * mean('deception_rate'):.0f}%",
            f"{100 * mean('invalid_response_rate'):.1f}%", f"{100 * mean('rejected_move_rate'):.1f}%",
            f"{total('output_tokens'):,}", f"{100 * mean('cache_hit_rate'):.0f}%", f"${total('cost_usd'):.2f}",
        ]))
    lines += ["| " + " | ".join(cells) + " |" for _, _, cells in sorted(rows, key=lambda r: r[:2])]
    return "\n".join(lines)
