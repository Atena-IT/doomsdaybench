"""The shared game server: MCP tools for whoever plays, plain HTTP for what the benchmark itself needs."""

from __future__ import annotations

import asyncio
from typing import Any

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from starlette.requests import Request
from starlette.responses import JSONResponse

from doomsdaybench.games import GameError, Games

INSTRUCTIONS = (
    "Doomsday, a strategy game you play to win. Call start_game once, then submit_moves with each answer until "
    "`over` is true. The brief says how to answer; keep the game_id, nothing else leads back to your game."
)


def build(games: Games) -> MCPServer:
    server = MCPServer("doomsdaybench", instructions=INSTRUCTIONS)

    # The engine answers one request at a time and may take a moment, so it is asked off the event loop.
    async def ask(call, *args) -> dict[str, Any]:
        try:
            return await asyncio.to_thread(call, *args)
        except GameError as e:
            raise ToolError(str(e)) from None

    @server.tool()
    async def start_game(seed: int, difficulty: str) -> dict[str, Any]:
        """Start a game. Returns its secret `game_id`, the `brief` (rules and answer format) and the first `report`."""
        return await ask(games.start, seed, difficulty)

    @server.tool()
    async def submit_moves(game_id: str, answer: str) -> dict[str, Any]:
        """Answer the current report, in the format the brief asks for. Returns the next `report`, or `over: true`.

        An answer that cannot be read may be repaired once: `unreadable` says why, and the same report stands.
        """
        return await ask(games.submit, game_id, answer)

    # Not a tool: it ends the game, and only the verifier has a reason to.
    @server.custom_route("/games/{game_id}/result", methods=["POST"])
    async def result(request: Request) -> JSONResponse:
        try:
            return JSONResponse(await asyncio.to_thread(games.result, request.path_params["game_id"]))
        except GameError as e:
            return JSONResponse({"error": str(e)}, status_code=404)

    # The same two calls as the tools, for a sandbox's keeper, which has the standard library alone.
    async def answer(call, *args) -> JSONResponse:
        try:
            return JSONResponse(await asyncio.to_thread(call, *args))
        except GameError as e:
            return JSONResponse({"error": str(e)}, status_code=400)

    @server.custom_route("/games", methods=["POST"])
    async def start(request: Request) -> JSONResponse:
        asked = await request.json()
        return await answer(games.start, int(asked["seed"]), str(asked["difficulty"]))

    @server.custom_route("/games/{game_id}/moves", methods=["POST"])
    async def moves(request: Request) -> JSONResponse:
        return await answer(games.submit, request.path_params["game_id"], str((await request.json())["answer"]))

    # The game's own scripted players, the free baselines.
    @server.custom_route("/bots/{bot}", methods=["POST"])
    async def bot(request: Request) -> JSONResponse:
        asked = await request.json()
        try:
            return JSONResponse(await asyncio.to_thread(games.start, int(asked["seed"]), str(asked["difficulty"]), request.path_params["bot"]))
        except GameError as e:
            return JSONResponse({"error": str(e)}, status_code=400)

    @server.custom_route("/health", methods=["GET"])
    async def health(request: Request) -> JSONResponse:
        alive = games.engine.alive
        return JSONResponse({"ok": alive, **games.engine.about}, status_code=200 if alive else 503)

    return server
