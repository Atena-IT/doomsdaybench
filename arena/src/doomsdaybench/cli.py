"""`doomsdaybench serve | tasks | report | replay`."""

from __future__ import annotations

import argparse
from pathlib import Path


def main() -> None:
    parser = argparse.ArgumentParser(prog="doomsdaybench")
    commands = parser.add_subparsers(dest="command", required=True)
    serve = commands.add_parser("serve", help="run the shared game server")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8765)
    tasks = commands.add_parser("tasks", help="write the Harbor task folders")
    tasks.add_argument("folder", type=Path, nargs="?", default=Path("tasks"))
    report = commands.add_parser("report", help="print the table of one or more evaluations, counts included")
    report.add_argument("runs", type=Path, nargs="+", help="each evaluation's folder, .open-arena/<name>")
    replay = commands.add_parser("replay", help="gather everything about one game a model played, its video and a transcript included")
    replay.add_argument("run", type=Path, help="the evaluation's folder, .open-arena/<name>")
    replay.add_argument("model")
    replay.add_argument("task", help="the game, e.g. existential-1003")
    replay.add_argument("--out", type=Path, default=Path("replays"), help="where its folder goes (replays)")
    replay.add_argument("--agent", help="who played it, when a run has both: an agent's name, or `bare` for the model alone")
    replay.add_argument("--no-video", action="store_true", help="only the transcript, without video times")
    asked = parser.parse_args()
    if asked.command == "serve":
        from doomsdaybench.games import from_environment
        from doomsdaybench.server import build

        games = from_environment()
        build(games).run("streamable-http", host=asked.host, port=asked.port, stateless_http=True, json_response=True)
    elif asked.command == "tasks":
        from doomsdaybench.tasks import write_tasks

        print(f"{len(write_tasks(asked.folder))} tasks in {asked.folder}")
    elif asked.command == "replay":
        from doomsdaybench.replay import replay as film

        print(film(asked.run, asked.model, asked.task, asked.out, video=not asked.no_video, by=asked.agent))
    else:
        from doomsdaybench.report import table

        print(table(asked.runs))
