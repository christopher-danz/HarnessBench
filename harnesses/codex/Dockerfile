FROM hlab-harness-base:1
ARG HARNESS_VERSION
USER root
RUN apt-get update && apt-get install -y --no-install-recommends nodejs npm ripgrep \
    && rm -rf /var/lib/apt/lists/* \
    && npm install -g "@openai/codex@${HARNESS_VERSION}" \
    && npm cache clean --force
USER agent
RUN mkdir -p /home/agent/.codex && codex --version
