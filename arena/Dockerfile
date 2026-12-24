# The game server. Built from the repository's root: docker compose -f arena/compose.yaml up --build
FROM debian:trixie-slim AS godot
ADD --checksum=sha256:cadd3204e728a35d3f13adb7fd0d7902636b79f6b95c40c265eb73b6c35329e4 \
    https://github.com/godotengine/godot/releases/download/4.7.2-stable/Godot_v4.7.2-stable_linux.x86_64.zip /godot.zip
RUN apt-get update && apt-get install -y --no-install-recommends unzip && unzip /godot.zip && mv Godot_v4.7.2-stable_linux.x86_64 /godot

FROM python:3.13-slim
RUN apt-get update && apt-get install -y --no-install-recommends libfontconfig1 && rm -rf /var/lib/apt/lists/* \
    && useradd --create-home player && install -d -o player /game /records
COPY --from=godot /godot /usr/local/bin/godot
COPY arena/pyproject.toml /arena/pyproject.toml
COPY arena/src /arena/src
RUN pip install --no-cache-dir /arena
USER player
COPY --chown=player . /game
RUN godot --headless --path /game --import > /dev/null 2>&1; test -d /game/.godot/imported
ENV GODOT=/usr/local/bin/godot DOOMSDAY_PROJECT=/game DOOMSDAY_RECORDS=/records PYTHONUNBUFFERED=1
EXPOSE 8765
HEALTHCHECK --interval=5s --timeout=3s --start-period=60s \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8765/health', timeout=2)"
CMD ["doomsdaybench", "serve", "--host", "0.0.0.0"]
