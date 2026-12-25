"""Coding agents as Arena runs them, with their model calls recorded by the sandbox's own recorder (`agent_task/recorder.py`).

Tokens and cost are what OpenRouter said on every call, not what an agent makes of them: agents count differently, know
no price for a new model, and do not mention the calls they make on the side.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from harbor.environments.base import BaseEnvironment
from harbor.models.agent.context import AgentContext, ModelUsage
from openarena.harbor_versions import CLASSES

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


class OpenCode(Recorded, CLASSES["opencode"]):
    pass
