"""The Harbor task folders: one per seed and difficulty, all from the same files."""

from __future__ import annotations

from pathlib import Path

SEEDS = range(1001, 1011)
# The game's own levels (`data/difficulty.json`), easiest first.
DIFFICULTIES = ("gentle", "standard", "hard", "existential")
SOURCE = Path(__file__).parent / "task"
# The same games for an agent in a sandbox: the hardest level, the five seeds a dataset plays.
AGENT_SOURCE = Path(__file__).parent / "agent_task"
AGENT_GAMES = [("existential", seed) for seed in SEEDS[:5]]

TASK_TOML = """\
version = "1.0"

[metadata]
category = "games"
tags = ["doomsday", "{difficulty}"]

[agent]
# A slow model that thinks before each of up to 250 decisions needs hours; one cut short would score as a loss.
timeout_sec = 43200.0

[verifier]
timeout_sec = 180.0

[verifier.env]
DOOMSDAY_SERVER = "${{DOOMSDAY_SANDBOX_SERVER:-http://host.docker.internal:8765}}"

[environment]
build_timeout_sec = 600.0
cpus = 1
memory_mb = 512

# Not a file in the image: Docker takes a file of the same size and time for the same file, and the tasks swap games.
[environment.env]
DOOMSDAY_SEED = "{seed}"
DOOMSDAY_DIFFICULTY = "{difficulty}"
"""

AGENT_TASK_TOML = """\
version = "1.0"

[metadata]
category = "games"
tags = ["doomsday", "{difficulty}", "agent"]

[agent]
timeout_sec = 43200.0
# The model, through the recorder, and nothing else: the game's code is public, and so are other people's games.
network_mode = "allowlist"
allowed_hosts = ["recorder", "models.opencode.ai"]

[verifier]
timeout_sec = 180.0

[environment]
build_timeout_sec = 600.0
cpus = 2
memory_mb = 2048
workdir = "/notes"

[environment.healthcheck]
command = "test -f /game/status.json"
interval_sec = 1.0
retries = 60
"""


def agent_task_files(seed: int, difficulty: str) -> dict[str, str]:
    read = lambda name: (AGENT_SOURCE / name).read_text(encoding="utf-8")  # noqa: E731
    return {
        "task.toml": AGENT_TASK_TOML.format(difficulty=difficulty),
        "instruction.md": read("instruction.md"),
        "environment/Dockerfile": read("Dockerfile"),
        "environment/keeper.Dockerfile": read("keeper.Dockerfile"),
        "environment/recorder.Dockerfile": read("recorder.Dockerfile"),
        "environment/docker-compose.yaml": read("docker-compose.yaml").format(seed=seed, difficulty=difficulty),
        "environment/keeper.py": read("keeper.py"),
        "environment/recorder.py": read("recorder.py"),
        "environment/turn_over.js": read("turn_over.js"),
        "tests/test.sh": read("test.sh"),
        "tests/verify.py": read("verify.py"),
    }


def task_files(seed: int, difficulty: str) -> dict[str, str]:
    read = lambda name: (SOURCE / name).read_text(encoding="utf-8")  # noqa: E731
    return {
        "task.toml": TASK_TOML.format(seed=seed, difficulty=difficulty),
        "instruction.md": read("instruction.md").format(seed=seed, difficulty=difficulty),
        "environment/Dockerfile": read("Dockerfile"),
        "tests/test.sh": read("test.sh"),
        "tests/verify.py": read("verify.py"),
    }


def write_tasks(folder: Path) -> list[Path]:
    """The bare model's tasks in `folder`, and the agent's in the folder beside it."""
    games = [(folder / f"{d}-{s}", task_files(s, d)) for d in DIFFICULTIES for s in SEEDS]
    games += [(agent_folder(folder) / f"{d}-{s}", agent_task_files(s, d)) for d, s in AGENT_GAMES]
    for task, files in games:
        for name, text in files.items():
            path = task / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8", newline="\n")
    return [task for task, _ in games]


def agent_folder(folder: Path) -> Path:
    return folder.with_name(f"{folder.name}-agent")
