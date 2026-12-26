"""Coding agents as Arena runs them, with the world as their user: one session from start to finish, and one turn of it per
decision. Their model calls are recorded by the sandbox's own recorder (`agent_task/recorder.py`).

Tokens and cost are what OpenRouter said on every call, not what an agent makes of them: agents count differently, know
no price for a new model, and do not mention the calls they make on the side.
"""

from __future__ import annotations

import json
import shlex
import time
from pathlib import Path
from typing import Any

from harbor.environments.base import BaseEnvironment
from harbor.models.agent.context import AgentContext, ModelUsage
from harbor.models.trajectories import Agent, Step, Trajectory
from harbor.utils.trajectory_utils import format_trajectory_json
from openarena.harbor_versions import CLASSES

from doomsdaybench.agent_task.keeper import decision, first_given
from doomsdaybench.agent_task.recorder import totals

RECORDER = "http://recorder/api/v1"
CALLS = "calls.jsonl"


def save(path: Path, text: str) -> None:
    """In small pieces, and more than once if need be: a folder shared with a machine short of memory refuses a large write,
    and the game it would lose has been paid for."""
    data = text.encode("utf-8")
    for left in reversed(range(6)):
        try:
            with path.open("wb", buffering=0) as file:
                for start in range(0, len(data), 32_768):
                    file.write(data[start:start + 32_768])
            return
        except OSError:
            if not left:
                raise
            time.sleep(2)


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
            save(Path(self.logs_dir) / CALLS, said.stdout or "")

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
    """Mixed in before a Harbor agent. Every new state of the world is a user message, which says where the file is; the last
    message of the turn with a JSON object in it is the agent's decision. An agent cannot stop early: a turn without a
    decision is asked for once more, then lost, as the bare model's is."""

    _turns: list[Step] = []
    _failed = False

    async def run(self, instruction: str, environment: BaseEnvironment, context: AgentContext) -> None:
        self._turns = []
        over, message = False, instruction
        try:
            await self.begin(environment)
            while not over:
                self._turns.append(Step(step_id=1, source="user", message=message))
                steps = await self.turn(message, environment)
                self._turns += steps
                answer = decision(first_given([(s.message or "", bool(s.tool_calls), bool((s.extra or {}).get("summary"))) for s in steps]))
                status = await self._keeper(environment, f"python3 /keeper.py send {shlex.quote(answer)}")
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

    async def begin(self, environment: BaseEnvironment) -> None:
        """Start the agent, once for the whole game."""

    async def turn(self, message: str, environment: BaseEnvironment) -> list[Step]:
        """What the agent did with `message`. A step that sums up its history has `summary` in its `extra`."""
        raise NotImplementedError

    def populate_context_post_run(self, context: AgentContext) -> None:
        super().populate_context_post_run(context)
        if self._failed or not self._turns:
            return
        for number, step in enumerate(self._turns, 1):
            step.step_id = number
        agent = Agent(name=self.name(), version=self.version() or "unknown", model_name=self.model_name)
        whole = Trajectory(schema_version="ATIF-v1.7", agent=agent, steps=self._turns)
        save(Path(self.logs_dir) / "trajectory.json", format_trajectory_json(whole.to_json_dict()))


class OpenCodeOptions(CLASSES["opencode"].options_model):
    # Harbor's own takes the reasoning effort alone, and Arena hands an agent only what its options name.
    temperature: float | None = None
    max_tokens: int = 32_000


