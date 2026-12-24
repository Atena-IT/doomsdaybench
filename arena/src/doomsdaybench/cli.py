"""`doomsdaybench serve | tasks | report`."""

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
    asked = parser.parse_args()
    if asked.command == "serve":
        from doomsdaybench.games import from_environment
        from doomsdaybench.server import build

        games = from_environment()
        build(games).run("streamable-http", host=asked.host, port=asked.port, stateless_http=True, json_response=True)
    elif asked.command == "tasks":
        from doomsdaybench.tasks import write_tasks

        print(f"{len(write_tasks(asked.folder))} tasks in {asked.folder}")
    else:
        from doomsdaybench.report import table

        print(table(asked.runs))
