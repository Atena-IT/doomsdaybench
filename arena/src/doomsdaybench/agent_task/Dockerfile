# Node is what most coding agents are installed with: Debian's own brings hundreds of packages at the start of every game.
FROM node:24-trixie-slim
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates curl git python3 ripgrep \
    && rm -rf /var/lib/apt/lists/* && mkdir /game /notes
# Here, so that no game waits for its download. The version is the one the datasets ask for.
RUN npm install --global opencode-ai@1.19.6
COPY turn_over.js /opt/turn_over.js
WORKDIR /notes
