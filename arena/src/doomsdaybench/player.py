"""The bare model as a Harbor agent: the game's own loop, moved to where Arena runs agents.

Each decision is one fresh chat request, the brief and the report, exactly what the game's own benchmark sends. The
model gets no tools, no shell and no history. It runs beside the SDK, not in the sandbox, which it only tells which
game to score.
"""

from __future__ import annotations

import asyncio
import json
import os
import shlex
from datetime import datetime, timezone
from typing import Any

import httpx
import litellm
from harbor.agents.base import BaseAgent
from harbor.agents.capabilities import AgentCapabilities
from harbor.agents.options import AgentOptions
from harbor.environments.base import BaseEnvironment
from harbor.models.agent.context import AgentContext
from harbor.models.trajectories import Agent, FinalMetrics, Metrics, Step, Trajectory
from mcp import Client

SERVER = "http://127.0.0.1:8765"
PLAYED_FILE = "/app/played.json"
# A "model" of this provider is one of the game's scripted bots, which calls no model and costs nothing.
BOT_PROVIDER = "doomsday-bot/"
BACKOFF_SECONDS = (2, 4, 8, 16, 32)
TRANSIENT = (
    litellm.RateLimitError, litellm.APIConnectionError, litellm.InternalServerError, litellm.ServiceUnavailableError,
    litellm.Timeout,
)


class PlayerOptions(AgentOptions):
    """The game's own request settings (`data/benchmark.json`), which a model's `params` may override."""

    temperature: float | None = 0
    max_tokens: int = 1200
    top_p: float | None = None
    reasoning_effort: str | None = None
    json_mode: bool = True
    # Seconds for one answer: a model that thinks at length needs minutes.
    timeout: float = 600


