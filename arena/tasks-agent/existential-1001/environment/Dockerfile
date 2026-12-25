# Node is what most coding agents are installed with: Debian's own brings hundreds of packages at the start of every game.
FROM node:24-trixie-slim
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates curl git python3 ripgrep \
    && rm -rf /var/lib/apt/lists/* && mkdir /game /outbox /notes
COPY --chmod=755 play /usr/local/bin/play
WORKDIR /notes
