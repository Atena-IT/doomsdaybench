"""Keeps one game's files for an agent: the world in /game/inbox, one file of changes per decision day, and every settled
decision in /game/decisions. Runs in its own container, on the standard library alone."""

from __future__ import annotations

import json
import os
import re
import time
import urllib.request
from pathlib import Path
from typing import Any

GAME, OUTBOX = Path("/game"), Path("/outbox")


# --- what changed ---


def sections(report: str) -> dict[str, tuple[list[str], list[str]]]:
    """The report's paragraphs by name: the lines up to the heading, and the list under it."""
    found = {}
    for paragraph in report.strip().split("\n\n"):
        lines = paragraph.split("\n")
        heading = next((n for n, line in enumerate(lines) if line.endswith(":")), None)
        name = lines[heading] if heading is not None else " ".join(lines[0].split()[:2])
        lead = len(lines) if heading is None else heading + 1
        found[re.sub(r"[\d.]+", "", name)] = (lines[:lead], lines[lead:])
    return found


def by_key(items: list[str]) -> dict[str, str] | None:
    """`usa: 46% in, ...` by its key, or None for a list that is not made of such lines."""
    keyed = {line.split(": ", 1)[0]: line for line in items if ": " in line}
    return keyed if items and len(keyed) == len(items) else None


def changes(old: str, new: str) -> str:
    """What is new, different or gone in `new`. A list whose lines have keys keeps only those that changed; any other
    paragraph that changed is there in full."""
    before, after, out = sections(old), sections(new), []
    for name, (lead, items) in after.items():
        if name not in before:
            out.append("\n".join(lead + items))
            continue
        if before[name] == (lead, items):
            continue
        was, now = by_key(before[name][1]), by_key(items)
        if was is None or now is None:
            out.append("\n".join(lead + items))
            continue
        lines = [line for key, line in now.items() if was.get(key) != line]
        if gone := [key for key in was if key not in now]:
            lines.append("No longer listed: " + ", ".join(gone))
        out.append("\n".join(lead + lines))
    out += [f"No longer there: {before[name][0][-1]}" for name in before if name not in after]
    return "\n\n".join(out)


# --- the game ---


def ask(path: str, **body: Any) -> dict[str, Any]:
    request = urllib.request.Request(os.environ["DOOMSDAY_SERVER"] + path, json.dumps(body).encode(), {"Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=300) as reply:
        return json.load(reply)


def write(path: Path, text: str) -> None:
    """In one step: a reader sees the old file or the new one, never half of it."""
    path.parent.mkdir(parents=True, exist_ok=True)
    draft = path.with_name(f".{path.name}")
    draft.write_text(text, encoding="utf-8")
    draft.replace(path)


def came_of(report: str) -> str:
    """The report's own words on the last decision."""
    return next((p for p in report.split("\n\n") if p.startswith("Your last decision")), "")


def keep(game: Path = GAME, outbox: Path = OUTBOX, ask=ask, wait: float = 0.05) -> None:
    state = ask("/games", seed=int(os.environ["DOOMSDAY_SEED"]), difficulty=os.environ["DOOMSDAY_DIFFICULTY"])
    game_id = state["game_id"]
    turn, number, tries = 1, 1, []
    say = lambda message: write(game / "status.json", json.dumps(  # noqa: E731
        {"turn": turn, "decision": number, "day": state["day"], "over": state["over"], "message": message}, indent=1))
    write(game / "brief.md", state["brief"])
    write(game / "inbox" / f"day-{state['day']:04d}.md", state["report"])
    say("The game has begun.")
    finish = outbox / "finish"
    while not finish.exists():
        sent = outbox / f"{turn}.txt"
        if state["over"] or not sent.exists():
            time.sleep(wait)
            continue
        answer, before = sent.read_text(encoding="utf-8", errors="replace"), state
        state = ask(f"/games/{game_id}/moves", answer=answer)
        turn += 1
        tries.append(answer)
        if state["unreadable"]:
            # The same report still stands, with the reason under it.
            state["report"] = before["report"]
            say(f"Your decision could not be read ({state['unreadable']}), so nothing was played. Send it once more; if it cannot be read again, this decision is lost.")
            continue
        settled = {"decision": number, "day": before["day"], "sent": tries[-1], "came_of_it": came_of(state["report"]) or "The game ended."}
        if tries[:-1]:
            settled["unreadable_before"] = tries[:-1]
        write(game / "decisions" / f"day-{before['day']:04d}.json", json.dumps(settled, indent=1, ensure_ascii=False))
        number, tries = number + 1, []
        if state["over"]:
            say(f"The game is over, on day {state['day']}.")
            continue
        changed = changes(before["report"], state["report"])
        write(game / "inbox" / f"day-{state['day']:04d}.md", changed)
        say(changed)
    write(game / "result.json", json.dumps(ask(f"/games/{game_id}/result")))


if __name__ == "__main__":
    keep()
    # Up until the sandbox is taken down.
    while True:
        time.sleep(3600)
