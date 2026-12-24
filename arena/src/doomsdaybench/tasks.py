"""The Harbor task folders: one per seed and difficulty, all from the same files."""

from __future__ import annotations

from pathlib import Path

SEEDS = range(1001, 1011)
# The game's own levels (`data/difficulty.json`), easiest first.
DIFFICULTIES = ("gentle", "standard", "hard", "existential")
SOURCE = Path(__file__).parent / "task"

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
    written = []
    for difficulty in DIFFICULTIES:
        for seed in SEEDS:
            task = folder / f"{difficulty}-{seed}"
            for name, text in task_files(seed, difficulty).items():
                path = task / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(text, encoding="utf-8", newline="\n")
            written.append(task)
    return written
