FROM hlab-harness-base:1
ARG HARNESS_VERSION
# Install the harness pinned to HARNESS_VERSION, as the non-root `agent` user, e.g.:
# RUN pip install --user --no-cache-dir "__NAME__==${HARNESS_VERSION}"
ENV PATH="/home/agent/.local/bin:${PATH}"