class OpenCode(Recorded, TakesTurns, CLASSES["opencode"]):
    """Kept running as its own server: started again for every turn, it would take a third of the game's time."""

    options_model = OpenCodeOptions
    SERVER = "http://127.0.0.1:4096"
    # The same for every model, whatever it could hold: past this many tokens OpenCode sums its history up.
    HISTORY = 100_000
    # Nobody is there to allow a thing or to answer a question.
    ALLOWED = [{"permission": "*", "pattern": "*", "action": "allow"}, {"permission": "question", "pattern": "*", "action": "deny"}]

    def __init__(self, *args: Any, model_name: str | None = None, extra_env: dict[str, str] | None = None, **kwargs: Any) -> None:
        name = (model_name or "").removeprefix("openrouter/")
        effort, temperature = kwargs.get("reasoning_effort"), kwargs.get("temperature")
        reply = kwargs.get("max_tokens") or OpenCodeOptions.model_fields["max_tokens"].default
        # Said in full: of a model it does not know, OpenCode leaves the effort and the temperature out, without a word.
        model = {
            "limit": {"context": self.HISTORY + reply, "output": reply},
            **({"reasoning": True, "variants": {effort: {"reasoning": {"effort": effort}}}} if effort else {}),
            **({"temperature": True, "options": {"temperature": temperature}} if temperature is not None else {}),
        }
        config = {
            # Without this it has another model name the session.
            "agent": {"title": {"disable": True}},
            "plugin": ["file:///opt/turn_over.js"],
            "provider": {"openrouter": {"models": {name: model}}},
        }
        super().__init__(*args, model_name=model_name, extra_env={**(extra_env or {}), "OPENCODE_CONFIG_CONTENT": json.dumps(config)}, **kwargs)

    async def begin(self, environment: BaseEnvironment) -> None:
        logs = self.environment_logs_dir / "opencode"
        env = {**self.model_connection.env, "OPENCODE_FAKE_VCS": "git", "XDG_DATA_HOME": f"{logs}/xdg-data", "XDG_STATE_HOME": f"{logs}/xdg-state"}
        start = f"mkdir -p {logs} && (setsid opencode serve --port 4096 > {logs}/server.log 2>&1 < /dev/null &)"
        # The first request can get lost while the server starts, so each has a few seconds and is then sent again.
        ready = (
            f"for i in $(seq 1 30); do curl -sf -m 5 -o /dev/null {self.SERVER}/session && echo ready after $i >> {logs}/server.log && exit 0; "
            f"sleep 1; done; tail -n 5 {logs}/server.log >&2; exit 1"
        )
        command = " && ".join(filter(None, [self._build_register_config_command(), start, f"{{ {ready}; }}"]))
        await self.exec_as_agent(environment, command=command, env=env)
        asked = await self.exec_as_agent(environment, command=self._post("/session", {"title": "Doomsday", "permission": self.ALLOWED}))
        self._session = json.loads(asked.stdout)["id"]
        self._seen: str | None = None

    def _post(self, path: str, body: dict[str, Any]) -> str:
        return f"curl -sS --fail-with-body -H 'Content-Type: application/json' -d {shlex.quote(json.dumps(body))} {self.SERVER}{path}"

    async def turn(self, message: str, environment: BaseEnvironment) -> list[Step]:
        _, model = self._native_model_parts()
        body: dict[str, Any] = {"model": {"providerID": "openrouter", "modelID": model}, "parts": [{"type": "text", "text": message}]}
        if self.options.reasoning_effort is not None:
            body["variant"] = self.options.reasoning_effort
        path, limit = f"/session/{self._session}/message", 50
        read = lambda: f"curl -sS --fail-with-body '{self.SERVER}{path}?limit={limit}'"  # noqa: E731
        # It answers once the turn is over, but with its last message alone: the whole turn is read in the same command.
        command = f"{{ {self._post(path, body)} > /tmp/turn.json || {{ cat /tmp/turn.json; false; }}; }} && {read()}"
        while True:
            messages = json.loads((await self.exec_as_agent(environment, command=command)).stdout)
            ids = [m["info"]["id"] for m in messages]
            if self._seen in ids or len(messages) < limit:
                break
            limit *= 4
            command = read()
        new = messages[ids.index(self._seen) + 1:] if self._seen in ids else messages
        self._seen = ids[-1]
        said = [m for m in new if m["info"]["role"] == "assistant"]
        if error := said[-1]["info"].get("error") if said else {"name": "no answer"}:
            raise RuntimeError(f"OpenCode: {error.get('name')}: {str((error.get('data') or {}).get('message') or '')[:300]}")
        return [step for m in said for step in self._steps_of(m)]

    def _steps_of(self, message: dict[str, Any]) -> list[Step]:
        # Harbor reads the events of `opencode run`, which are these parts under other names.
        names = {"step-start": "step_start", "step-finish": "step_finish", "text": "text", "reasoning": "reasoning", "tool": "tool_use"}
        info, self._instruction = message["info"], ""
        events = [
            {"type": names[p["type"]], "timestamp": info["time"]["created"], "sessionID": self._session, "part": p}
            for p in message["parts"] if p["type"] in names
        ]
        steps = list(trajectory.steps) if (trajectory := self._convert_events_to_trajectory(events)) else []
        for step in steps:
            if info.get("summary"):
                step.extra = {**(step.extra or {}), "summary": True}
        return steps
