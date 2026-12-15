FROM hlab-harness-base:1
ARG HARNESS_VERSION
USER agent
ENV PATH=/home/agent/.local/bin:$PATH
RUN pip install --user --no-cache-dir "freehand-ai==${HARNESS_VERSION}" && freehand --help > /dev/null
