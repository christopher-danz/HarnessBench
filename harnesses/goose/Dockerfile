FROM hlab-harness-base:1
ARG HARNESS_VERSION
USER root
RUN apt-get update && apt-get install -y --no-install-recommends bzip2 libxcb1 libdbus-1-3 \
    && rm -rf /var/lib/apt/lists/*
USER agent
# official installer (github.com/aaif-goose/goose), pinned version, no interactive configure
RUN mkdir -p /home/agent/.local/bin \
    && curl -fsSL "https://github.com/aaif-goose/goose/releases/download/v${HARNESS_VERSION}/download_cli.sh" -o /tmp/dl.sh \
    && GOOSE_VERSION="v${HARNESS_VERSION}" CONFIGURE=false GOOSE_BIN_DIR=/home/agent/.local/bin bash /tmp/dl.sh \
    && rm /tmp/dl.sh
ENV PATH=/home/agent/.local/bin:$PATH
RUN goose --version
