FROM hlab-harness-base:1
ARG HARNESS_VERSION
USER root
RUN apt-get update && apt-get install -y --no-install-recommends nodejs npm ripgrep \
    && rm -rf /var/lib/apt/lists/* \
    && npm install -g "opencode-ai@${HARNESS_VERSION}" \
    && npm cache clean --force
USER agent
# warm caches (provider packages, model catalog) while the build still has network
RUN opencode --version && (opencode models > /dev/null 2>&1 || true)