class DoomsdayPlayer(BaseAgent):
    options_model = PlayerOptions
    # Without it Arena would not hand over a model's `reasoning_effort`.
    capabilities = AgentCapabilities(atif=True, reasoning_effort=True)

    @staticmethod
    def name() -> str:
        return "doomsday-player"

    def version(self) -> str:
        return "0.1.0"

    async def setup(self, environment: BaseEnvironment) -> None:
        pass

    async def run(self, instruction: str, environment: BaseEnvironment, context: AgentContext) -> None:
        read = await environment.exec('echo "$DOOMSDAY_SEED $DOOMSDAY_DIFFICULTY"')
        seed, difficulty = (read.stdout or "").split()
        task = {"seed": int(seed), "difficulty": difficulty}
        server = os.environ.get("DOOMSDAY_SERVER", SERVER)
        self._context = context
        self._steps: list[Step] = []
        try:
            if (self.model_name or "").startswith(BOT_PROVIDER):
                await self._run_bot(server, task, environment)
            else:
                await self._run_model(server, task, environment)
        except Exception as error:
            # A provider or server that failed says nothing about the model. With no trajectory Arena records a failed
            # trial, which a rerun plays again, instead of scoring a half-played game as a loss.
            (self.logs_dir / "trajectory.json").unlink(missing_ok=True)
            # The MCP client wraps what went wrong inside it; Arena should show the reason, not the wrapping.
            while isinstance(error, ExceptionGroup) and len(error.exceptions) == 1:
                error = error.exceptions[0]
            raise error

    async def _run_bot(self, server: str, task: dict[str, Any], environment: BaseEnvironment) -> None:
        bot = self.model_name.removeprefix(BOT_PROVIDER)
        async with httpx.AsyncClient(timeout=120) as http:
            reply = await http.post(f"{server}/bots/{bot}", json=task)
            if reply.is_error:
                raise RuntimeError(f"the bot {bot} could not play: {reply.text}")
        await self._tell(environment, reply.json()["game_id"])
        self._note("agent", f"The scripted bot {bot} played the whole game.", llm_call_count=0)
        self._save()

    async def _run_model(self, server: str, task: dict[str, Any], environment: BaseEnvironment) -> None:
        async with Client(f"{server}/mcp") as client:
            state = await self._call(client, "start_game", task)
            game_id, brief = state["game_id"], state["brief"]
            # Told at once: a game cut short by the time limit is still scored.
            await self._tell(environment, game_id)
            self._note("system", brief)
            while not state["over"]:
                self._note("user", state["report"])
                answer = await self._ask(brief, state["report"])
                self._save()
                state = await self._call(client, "submit_moves", {"game_id": game_id, "answer": answer})
        await self._tell(environment, game_id)

    @staticmethod
    async def _call(client: Client, tool: str, arguments: dict[str, Any]) -> dict[str, Any]:
        result = await client.call_tool(tool, arguments)
        if result.is_error:
            raise RuntimeError(f"{tool}: {result.content[0].text if result.content else 'failed'}")
        return result.structured_content

    async def _ask(self, brief: str, report: str) -> str:
        options = self.options
        request: dict[str, Any] = {
            "model": self.model_name,
            "messages": [{"role": "system", "content": self._cached(brief)}, {"role": "user", "content": report}],
            "max_tokens": options.max_tokens, "timeout": options.timeout, "drop_params": True,
        }
        for key in ("temperature", "top_p", "reasoning_effort"):
            if (value := getattr(options, key)) is not None:
                request[key] = value
        if options.json_mode:
            request["response_format"] = {"type": "json_object"}
        for wait in (*BACKOFF_SECONDS, None):
            try:
                # Through the module: Arena wraps this call to price it and log its spend.
                response = await litellm.acompletion(**request)
                break
            except TRANSIENT:
                if wait is None:
                    raise
                await asyncio.sleep(wait)
        choice = response.choices[0]
        text = choice.message.content or ""
        self._count(response, text, choice.finish_reason, getattr(choice.message, "reasoning_content", None))
        return text

    def _cached(self, brief: str) -> Any:
        """The brief never changes within a game. Anthropic caches it only where the request marks it; others on their own."""
        if "anthropic/" not in self.model_name:
            return brief
        return [{"type": "text", "text": brief, "cache_control": {"type": "ephemeral"}}]

    def _count(self, response: Any, text: str, finish: str | None, reasoning: str | None) -> None:
        usage = response.usage
        details = getattr(usage, "prompt_tokens_details", None)
        cached = getattr(details, "cached_tokens", None) or 0
        cost = (getattr(response, "_hidden_params", None) or {}).get("response_cost") or getattr(usage, "cost", None) or 0.0
        context = self._context
        context.n_input_tokens = (context.n_input_tokens or 0) + usage.prompt_tokens
        context.n_output_tokens = (context.n_output_tokens or 0) + usage.completion_tokens
        context.n_cache_tokens = (context.n_cache_tokens or 0) + cached
        context.cost_usd = (context.cost_usd or 0.0) + cost
        self._note(
            "agent", text, reasoning_content=reasoning, extra={"finish_reason": finish}, llm_call_count=1,
            metrics=Metrics(prompt_tokens=usage.prompt_tokens, completion_tokens=usage.completion_tokens, cached_tokens=cached, cost_usd=cost),
        )

    def _note(self, source: str, message: str, **fields: Any) -> None:
        if source == "agent":
            fields["model_name"] = self.model_name
        self._steps.append(Step(step_id=len(self._steps) + 1, timestamp=datetime.now(timezone.utc).isoformat(), source=source, message=message, **fields))

    def _save(self) -> None:
        context = self._context
        trajectory = Trajectory(
            agent=Agent(name=self.name(), version=self.version(), model_name=self.model_name), steps=self._steps,
            final_metrics=FinalMetrics(
                total_prompt_tokens=context.n_input_tokens, total_completion_tokens=context.n_output_tokens,
                total_cached_tokens=context.n_cache_tokens, total_cost_usd=context.cost_usd, total_steps=len(self._steps),
            ),
        )
        (self.logs_dir / "trajectory.json").write_text(trajectory.model_dump_json(exclude_none=True), encoding="utf-8")

    async def _tell(self, environment: BaseEnvironment, game_id: str) -> None:
        """What the verifier needs, left in the sandbox: which game, and what only the player saw of the model's calls."""
        read = self._context.n_input_tokens or 0
        played = {"game_id": game_id, "cache_hit_rate": (self._context.n_cache_tokens or 0) / read if read else 0.0}
        done = await environment.exec(f"printf %s {shlex.quote(json.dumps(played))} > {PLAYED_FILE}")
        if done.return_code != 0:
            raise RuntimeError(f"could not write {PLAYED_FILE} in the sandbox: {done.stderr}")
