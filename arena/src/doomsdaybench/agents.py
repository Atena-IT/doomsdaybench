"""Coding agents as Arena runs them, with the world as their user: one session from start to finish, and one turn of it per
decision. Their model calls are recorded by the sandbox's own recorder (`agent_task/recorder.py`).

Tokens and cost are what OpenRouter said on every call, not what an agent makes of them: agents count differently, know
no price for a new model, and do not mention the calls they make on the side.
"""

from __future__ import annotations

import json
import shlex
from pathlib import Path
from typing import Any

from harbor.environments.base import BaseEnvironment
from harbor.models.agent.context import AgentContext, ModelUsage
from harbor.models.trajectories import Step, Trajectory
from harbor.utils.trajectory_utils import format_trajectory_json
from openarena.harbor_versions import CLASSES

from doomsdaybench.agent_task.keeper import decision
from doomsdaybench.agent_task.recorder import totals

RECORDER = "http://recorder/api/v1"
CALLS = "calls.jsonl"


class Recorded:
    """Mixed in before a Harbor agent that takes its provider's address from the environment."""

    def __init__(self, *args: Any, extra_env: dict[str, str] | None = None, **kwargs: Any) -> None:
        super().__init__(*args, extra_env={**(extra_env or {}), "OPENROUTER_BASE_URL": RECORDER, "OPENROUTER_API_KEY": "the-recorder-has-it"}, **kwargs)
        if not (self.model_name or "").startswith("openrouter/"):
            raise ValueError(f"the recorder passes calls on to OpenRouter, and {self.model_name!r} is not one of its models")

    async def run(self, instruction: str, environment: BaseEnvironment, context: AgentContext) -> None:
        try:
            await super().run(instruction, environment, context)
        finally:
            said = await environment.service_exec("cat /calls.jsonl", service="recorder")
            (Path(self.logs_dir) / CALLS).write_text(said.stdout or "", encoding="utf-8")

    def populate_context_post_run(self, context: AgentContext) -> None:
        super().populate_context_post_run(context)
        log = Path(self.logs_dir) / CALLS
        calls = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines() if line.strip()] if log.exists() else []
        for key, value in totals(calls).items():
            setattr(context, key, value)
        # By model, so a call to another one than the model under test shows.
        context.model_usage = {
            model: ModelUsage(**totals([c for c in calls if (c["model"] or "?") == model])) for model in sorted({c["model"] or "?" for c in calls})
        }


class TakesTurns:
    """Mixed in before a Harbor agent that can resume its session. Every new state of the world is a user message, which says
    where the file is; the last message of the turn with a JSON object in it is the agent's decision. An agent cannot stop early: a turn without a
    decision is asked for once more, then lost, as the bare model's is."""

    _turns: list[Step] = []
    _failed = False

    async def run(self, instruction: str, environment: BaseEnvironment, context: AgentContext) -> None:
        self._turns: list[Step] = []
        self._failed = False
        over, message, first = False, instruction, True
        try:
            while not over:
                try:
                    # `resume` is Harbor's: it comes back to this method's parent with the agent's own flag set.
                    self._resume = not first
                    await super().run(message, environment, context)
                finally:
                    self._resume = False
                    steps = await self.turn(environment)
                    self._turns += steps
                first = False
                status = await self._keeper(environment, f"python3 /keeper.py send {shlex.quote(decision([s.message for s in steps if s.source == 'agent']))}")
                over, message = status["over"], status["message"]
        except Exception:
            # An agent or provider that failed says nothing about the model: without a trajectory Arena records a failed trial,
            # which a rerun plays again.
            self._failed = True
            raise
        finally:
            if not over:
                await environment.service_exec("touch /outbox/finish", service="keeper")

    async def _keeper(self, environment: BaseEnvironment, command: str) -> dict[str, Any]:
        said = await environment.service_exec(command, service="keeper")
        if said.return_code:
            raise RuntimeError(f"the keeper did not take the decision: {(said.stderr or said.stdout or '').strip()[-300:]}")
        return json.loads(said.stdout)

    async def turn(self, environment: BaseEnvironment) -> list[Step]:
        """The turn that just ended, its user message first."""
        raise NotImplementedError

    def populate_context_post_run(self, context: AgentContext) -> None:
        super().populate_context_post_run(context)
        path = Path(self.logs_dir) / "trajectory.json"
        if self._failed or not self._turns:
            path.unlink(missing_ok=True)
            return
        # The agent's own has the last turn alone.
        last = Trajectory.model_validate_json(path.read_text(encoding="utf-8")) if path.exists() else None
        for number, step in enumerate(self._turns, 1):
            step.step_id = number
        if last:
            whole = last.model_copy(update={"steps": self._turns, "final_metrics": None})
            path.write_text(format_trajectory_json(whole.to_json_dict()), encoding="utf-8")


class OpenCode(Recorded, TakesTurns, CLASSES["opencode"]):
    # The same for every model, whatever it could hold: past this many tokens OpenCode sums its history up.
    HISTORY = 100_000
    REPLY = 16_000

    def __init__(self, *args: Any, model_name: str | None = None, extra_env: dict[str, str] | None = None, **kwargs: Any) -> None:
        name = (model_name or "").removeprefix("openrouter/")
        config = {
            # Without this it has another model name the session.
            "agent": {"title": {"disable": True}},
            "provider": {"openrouter": {"models": {name: {"limit": {"context": self.HISTORY + self.REPLY, "output": self.REPLY}}}}},
        }
        super().__init__(*args, model_name=model_name, extra_env={**(extra_env or {}), "OPENCODE_CONFIG_CONTENT": json.dumps(config)}, **kwargs)

    async def turn(self, environment: BaseEnvironment) -> list[Step]:
        # Its output file holds one turn: the next one writes over it.
        said = await environment.exec(f"cat {(self.environment_logs_dir / self._OUTPUT_FILENAME).as_posix()}")
        events = [json.loads(line) for line in (said.stdout or "").splitlines() if line.startswith("{")]
        trajectory = self._convert_events_to_trajectory(events)
        return list(trajectory.steps) if trajectory else [Step(step_id=1, source="user", message=self._instruction)]
