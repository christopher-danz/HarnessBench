FROM hlab-harness-base:1
ARG HARNESS_VERSION
USER root
RUN apt-get update && apt-get install -y --no-install-recommends nodejs npm ripgrep \
    && rm -rf /var/lib/apt/lists/* \
    && npm install -g "@qwen-code/qwen-code@${HARNESS_VERSION}" \
    && npm cache clean --force
USER agent
RUN qwen --version
