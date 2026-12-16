FROM hlab-harness-base:1
ARG HARNESS_VERSION
ARG NODE_VERSION=22.21.1
USER root
# Cline CLI ships platform binaries via npm; use current Node 22 for the npm launcher
RUN apt-get update && apt-get install -y --no-install-recommends xz-utils ripgrep \
    && rm -rf /var/lib/apt/lists/* \
    && curl -fsSL "https://nodejs.org/dist/v${NODE_VERSION}/node-v${NODE_VERSION}-linux-x64.tar.xz" \
       | tar -xJ -C /usr/local --strip-components=1 \
    && npm install -g "cline@${HARNESS_VERSION}" \
    && npm cache clean --force
USER agent
ENV DO_NOT_TRACK=1 CLINE_TELEMETRY_DISABLED=1
RUN cline --version
