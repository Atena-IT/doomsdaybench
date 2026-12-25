"""The games in play: one headless Godot process holds them all, each behind a secret id only its player was told."""

from __future__ import annotations

import hashlib
import json
import os
import secrets
import subprocess
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

MARK = "@@"
MAX_GAMES = 64
IDLE_SECONDS = 2 * 60 * 60


class GameError(Exception):
    """A request the player can read the reason of."""


class Engine:
    """The Godot worker (`tools/arena/worker.gd`): a request line in, a reply line out, one at a time."""

    def __init__(self, godot: str, project: Path):
        self._lock = threading.Lock()
        self._process = subprocess.Popen(
            [godot, "--headless", "--path", str(project), "-s", "tools/arena/worker.gd"],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, encoding="utf-8",
        )
        self.about = self._reply()

    def ask(self, op: str, game: str, **fields: Any) -> dict[str, Any]:
        with self._lock:
            self._process.stdin.write(json.dumps({"op": op, "game": game, **fields}) + "\n")
            self._process.stdin.flush()
            reply = self._reply()
        if reply.get("error"):
            raise GameError(reply["error"])
        return reply

    def _reply(self) -> dict[str, Any]:
        for line in self._process.stdout:
            if line.startswith(MARK):
                return json.loads(line[len(MARK):])
        raise RuntimeError("the game engine stopped")

    @property
    def alive(self) -> bool:
        return self._process.poll() is None

    def close(self) -> None:
        if self.alive:
            # Reads what it says on the way out: a full pipe would keep it from leaving.
            self._process.communicate("stop\n", timeout=20)


@dataclass
class Game:
    """What the server keeps about a game; the game itself lives in the engine."""

    about: dict[str, Any]
    used: float = field(default_factory=time.monotonic)
    result: dict[str, Any] | None = None


class Games:
    def __init__(self, engine: Engine, records: Path | None = None, max_games: int = MAX_GAMES, idle_seconds: float = IDLE_SECONDS):
        self.engine = engine
        self._records = records
        self._max = max_games
        self._idle = idle_seconds
        self._games: dict[str, Game] = {}
        self._lock = threading.RLock()

    def start(self, seed: int, difficulty: str, bot: str | None = None) -> dict[str, Any]:
        """A new game. Its id is the only way back to it, so it is long, random and never listed."""
        about = {"seed": seed, "difficulty": difficulty, **({"bot": bot} if bot else {})}
        with self._lock:
            self._expire()
            # A finished game is only its result, kept in case it is asked for again.
            if sum(game.result is None for game in self._games.values()) >= self._max:
                raise GameError("the server is full, try again later")
            game_id = secrets.token_urlsafe(24)
            state = self.engine.ask("start", game_id, **about)
            self._games[game_id] = Game(about)
        return {"game_id": game_id, **state}

    def submit(self, game_id: str, answer: str) -> dict[str, Any]:
        with self._lock:
            self._find(game_id)
            return self.engine.ask("submit", game_id, answer=answer)

    def result(self, game_id: str) -> dict[str, Any]:
        """How the game went. It ends the game for good; asked again, it says the same."""
        with self._lock:
            game = self._find(game_id)
            if game.result is None:
                # What was asked for wins: the engine gives the seed back as text.
                full = {**self.engine.ask("result", game_id), **game.about}
                self._record(game_id, full)
                # The logs replay the whole game: they belong in the record, not in an answer.
                game.result = {k: v for k, v in full.items() if k not in ("commands", "log")}
                self.engine.ask("drop", game_id)
            return game.result

    def _find(self, game_id: str) -> Game:
        self._expire()
        game = self._games.get(game_id)
        if game is None:
            raise GameError("unknown game_id")
        game.used = time.monotonic()
        return game

    def _expire(self) -> None:
        now = time.monotonic()
        for game_id in [g for g, game in self._games.items() if now - game.used > self._idle]:
            if self._games.pop(game_id).result is None:
                self.engine.ask("drop", game_id)

    def _record(self, game_id: str, full: dict[str, Any]) -> None:
        if self._records is None:
            return
        self._records.mkdir(parents=True, exist_ok=True)
        # Named by a hash: a file listing gives nobody a game's id.
        (self._records / f"{record_name(game_id)}.json").write_text(json.dumps(full), encoding="utf-8")


def record_name(game_id: str) -> str:
    return hashlib.sha256(game_id.encode()).hexdigest()[:16]


def from_environment() -> Games:
    project = Path(os.environ.get("DOOMSDAY_PROJECT") or Path(__file__).resolve().parents[3])
    records = os.environ.get("DOOMSDAY_RECORDS")
    return Games(Engine(os.environ.get("GODOT", "godot"), project), Path(records) if records else None)
