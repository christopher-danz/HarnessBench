FROM hlab-harness-base:1
ARG HARNESS_VERSION
ARG NODE_VERSION=22.21.1
USER root
# Pi 1.10.0 needs Node >= 22.19 (node:module enableCompileCache); Debian ships 20, so use the official binaries
RUN apt-get update && apt-get install -y --no-install-recommends xz-utils ripgrep \
    && rm -rf /var/lib/apt/lists/* \
    && curl -fsSL "https://nodejs.org/dist/v${NODE_VERSION}/node-v${NODE_VERSION}-linux-x64.tar.xz" \
       | tar -xJ -C /usr/local --strip-components=1 \
    && npm install -g "@earendil-works/pi-coding-agent@${HARNESS_VERSION}" \
    && npm cache clean --force
USER agent
RUN pi --version
