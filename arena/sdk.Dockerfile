# The Open Arena SDK with the player installed beside it, and a Docker client to start the sandboxes with.
FROM docker:29-cli AS docker

FROM python:3.13-slim
RUN apt-get update && apt-get install -y --no-install-recommends git && rm -rf /var/lib/apt/lists/*
COPY --from=docker /usr/local/bin/docker /usr/local/bin/docker
COPY --from=docker /usr/local/libexec/docker/cli-plugins /usr/local/libexec/docker/cli-plugins
COPY --from=ghcr.io/astral-sh/uv:0.13 /uv /usr/local/bin/uv
WORKDIR /arena
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --extra run --no-install-project
COPY src ./src
RUN uv sync --frozen --no-dev --extra run
ENV PATH=/arena/.venv/bin:$PATH PYTHONUNBUFFERED=1
